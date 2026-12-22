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


def _make_sts(account: str = "790881789221") -> MagicMock:
    sts = MagicMock()
    sts.get_caller_identity.return_value = {"Account": account}
    return sts


def _make_ec2(tags: list[dict[str, str]] | None = None) -> MagicMock:
    ec2 = MagicMock()
    tag_list = tags if tags is not None else [
        {"Key": "Project", "Value": "basic-chaos-engineering"},
        {"Key": "Owner", "Value": "24110226-24110195"},
    ]

    def _describe(InstanceIds: list[str]) -> dict:
        return {
            "Reservations": [
                {"Instances": [{"InstanceId": iid, "Tags": tag_list} for iid in InstanceIds]}
            ]
        }

    ec2.describe_instances.side_effect = _describe
    return ec2


def _make_asg(instances: list[dict] | None = None, min_size: int = 2, desired: int = 2) -> MagicMock:
    asg = MagicMock()
    insts = instances if instances is not None else [
        {"InstanceId": "i-001", "AvailabilityZone": "us-east-1a", "LifecycleState": "InService", "HealthStatus": "Healthy"},
        {"InstanceId": "i-002", "AvailabilityZone": "us-east-1b", "LifecycleState": "InService", "HealthStatus": "Healthy"},
    ]
    asg.describe_auto_scaling_groups.return_value = {
        "AutoScalingGroups": [
            {
                "AutoScalingGroupName": "basic-chaos-asg",
                "MinSize": min_size,
                "DesiredCapacity": desired,
                "MaxSize": 3,
                "Instances": insts,
            }
        ]
    }
    return asg


class TestProbeAndDashboard(unittest.TestCase):
    def test_probe_live_local_server_and_recovery(self) -> None:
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

                # Recovery time calculation: 2 failures then 10 consecutive 2xx
                rows = [
                    {"timestamp_utc": f"2026-12-22T00:00:{i:02d}.000Z", "ok": 0 if i < 2 else 1}
                    for i in range(12)
                ]
                self.assertEqual(probe_http.compute_recovery_seconds(rows), 2.0)
        finally:
            server.shutdown()
            server.server_close()

    def test_dashboard_template_renders_cleanly(self) -> None:
        body = render_dashboard.render_dashboard(
            "app/basic-chaos-alb/abc123",
            "targetgroup/basic-chaos-tg/def456",
            "basic-chaos-asg",
            "basic-chaos-pg",
        )
        serialized = json.dumps(body)
        self.assertNotIn("REPLACE_", serialized)
        self.assertEqual(len(body["widgets"]), 6)


class TestScenario01(unittest.TestCase):
    def test_inject_dry_run_and_execute(self) -> None:
        sts, asg, ec2 = _make_sts(), _make_asg(), _make_ec2()
        res_dry = sc01.run_scenario_01(
            {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b"},
            sts_client=sts,
            asg_client=asg,
            ec2_client=ec2,
        )
        self.assertEqual(res_dry["status"], "dry_run")
        ec2.stop_instances.assert_not_called()

        res_live = sc01.run_scenario_01(
            {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
            sts_client=sts,
            asg_client=asg,
            ec2_client=ec2,
        )
        self.assertEqual(res_live["status"], "stopped")
        self.assertEqual(res_live["target_instance_id"], "i-002")
        ec2.stop_instances.assert_called_once_with(InstanceIds=["i-002"])

    def test_guardrails_block_unsafe_state(self) -> None:
        with self.assertRaises(ValueError):
            sc01.run_scenario_01(
                {"asg_name": "basic-chaos-asg"},
                sts_client=_make_sts(),
                asg_client=_make_asg(),
                ec2_client=_make_ec2(),
                region="us-west-2",
            )
        one_inst_asg = _make_asg(
            [{"InstanceId": "i-001", "AvailabilityZone": "us-east-1a", "LifecycleState": "InService", "HealthStatus": "Healthy"}]
        )
        with self.assertRaises(RuntimeError):
            sc01.run_scenario_01(
                {"asg_name": "basic-chaos-asg", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=one_inst_asg,
                ec2_client=_make_ec2(),
            )
        with self.assertRaises(ValueError):
            sc01.run_scenario_01(
                {"asg_name": "basic-chaos-asg", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=_make_asg(),
                ec2_client=_make_ec2(tags=[{"Key": "Project", "Value": "wrong"}]),
            )


class TestScenario02(unittest.TestCase):
    def test_inject_and_rollback_ssm(self) -> None:
        ssm = MagicMock()
        ssm.describe_instance_information.return_value = {
            "InstanceInformationList": [{"InstanceId": "i-002", "PingStatus": "Online"}]
        }
        ssm.send_command.return_value = {"Command": {"CommandId": "cmd-123"}}

        res = sc02.run_scenario_02(
            {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
            sts_client=_make_sts(),
            asg_client=_make_asg(),
            ec2_client=_make_ec2(),
            ssm_client=ssm,
        )
        self.assertEqual(res["ssm_command_id"], "cmd-123")
        self.assertIn("systemctl stop event-tickets.service", res["commands"][0])

        rb = sc02.run_scenario_02(
            {"asg_name": "basic-chaos-asg", "action": "rollback", "target_instance_id": "i-002", "dry_run": False},
            sts_client=_make_sts(),
            asg_client=_make_asg(),
            ec2_client=_make_ec2(),
            ssm_client=ssm,
        )
        self.assertEqual(rb["status"], "sent")
        self.assertIn("systemctl start event-tickets.service", rb["commands"][0])


class TestScenario03(unittest.TestCase):
    def test_enter_standby_lowers_min_and_rollback_restores(self) -> None:
        asg = _make_asg(min_size=2, desired=2)
        res = sc03.run_scenario_03(
            {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
            sts_client=_make_sts(),
            asg_client=asg,
            ec2_client=_make_ec2(),
        )
        self.assertEqual(res["status"], "entered_standby")
        self.assertEqual(res["temporary_min"], 1)
        asg.update_auto_scaling_group.assert_called_once_with(AutoScalingGroupName="basic-chaos-asg", MinSize=1)
        asg.enter_standby.assert_called_once_with(
            InstanceIds=["i-002"], AutoScalingGroupName="basic-chaos-asg", ShouldDecrementDesiredCapacity=True
        )

        # Rollback using generated rollback_payload
        asg.reset_mock()
        rb = sc03.run_scenario_03(
            res["rollback_payload"],
            sts_client=_make_sts(),
            asg_client=asg,
            ec2_client=_make_ec2(),
        )
        self.assertEqual(rb["status"], "rolled_back")
        asg.exit_standby.assert_called_once_with(InstanceIds=["i-002"], AutoScalingGroupName="basic-chaos-asg")
        asg.update_auto_scaling_group.assert_called_once_with(
            AutoScalingGroupName="basic-chaos-asg", MinSize=2, DesiredCapacity=2
        )

    def test_blocks_if_no_surviving_az(self) -> None:
        asg = _make_asg(
            [{"InstanceId": "i-002", "AvailabilityZone": "us-east-1b", "LifecycleState": "InService", "HealthStatus": "Healthy"}]
        )
        with self.assertRaises(RuntimeError):
            sc03.run_scenario_03(
                {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=asg,
                ec2_client=_make_ec2(),
            )


if __name__ == "__main__":
    unittest.main()
