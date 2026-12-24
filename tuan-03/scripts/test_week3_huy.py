"""Local unit tests for Week 3 scripts (Huy's part: probe, dashboard, scenarios 01-03).

Runs completely offline with Python stdlib (no AWS credentials or boto3 needed).
"""

from __future__ import annotations

import http.server
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock

SCRIPTS_DIR = Path(__file__).resolve().parent
DASHBOARD_DIR = SCRIPTS_DIR.parent / "dashboard"
sys.path.insert(0, str(SCRIPTS_DIR))
sys.path.insert(0, str(DASHBOARD_DIR))

import lambda_chaos_01_stop_ec2 as sc01
import lambda_chaos_02_ssm_stop_app as sc02
import lambda_chaos_03_az_standby as sc03
import probe_http
import render_dashboard

TEST_ACCOUNT = "790881789221"
VALID_TAGS = [
    {"Key": "Project", "Value": "basic-chaos-engineering"},
    {"Key": "Owner", "Value": "24110226-24110195"},
]
DEFAULT_TG_ARN = "arn:aws:elasticloadbalancing:us-east-1:790881789221:targetgroup/basic-chaos-tg/abc123"


class ParameterAlreadyExists(Exception):
    def __init__(self, msg: str = "ParameterAlreadyExists") -> None:
        super().__init__(msg)
        self.response = {"Error": {"Code": "ParameterAlreadyExists", "Message": msg}}


class ParameterNotFound(Exception):
    def __init__(self, msg: str = "ParameterNotFound") -> None:
        super().__init__(msg)
        self.response = {"Error": {"Code": "ParameterNotFound", "Message": msg}}


class _FakeSsm:
    def __init__(self, online_ids: list[str] | None = None) -> None:
        self.params: dict[str, str] = {}
        self.online_ids = set(online_ids if online_ids is not None else ["i-001", "i-002"])
        self.sent_commands: list[dict] = []
        self.delete_calls: int = 0

    def put_parameter(self, *, Name: str, Value: str, Type: str = "String", Overwrite: bool = False) -> dict:
        if not Overwrite and Name in self.params:
            raise ParameterAlreadyExists()
        self.params[Name] = Value
        return {"Version": 1}

    def get_parameter(self, *, Name: str) -> dict:
        if Name not in self.params:
            raise ParameterNotFound(Name)
        return {"Parameter": {"Name": Name, "Value": self.params[Name]}}

    def delete_parameter(self, *, Name: str) -> dict:
        self.delete_calls += 1
        self.params.pop(Name, None)
        return {}

    def describe_instance_information(self, *, Filters: list[dict]) -> dict:
        wanted = set(Filters[0]["Values"])
        return {
            "InstanceInformationList": [
                {"InstanceId": iid, "PingStatus": "Online"}
                for iid in wanted
                if iid in self.online_ids
            ]
        }

    def send_command(self, **kwargs: object) -> dict:
        self.sent_commands.append(dict(kwargs))
        return {"Command": {"CommandId": f"cmd-{len(self.sent_commands)}"}}


def _make_sts(account: str = TEST_ACCOUNT) -> MagicMock:
    sts = MagicMock()
    sts.get_caller_identity.return_value = {"Account": account}
    return sts


def _make_ec2(tags: list[dict[str, str]] | None = None) -> MagicMock:
    ec2 = MagicMock()
    tag_list = tags if tags is not None else VALID_TAGS

    def _describe(InstanceIds: list[str]) -> dict:
        return {
            "Reservations": [
                {"Instances": [{"InstanceId": iid, "Tags": tag_list} for iid in InstanceIds]}
            ]
        }

    ec2.describe_instances.side_effect = _describe
    return ec2


def _make_elbv2(healthy_ids: list[str] | None = None) -> MagicMock:
    elbv2 = MagicMock()
    ids = healthy_ids if healthy_ids is not None else ["i-001", "i-002"]
    elbv2.describe_target_health.return_value = {
        "TargetHealthDescriptions": [
            {"Target": {"Id": iid}, "TargetHealth": {"State": "healthy"}} for iid in ids
        ]
    }
    return elbv2


class _StatefulFakeAsg:
    """Stateful ASG double that tracks lifecycle and capacity transitions across API calls."""

    def __init__(
        self,
        instances: list[dict] | None = None,
        *,
        min_size: int = 2,
        desired: int = 2,
        max_size: int = 3,
        tags: list[dict[str, str]] | None = None,
        tg_arns: list[str] | None = None,
        fail_enter_standby: bool = False,
        fail_update_times: int = 0,
        fail_restore_update: bool = False,
        scale_out_on_exit: bool = False,
        async_exit_standby: bool = False,
    ) -> None:
        self.min_size = min_size
        self.desired = desired
        self.max_size = max_size
        self.tags = tags if tags is not None else list(VALID_TAGS)
        self.tg_arns = tg_arns if tg_arns is not None else [DEFAULT_TG_ARN]
        self.instances = [dict(i) for i in (instances or [
            {"InstanceId": "i-001", "AvailabilityZone": "us-east-1a", "LifecycleState": "InService", "HealthStatus": "Healthy"},
            {"InstanceId": "i-002", "AvailabilityZone": "us-east-1b", "LifecycleState": "InService", "HealthStatus": "Healthy"},
        ])]
        self.fail_enter_standby = fail_enter_standby
        self.fail_update_times = fail_update_times
        self.fail_restore_update = fail_restore_update
        self.scale_out_on_exit = scale_out_on_exit
        self.async_exit_standby = async_exit_standby
        self.calls: list[tuple[str, dict]] = []

    def describe_auto_scaling_groups(self, AutoScalingGroupNames: list[str]) -> dict:
        if "basic-chaos-asg" not in AutoScalingGroupNames:
            return {"AutoScalingGroups": []}
        return {
            "AutoScalingGroups": [
                {
                    "AutoScalingGroupName": "basic-chaos-asg",
                    "MinSize": self.min_size,
                    "DesiredCapacity": self.desired,
                    "MaxSize": self.max_size,
                    "Tags": self.tags,
                    "TargetGroupARNs": self.tg_arns,
                    "Instances": [dict(i) for i in self.instances],
                }
            ]
        }

    def update_auto_scaling_group(self, **kwargs: object) -> None:
        self.calls.append(("update", dict(kwargs)))
        if self.fail_restore_update and kwargs.get("MinSize") == 2:
            raise RuntimeError("restore MinSize API failed")
        if self.fail_update_times > 0:
            self.fail_update_times -= 1
            raise RuntimeError("transient AWS error on update")
        if "MinSize" in kwargs:
            self.min_size = int(kwargs["MinSize"])  # type: ignore[arg-type]
        if "DesiredCapacity" in kwargs:
            self.desired = int(kwargs["DesiredCapacity"])  # type: ignore[arg-type]

    def enter_standby(self, **kwargs: object) -> None:
        self.calls.append(("enter_standby", dict(kwargs)))
        if self.fail_enter_standby:
            raise RuntimeError("EnterStandby API failed")
        ids = set(kwargs["InstanceIds"])  # type: ignore[arg-type]
        for inst in self.instances:
            if inst["InstanceId"] in ids:
                inst["LifecycleState"] = "Standby"
        if kwargs.get("ShouldDecrementDesiredCapacity"):
            self.desired -= len(ids)

    def exit_standby(self, **kwargs: object) -> None:
        self.calls.append(("exit_standby", dict(kwargs)))
        ids = set(kwargs["InstanceIds"])  # type: ignore[arg-type]
        for inst in self.instances:
            if inst["InstanceId"] in ids:
                if inst["LifecycleState"] != "Standby":
                    raise RuntimeError(f"{inst['InstanceId']} is not in Standby")
                inst["LifecycleState"] = "ExitingStandby" if self.async_exit_standby else "InService"
        self.desired += len(ids)
        if self.scale_out_on_exit:
            self.desired = 3


class TestProbeAndDashboard(unittest.TestCase):
    def test_probe_live_local_server_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_csv = Path(tmp) / "should_not_exist.csv"
            for kwargs in (
                {"interval_s": 0.0, "duration_s": 1.0, "timeout_s": 1.0},
                {"interval_s": float("nan"), "duration_s": 1.0, "timeout_s": 1.0},
                {"interval_s": 1.0, "duration_s": 1.0, "timeout_s": 0.0},
                {"interval_s": 1.0, "duration_s": 1.0, "timeout_s": float("inf")},
                {"interval_s": 1.0, "duration_s": -1.0, "timeout_s": 1.0},
            ):
                with self.assertRaises(ValueError):
                    probe_http.run_probe("http://127.0.0.1:1", bad_csv, endpoints=["/health"], **kwargs)
            self.assertFalse(bad_csv.exists())

        state = {"db_calls": 0}

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/db":
                    state["db_calls"] += 1
                    status = 503 if state["db_calls"] <= 2 else 200
                else:
                    status = 200
                self.send_response(status)
                self.send_header("X-App-Instance", "local-test-1")
                self.send_header("X-Request-Id", "req-test")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, _fmt: str, *_args: object) -> None:
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            with tempfile.TemporaryDirectory() as tmp:
                csv_path = Path(tmp) / "probe.csv"
                summary = probe_http.run_probe(
                    base_url,
                    csv_path,
                    endpoints=["/health", "/db"],
                    interval_s=0.02,
                    duration_s=0.35,
                    timeout_s=1.0,
                )
                self.assertTrue(csv_path.exists())
                self.assertEqual(summary["/health"]["success_rate_pct"], 100.0)
                self.assertGreater(summary["/db"]["http_5xx"], 0)
                self.assertIn("local-test-1", summary["/health"]["instances"])

                rows = [
                    {"timestamp_utc": f"2026-12-22T00:00:{i:02d}.000Z", "ok": 0 if i < 2 else 1}
                    for i in range(12)
                ]
                self.assertEqual(probe_http.compute_recovery_seconds(rows), 2.0)

                # Delayed failure after fault_start_utc: 10 early 2xx before a 503 must NOT count as recovered early
                delayed_rows = [
                    {"timestamp_utc": f"2026-12-22T00:00:{i:02d}.000Z", "ok": 0 if i == 11 else 1}
                    for i in range(22)
                ]
                self.assertEqual(
                    probe_http.compute_recovery_seconds(delayed_rows, fault_start_utc="2026-12-22T00:00:00.000Z"),
                    12.0,
                )
        finally:
            server.shutdown()
            server.server_close()

    def test_dashboard_template_renders_json_safely(self) -> None:
        body = render_dashboard.render_dashboard(
            "app/basic-chaos-alb/abc123",
            "targetgroup/basic-chaos-tg/def456",
            'asg-"quoted"\\name',
            "basic-chaos-pg",
        )
        serialized = json.dumps(body)
        self.assertNotIn("REPLACE_", serialized)
        self.assertEqual(len(body["widgets"]), 6)
        self.assertEqual(body["widgets"][3]["properties"]["metrics"][0][3], 'asg-"quoted"\\name')


class TestScenario01AndLocking(unittest.TestCase):
    def test_inject_dry_run_execute_and_shared_lock_blocks_overlap(self) -> None:
        sts, asg, ec2, elbv2, ssm = _make_sts(), _StatefulFakeAsg(), _make_ec2(), _make_elbv2(), _FakeSsm()
        res_dry = sc01.run_scenario_01(
            {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b"},
            sts_client=sts,
            asg_client=asg,
            ec2_client=ec2,
            elbv2_client=elbv2,
            ssm_client=ssm,
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(res_dry["status"], "dry_run")
        ec2.stop_instances.assert_not_called()

        res_live = sc01.run_scenario_01(
            {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
            sts_client=sts,
            asg_client=asg,
            ec2_client=ec2,
            elbv2_client=elbv2,
            ssm_client=ssm,
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(res_live["status"], "stopped")
        ec2.stop_instances.assert_called_once_with(InstanceIds=["i-002"])

        # Concurrent/overlapping Scenario 02 on same ASG must be blocked by the shared SSM lock
        with self.assertRaises(RuntimeError):
            sc02.run_scenario_02(
                {"asg_name": "basic-chaos-asg", "target_az": "us-east-1a", "dry_run": False},
                sts_client=sts,
                asg_client=asg,
                ec2_client=ec2,
                ssm_client=ssm,
                elbv2_client=elbv2,
                expected_account_id=TEST_ACCOUNT,
            )

        # Even an expired lock must fail safe (never overwrite atomically)
        ssm.params["/basic-chaos/locks/basic-chaos-asg"] = json.dumps(
            {"run_id": "old-run", "scenario": "01-stop-ec2", "expires_utc": "2020-01-01T00:00:00Z"}
        )
        with self.assertRaises(RuntimeError):
            sc01.run_scenario_01(
                {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
                sts_client=sts,
                asg_client=asg,
                ec2_client=ec2,
                elbv2_client=elbv2,
                ssm_client=ssm,
                expected_account_id=TEST_ACCOUNT,
            )

        # Rollback never auto-deletes the SSM lock (prevents non-atomic Get->Delete race)
        rb_stale = sc01.run_scenario_01(
            {
                "asg_name": "basic-chaos-asg",
                "action": "rollback",
                "target_instance_id": "i-002",
                "dry_run": False,
            },
            sts_client=sts,
            asg_client=asg,
            ec2_client=ec2,
            elbv2_client=elbv2,
            ssm_client=ssm,
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(rb_stale["status"], "started")
        self.assertIn("/basic-chaos/locks/basic-chaos-asg", ssm.params)
        self.assertEqual(ssm.delete_calls, 0)

        # Unique lock_token per acquisition
        ssm_a, ssm_b = _FakeSsm(), _FakeSsm()
        sc01.run_scenario_01(
            {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
            sts_client=sts, asg_client=asg, ec2_client=_make_ec2(), elbv2_client=elbv2, ssm_client=ssm_a,
            expected_account_id=TEST_ACCOUNT,
        )
        sc01.run_scenario_01(
            {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
            sts_client=sts, asg_client=asg, ec2_client=_make_ec2(), elbv2_client=elbv2, ssm_client=ssm_b,
            expected_account_id=TEST_ACCOUNT,
        )
        tok_a = json.loads(ssm_a.params["/basic-chaos/locks/basic-chaos-asg"])["lock_token"]
        tok_b = json.loads(ssm_b.params["/basic-chaos/locks/basic-chaos-asg"])["lock_token"]
        self.assertNotEqual(tok_a, tok_b)

        # StopInstances failure must keep lock (delete_calls == 0)
        ec2_fail = _make_ec2()
        ec2_fail.stop_instances.side_effect = RuntimeError("network timeout after AWS accepted")
        ssm_fail = _FakeSsm()
        with self.assertRaises(RuntimeError):
            sc01.run_scenario_01(
                {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
                sts_client=sts, asg_client=asg, ec2_client=ec2_fail, elbv2_client=elbv2, ssm_client=ssm_fail,
                expected_account_id=TEST_ACCOUNT,
            )
        self.assertIn("/basic-chaos/locks/basic-chaos-asg", ssm_fail.params)
        self.assertEqual(ssm_fail.delete_calls, 0)

    def test_guardrails_block_unsafe_inputs_terminating_wait_and_last_alb_target(self) -> None:
        for bad in (None, 0, "", "false"):
            with self.assertRaises(ValueError):
                sc01.run_scenario_01(
                    {"asg_name": "basic-chaos-asg", "dry_run": bad},
                    sts_client=_make_sts(),
                    asg_client=_StatefulFakeAsg(),
                    ec2_client=_make_ec2(),
                    elbv2_client=_make_elbv2(),
                    ssm_client=_FakeSsm(),
                    expected_account_id=TEST_ACCOUNT,
                )

        # Terminating:Wait must block inject
        terminating_asg = _StatefulFakeAsg(
            instances=[
                {"InstanceId": "i-001", "AvailabilityZone": "us-east-1a", "LifecycleState": "InService", "HealthStatus": "Healthy"},
                {"InstanceId": "i-002", "AvailabilityZone": "us-east-1b", "LifecycleState": "InService", "HealthStatus": "Healthy"},
                {"InstanceId": "i-003", "AvailabilityZone": "us-east-1b", "LifecycleState": "Terminating:Wait", "HealthStatus": "Unhealthy"},
            ]
        )
        with self.assertRaises(RuntimeError):
            sc01.run_scenario_01(
                {"asg_name": "basic-chaos-asg", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=terminating_asg,
                ec2_client=_make_ec2(),
                elbv2_client=_make_elbv2(),
                ssm_client=_FakeSsm(),
                expected_account_id=TEST_ACCOUNT,
            )

        # ALB has only i-002 healthy -> stopping i-002 blocked
        with self.assertRaises(RuntimeError):
            sc01.run_scenario_01(
                {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=_StatefulFakeAsg(),
                ec2_client=_make_ec2(),
                elbv2_client=_make_elbv2(healthy_ids=["i-002"]),
                ssm_client=_FakeSsm(),
                expected_account_id=TEST_ACCOUNT,
            )


class TestScenario02(unittest.TestCase):
    def test_inject_and_rollback_ssm_and_service_pinning(self) -> None:
        ssm = _FakeSsm()

        with self.assertRaises(ValueError):
            sc02.run_scenario_02(
                {"asg_name": "basic-chaos-asg", "service_name": "sshd.service"},
                sts_client=_make_sts(),
                asg_client=_StatefulFakeAsg(),
                ec2_client=_make_ec2(),
                ssm_client=ssm,
                elbv2_client=_make_elbv2(),
                expected_account_id=TEST_ACCOUNT,
            )

        res = sc02.run_scenario_02(
            {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
            sts_client=_make_sts(),
            asg_client=_StatefulFakeAsg(),
            ec2_client=_make_ec2(),
            ssm_client=ssm,
            elbv2_client=_make_elbv2(),
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(res["ssm_command_id"], "cmd-1")
        self.assertIn("systemctl stop -- event-tickets.service", res["commands"])
        self.assertIn("! systemctl is-active --quiet -- event-tickets.service", res["commands"])

        rb = sc02.run_scenario_02(
            {
                "asg_name": "basic-chaos-asg",
                "action": "rollback",
                "target_instance_id": "i-002",
                "dry_run": False,
            },
            sts_client=_make_sts(),
            asg_client=_StatefulFakeAsg(),
            ec2_client=_make_ec2(),
            ssm_client=ssm,
            elbv2_client=_make_elbv2(),
            expected_account_id=TEST_ACCOUNT,
        )
        full_checklist = (
            "aws ssm list-commands",
            "timestamp",
            "Comment",
            "InstanceIds",
            "eventual consistency",
            "Success/Failed/TimedOut/Cancelled",
            "2 ALB/ASG targets are healthy across 2 AZs",
            "keep lock if uncertain",
            ">=30s",
        )
        self.assertEqual(rb["status"], "sent")
        self.assertIn("/basic-chaos/locks/basic-chaos-asg", ssm.params)
        self.assertEqual(ssm.delete_calls, 0)
        for token in (*full_checklist, "i-002"):
            self.assertIn(token, rb["lock_cleanup_hint"])

        # Rollback on a different instance must still include the original locked inject target (i-002) and full checklist
        rb_other = sc02.run_scenario_02(
            {
                "asg_name": "basic-chaos-asg",
                "action": "rollback",
                "target_instance_id": "i-001",
                "dry_run": False,
            },
            sts_client=_make_sts(),
            asg_client=_StatefulFakeAsg(),
            ec2_client=_make_ec2(),
            ssm_client=ssm,
            elbv2_client=_make_elbv2(),
            expected_account_id=TEST_ACCOUNT,
        )
        for token in (*full_checklist, "i-001", "i-002"):
            self.assertIn(token, rb_other["lock_cleanup_hint"])

        # Unreadable/malformed/empty-target_ids lock in Scenario 02 rollback must start with WARNING: and check all ASG IDs
        for bad_lock in ("{bad", json.dumps({"target_ids": []}), None):
            ssm_bad = _FakeSsm()
            if bad_lock is None:
                ssm_bad.get_parameter = MagicMock(side_effect=RuntimeError("AccessDeniedException"))  # type: ignore[method-assign]
            else:
                ssm_bad.params["/basic-chaos/locks/basic-chaos-asg"] = bad_lock
            rb_warn = sc02.run_scenario_02(
                {"asg_name": "basic-chaos-asg", "action": "rollback", "target_instance_id": "i-001", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=_StatefulFakeAsg(),
                ec2_client=_make_ec2(),
                ssm_client=ssm_bad,
                elbv2_client=_make_elbv2(),
                expected_account_id=TEST_ACCOUNT,
            )
            self.assertTrue(rb_warn["lock_cleanup_hint"].startswith("WARNING:"))
            for token in (*full_checklist, "--instance-id i-001", "--instance-id i-002"):
                self.assertIn(token, rb_warn["lock_cleanup_hint"])

        # ParameterNotFound in Scenario 02 rollback produces no WARNING and checks the rollback target
        ssm_missing = _FakeSsm()
        rb_no_lock = sc02.run_scenario_02(
            {"asg_name": "basic-chaos-asg", "action": "rollback", "target_instance_id": "i-001", "dry_run": False},
            sts_client=_make_sts(),
            asg_client=_StatefulFakeAsg(),
            ec2_client=_make_ec2(),
            ssm_client=ssm_missing,
            elbv2_client=_make_elbv2(),
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertFalse(rb_no_lock["lock_cleanup_hint"].startswith("WARNING:"))
        self.assertIn("--instance-id i-001", rb_no_lock["lock_cleanup_hint"])

        # SendCommand failure must keep lock (delete_calls == 0) and emit the same full unlock checklist
        ssm_fail = _FakeSsm()
        ssm_fail.send_command = MagicMock(side_effect=RuntimeError("SSM timeout"))  # type: ignore[method-assign]
        with self.assertRaises(RuntimeError) as send_ctx:
            sc02.run_scenario_02(
                {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=_StatefulFakeAsg(),
                ec2_client=_make_ec2(),
                ssm_client=ssm_fail,
                elbv2_client=_make_elbv2(),
                expected_account_id=TEST_ACCOUNT,
            )
        self.assertIn("/basic-chaos/locks/basic-chaos-asg", ssm_fail.params)
        self.assertEqual(ssm_fail.delete_calls, 0)
        for token in (*full_checklist, "i-002"):
            self.assertIn(token, str(send_ctx.exception))


class TestScenario03(unittest.TestCase):
    def test_stateful_inject_and_idempotent_rollback_preserves_scale_out(self) -> None:
        asg = _StatefulFakeAsg(min_size=2, desired=2, max_size=3, scale_out_on_exit=True)
        ssm = _FakeSsm()
        res = sc03.run_scenario_03(
            {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
            sts_client=_make_sts(),
            asg_client=asg,
            ec2_client=_make_ec2(),
            elbv2_client=_make_elbv2(),
            ssm_client=ssm,
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(asg.min_size, 1)
        self.assertEqual(asg.desired, 1)

        # Rollback: exit_standby triggers scale-out to desired=3 -> rollback only raises MinSize=2, NEVER writes DesiredCapacity
        rb = sc03.run_scenario_03(
            res["rollback_payload"],
            sts_client=_make_sts(),
            asg_client=asg,
            ec2_client=_make_ec2(),
            elbv2_client=_make_elbv2(),
            ssm_client=ssm,
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(rb["status"], "rolled_back")
        self.assertEqual(asg.min_size, 2)
        self.assertEqual(asg.desired, 3)
        self.assertIn("/basic-chaos/locks/basic-chaos-asg", ssm.params)
        self.assertEqual(ssm.delete_calls, 0)
        update_calls = [kw for op, kw in asg.calls if op == "update"]
        self.assertTrue(all("DesiredCapacity" not in kw for kw in update_calls))

    def test_rollback_pending_on_async_exit_retry_and_locked_target_check(self) -> None:
        # Async exit_standby leaves target in ExitingStandby -> both initial call AND retry return exiting_standby_pending
        asg_async = _StatefulFakeAsg(min_size=2, desired=2, max_size=3, async_exit_standby=True)
        ssm = _FakeSsm()
        res = sc03.run_scenario_03(
            {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
            sts_client=_make_sts(),
            asg_client=asg_async,
            ec2_client=_make_ec2(),
            elbv2_client=_make_elbv2(),
            ssm_client=ssm,
            expected_account_id=TEST_ACCOUNT,
        )
        rb1 = sc03.run_scenario_03(
            res["rollback_payload"],
            sts_client=_make_sts(),
            asg_client=asg_async,
            ec2_client=_make_ec2(),
            elbv2_client=_make_elbv2(),
            ssm_client=ssm,
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(rb1["status"], "exiting_standby_pending")
        self.assertIn("/basic-chaos/locks/basic-chaos-asg", ssm.params)

        # Retry while still ExitingStandby must return exiting_standby_pending (NOT raise RuntimeError)
        rb2 = sc03.run_scenario_03(
            res["rollback_payload"],
            sts_client=_make_sts(),
            asg_client=asg_async,
            ec2_client=_make_ec2(),
            elbv2_client=_make_elbv2(),
            ssm_client=ssm,
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(rb2["status"], "exiting_standby_pending")
        self.assertEqual(rb2["pending_in_service_ids"], ["i-002"])

        # Even if rollback payload omits instance_ids and AZ is empty, locked target_ids must still be verified
        asg_empty_az = _StatefulFakeAsg(
            instances=[
                {"InstanceId": "i-001", "AvailabilityZone": "us-east-1a", "LifecycleState": "InService", "HealthStatus": "Healthy"},
            ],
            min_size=2,
            desired=2,
        )
        rb_missing = sc03.run_scenario_03(
            {"asg_name": "basic-chaos-asg", "action": "rollback", "target_az": "us-east-1b", "dry_run": False},
            sts_client=_make_sts(),
            asg_client=asg_empty_az,
            ec2_client=_make_ec2(),
            elbv2_client=_make_elbv2(),
            ssm_client=ssm,
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(rb_missing["status"], "exiting_standby_pending")
        self.assertEqual(rb_missing["pending_in_service_ids"], ["i-002"])

        # Empty AZ with NO lock parameter must raise RuntimeError (never falsely return rolled_back)
        ssm_empty = _FakeSsm()
        with self.assertRaises(RuntimeError):
            sc03.run_scenario_03(
                {"asg_name": "basic-chaos-asg", "action": "rollback", "target_az": "us-east-1b", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=asg_empty_az,
                ec2_client=_make_ec2(),
                elbv2_client=_make_elbv2(),
                ssm_client=ssm_empty,
                expected_account_id=TEST_ACCOUNT,
            )

        # Malformed lock JSON or invalid schema on a NON-empty AZ must raise RuntimeError with exact message
        asg_populated = _StatefulFakeAsg(min_size=2, desired=2)
        for bad_val in (
            "{not-json",
            "{}",
            json.dumps({"lock_token": "t", "run_id": "r", "scenario": "03-az-standby", "target_ids": 123}),
            json.dumps({"lock_token": "t", "run_id": "r", "scenario": "03-az-standby", "target_ids": []}),
        ):
            ssm_bad = _FakeSsm()
            ssm_bad.params["/basic-chaos/locks/basic-chaos-asg"] = bad_val
            with self.assertRaises(RuntimeError) as bad_ctx:
                sc03.run_scenario_03(
                    {"asg_name": "basic-chaos-asg", "action": "rollback", "target_az": "us-east-1b", "dry_run": False},
                    sts_client=_make_sts(),
                    asg_client=asg_populated,
                    ec2_client=_make_ec2(),
                    elbv2_client=_make_elbv2(),
                    ssm_client=ssm_bad,
                    expected_account_id=TEST_ACCOUNT,
                )
            self.assertIn("Malformed chaos lock metadata", str(bad_ctx.exception))

        # Non-ParameterNotFound SSM read error must raise RuntimeError
        ssm_err = _FakeSsm()
        ssm_err.get_parameter = MagicMock(side_effect=RuntimeError("AccessDeniedException"))  # type: ignore[method-assign]
        with self.assertRaises(RuntimeError) as err_ctx:
            sc03.run_scenario_03(
                {"asg_name": "basic-chaos-asg", "action": "rollback", "target_az": "us-east-1b", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=asg_populated,
                ec2_client=_make_ec2(),
                elbv2_client=_make_elbv2(),
                ssm_client=ssm_err,
                expected_account_id=TEST_ACCOUNT,
            )
        self.assertIn("Failed to read chaos lock", str(err_ctx.exception))

    def test_rollback_rejects_entering_standby_and_out_of_scope_ids(self) -> None:
        asg = _StatefulFakeAsg(
            instances=[
                {"InstanceId": "i-001", "AvailabilityZone": "us-east-1a", "LifecycleState": "InService", "HealthStatus": "Healthy"},
                {"InstanceId": "i-002", "AvailabilityZone": "us-east-1b", "LifecycleState": "EnteringStandby", "HealthStatus": "Healthy"},
            ],
            min_size=1,
            desired=1,
        )
        with self.assertRaises(RuntimeError):
            sc03.run_scenario_03(
                {"asg_name": "basic-chaos-asg", "action": "rollback", "target_az": "us-east-1b", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=asg,
                ec2_client=_make_ec2(),
                elbv2_client=_make_elbv2(),
                ssm_client=_FakeSsm(),
                expected_account_id=TEST_ACCOUNT,
            )
        # Out-of-scope instance_id must raise ValueError and NOT mutate ASG
        with self.assertRaises(ValueError):
            sc03.run_scenario_03(
                {
                    "asg_name": "basic-chaos-asg",
                    "action": "rollback",
                    "target_az": "us-east-1b",
                    "instance_ids": ["i-999"],
                    "dry_run": False,
                },
                sts_client=_make_sts(),
                asg_client=asg,
                ec2_client=_make_ec2(),
                elbv2_client=_make_elbv2(),
                ssm_client=_FakeSsm(),
                expected_account_id=TEST_ACCOUNT,
            )
        self.assertEqual(asg.calls, [])

    def test_enter_standby_failure_keeps_lock_and_reports_both_errors(self) -> None:
        asg = _StatefulFakeAsg(min_size=2, desired=2, fail_enter_standby=True, fail_restore_update=True)
        ssm = _FakeSsm()
        with self.assertRaises(RuntimeError) as ctx:
            sc03.run_scenario_03(
                {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=asg,
                ec2_client=_make_ec2(),
                elbv2_client=_make_elbv2(),
                ssm_client=ssm,
                expected_account_id=TEST_ACCOUNT,
            )
        self.assertIn("EnterStandby API failed", str(ctx.exception))
        self.assertIn("restore MinSize API failed", str(ctx.exception))
        self.assertIn("MinSize=2", str(ctx.exception))
        # Lock is intentionally kept on inject error so operator verifies AWS state first
        self.assertIn("/basic-chaos/locks/basic-chaos-asg", ssm.params)
        self.assertEqual(ssm.delete_calls, 0)


class TestFullStackTemplate(unittest.TestCase):
    def test_parameter_patterns_reject_shell_injection_and_invalid_aws_names(self) -> None:
        import re

        tpl_path = Path(__file__).resolve().parent.parent / "ha-tang" / "full-stack.yaml"
        text = tpl_path.read_text(encoding="utf-8")

        def extract_pattern(param_name: str) -> re.Pattern[str]:
            match = re.search(
                rf"^  {re.escape(param_name)}:\s*\n(?:    [^\n]+\n)*?    AllowedPattern:\s*'([^']+)'",
                text,
                re.MULTILINE,
            )
            self.assertIsNotNone(match, f"AllowedPattern missing for {param_name}")
            return re.compile(match.group(1))

        s3_pat = extract_pattern("AppArtifactS3Uri")
        self.assertIsNotNone(s3_pat.fullmatch("s3://basic-chaos-vego-24110226/event-tickets/v1.1.1/web.tar.gz"))
        for bad_uri in (
            "s3://bucket/team's-build.tar.gz",
            "s3://bucket/a;id;.tar.gz",
            "s3://bucket/$(whoami).tar.gz",
            "s3://bucket/with space.tar.gz",
            "s3://bucket/`id`.tar.gz",
        ):
            self.assertIsNone(s3_pat.fullmatch(bad_uri), f"Should reject unsafe URI: {bad_uri}")

        db_pat = extract_pattern("DbInstanceIdentifier")
        self.assertIsNotNone(db_pat.fullmatch("basic-chaos-pg"))
        for bad_db in ("basic--pg", "basic-pg-", "-basic-pg", "Basic-pg"):
            self.assertIsNone(db_pat.fullmatch(bad_db), f"Should reject invalid RDS ID: {bad_db}")

        alb_pat = extract_pattern("AlbName")
        self.assertIsNotNone(alb_pat.fullmatch("basic-chaos-alb"))
        for bad_alb in ("internal-alb", "-alb", "alb-"):
            self.assertIsNone(alb_pat.fullmatch(bad_alb), f"Should reject invalid ALB name: {bad_alb}")

        tg_pat = extract_pattern("TargetGroupName")
        self.assertIsNotNone(tg_pat.fullmatch("basic-chaos-tg"))
        for bad_tg in ("-tg", "tg-"):
            self.assertIsNone(tg_pat.fullmatch(bad_tg), f"Should reject invalid TG name: {bad_tg}")


if __name__ == "__main__":
    unittest.main()
