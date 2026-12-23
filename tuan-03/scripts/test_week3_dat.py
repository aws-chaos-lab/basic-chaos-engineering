"""Local unit tests for Week 3 scripts (Dat's part: scenarios 04-05).

Runs completely offline with Python stdlib (no AWS credentials or boto3 needed).
"""

from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

import lambda_chaos_04_rds_failover as sc04
import lambda_chaos_05_ssm_slow_db as sc05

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


def _make_asg(
    instances: list[dict] | None = None,
    tags: list[dict[str, str]] | None = None,
    tg_arns: list[str] | None = None,
) -> MagicMock:
    asg = MagicMock()
    asg.describe_auto_scaling_groups.return_value = {
        "AutoScalingGroups": [
            {
                "AutoScalingGroupName": "basic-chaos-asg",
                "MinSize": 2,
                "DesiredCapacity": 2,
                "MaxSize": 3,
                "Tags": tags if tags is not None else list(VALID_TAGS),
                "TargetGroupARNs": tg_arns if tg_arns is not None else [DEFAULT_TG_ARN],
                "Instances": instances
                or [
                    {"InstanceId": "i-001", "AvailabilityZone": "us-east-1a", "LifecycleState": "InService", "HealthStatus": "Healthy"},
                    {"InstanceId": "i-002", "AvailabilityZone": "us-east-1b", "LifecycleState": "InService", "HealthStatus": "Healthy"},
                ],
            }
        ]
    }
    return asg


def _make_elbv2(healthy_ids: list[str] | None = None) -> MagicMock:
    elbv2 = MagicMock()
    ids = healthy_ids if healthy_ids is not None else ["i-001", "i-002"]
    elbv2.describe_target_health.return_value = {
        "TargetHealthDescriptions": [
            {"Target": {"Id": iid}, "TargetHealth": {"State": "healthy"}} for iid in ids
        ]
    }
    return elbv2


def _make_rds(
    *,
    status: str = "available",
    multi_az: bool = True,
    public: bool = False,
    primary_az: str = "us-east-1a",
    secondary_az: str | None = "us-east-1b",
    tags: list[dict[str, str]] | None = None,
) -> MagicMock:
    rds = MagicMock()
    db_info: dict = {
        "DBInstanceIdentifier": "basic-chaos-pg",
        "DBInstanceStatus": status,
        "MultiAZ": multi_az,
        "PubliclyAccessible": public,
        "AvailabilityZone": primary_az,
        "TagList": tags if tags is not None else list(VALID_TAGS),
    }
    if secondary_az is not None:
        db_info["SecondaryAvailabilityZone"] = secondary_az
    rds.describe_db_instances.return_value = {"DBInstances": [db_info]}
    rds.describe_events.return_value = {
        "Events": [
            {
                "Date": datetime(2026, 12, 23, 8, 20, 0, tzinfo=timezone.utc),
                "Message": "Multi-AZ instance failover completed",
                "EventCategories": ["failover"],
            }
        ]
    }
    return rds


class TestScenario04RdsFailover(unittest.TestCase):
    def test_dry_run_inject_lock_overlap_and_status(self) -> None:
        sts, asg, rds, elbv2, ssm = _make_sts(), _make_asg(), _make_rds(), _make_elbv2(), _FakeSsm()

        res_dry = sc04.run_scenario_04(
            {"asg_name": "basic-chaos-asg", "db_identifier": "basic-chaos-pg"},
            sts_client=sts,
            asg_client=asg,
            rds_client=rds,
            elbv2_client=elbv2,
            ssm_client=ssm,
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(res_dry["status"], "dry_run")
        rds.reboot_db_instance.assert_not_called()
        self.assertEqual(ssm.params, {})

        res_live = sc04.run_scenario_04(
            {"asg_name": "basic-chaos-asg", "db_identifier": "basic-chaos-pg", "dry_run": False},
            sts_client=sts,
            asg_client=asg,
            rds_client=rds,
            elbv2_client=elbv2,
            ssm_client=ssm,
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(res_live["status"], "rebooting_failover")
        self.assertEqual(res_live["primary_az_before"], "us-east-1a")
        self.assertEqual(res_live["secondary_az_before"], "us-east-1b")
        rds.reboot_db_instance.assert_called_once_with(
            DBInstanceIdentifier="basic-chaos-pg", ForceFailover=True
        )
        self.assertIn("/basic-chaos/locks/basic-chaos-asg", ssm.params)

        # Shared SSM lock blocks concurrent Scenario 05 on the same ASG
        with self.assertRaises(RuntimeError):
            sc05.run_scenario_05(
                {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
                sts_client=sts,
                asg_client=asg,
                ec2_client=_make_ec2(),
                ssm_client=ssm,
                elbv2_client=elbv2,
                expected_account_id=TEST_ACCOUNT,
            )

        # Status check returns RDS status & events without deleting the lock
        rds_after = _make_rds(primary_az="us-east-1b", secondary_az="us-east-1a")
        res_status = sc04.run_scenario_04(
            res_live["verify_payload"],
            sts_client=sts,
            asg_client=asg,
            rds_client=rds_after,
            elbv2_client=elbv2,
            ssm_client=ssm,
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(res_status["status"], "available")
        self.assertEqual(res_status["primary_az"], "us-east-1b")
        self.assertEqual(len(res_status["recent_events"]), 1)
        self.assertIn("failover completed", res_status["recent_events"][0]["message"])
        self.assertEqual(ssm.delete_calls, 0)

    def test_guardrails_block_unsafe_rds_state_and_keep_lock_on_api_error(self) -> None:
        # Non-MultiAZ blocked
        with self.assertRaises(RuntimeError):
            sc04.run_scenario_04(
                {"asg_name": "basic-chaos-asg", "db_identifier": "basic-chaos-pg", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=_make_asg(),
                rds_client=_make_rds(multi_az=False),
                elbv2_client=_make_elbv2(),
                ssm_client=_FakeSsm(),
                expected_account_id=TEST_ACCOUNT,
            )

        # Public RDS blocked
        with self.assertRaises(RuntimeError):
            sc04.run_scenario_04(
                {"asg_name": "basic-chaos-asg", "db_identifier": "basic-chaos-pg", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=_make_asg(),
                rds_client=_make_rds(public=True),
                elbv2_client=_make_elbv2(),
                ssm_client=_FakeSsm(),
                expected_account_id=TEST_ACCOUNT,
            )

        # RDS not available blocked
        with self.assertRaises(RuntimeError):
            sc04.run_scenario_04(
                {"asg_name": "basic-chaos-asg", "db_identifier": "basic-chaos-pg", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=_make_asg(),
                rds_client=_make_rds(status="rebooting"),
                elbv2_client=_make_elbv2(),
                ssm_client=_FakeSsm(),
                expected_account_id=TEST_ACCOUNT,
            )

        # Wrong RDS tags blocked
        with self.assertRaises(ValueError):
            sc04.run_scenario_04(
                {"asg_name": "basic-chaos-asg", "db_identifier": "basic-chaos-pg", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=_make_asg(),
                rds_client=_make_rds(tags=[{"Key": "Project", "Value": "other"}]),
                elbv2_client=_make_elbv2(),
                ssm_client=_FakeSsm(),
                expected_account_id=TEST_ACCOUNT,
            )

        # ALB <2 healthy targets blocked
        with self.assertRaises(RuntimeError):
            sc04.run_scenario_04(
                {"asg_name": "basic-chaos-asg", "db_identifier": "basic-chaos-pg", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=_make_asg(),
                rds_client=_make_rds(),
                elbv2_client=_make_elbv2(healthy_ids=["i-001"]),
                ssm_client=_FakeSsm(),
                expected_account_id=TEST_ACCOUNT,
            )

        # Reboot API error keeps SSM lock (delete_calls == 0)
        rds_fail = _make_rds()
        rds_fail.reboot_db_instance.side_effect = RuntimeError("RDS timeout")
        ssm_fail = _FakeSsm()
        with self.assertRaises(RuntimeError):
            sc04.run_scenario_04(
                {"asg_name": "basic-chaos-asg", "db_identifier": "basic-chaos-pg", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=_make_asg(),
                rds_client=rds_fail,
                elbv2_client=_make_elbv2(),
                ssm_client=ssm_fail,
                expected_account_id=TEST_ACCOUNT,
            )
        self.assertIn("/basic-chaos/locks/basic-chaos-asg", ssm_fail.params)
        self.assertEqual(ssm_fail.delete_calls, 0)


class TestScenario05SsmSlowDb(unittest.TestCase):
    def test_inject_and_rollback_ssm_slow_db_and_lock_checklist(self) -> None:
        ssm = _FakeSsm()

        res_dry = sc05.run_scenario_05(
            {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b"},
            sts_client=_make_sts(),
            asg_client=_make_asg(),
            ec2_client=_make_ec2(),
            ssm_client=ssm,
            elbv2_client=_make_elbv2(),
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(res_dry["status"], "dry_run")
        self.assertEqual(len(ssm.sent_commands), 0)
        self.assertEqual(ssm.params, {})

        res_live = sc05.run_scenario_05(
            {
                "asg_name": "basic-chaos-asg",
                "target_az": "us-east-1b",
                "sleep_seconds": 2,
                "ttl_seconds": 120,
                "dry_run": False,
            },
            sts_client=_make_sts(),
            asg_client=_make_asg(),
            ec2_client=_make_ec2(),
            ssm_client=ssm,
            elbv2_client=_make_elbv2(),
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(res_live["status"], "sent")
        self.assertEqual(res_live["target_instance_id"], "i-002")
        self.assertEqual(res_live["ssm_command_id"], "cmd-1")
        self.assertIn("/basic-chaos/locks/basic-chaos-asg", ssm.params)
        joined_cmd = "\n".join(res_live["commands"])
        self.assertIn("/etc/event-tickets/slow-db.json", joined_cmd)
        self.assertIn('"sleep_seconds": 2.0', joined_cmd)

        rb = sc05.run_scenario_05(
            res_live["rollback_payload"],
            sts_client=_make_sts(),
            asg_client=_make_asg(),
            ec2_client=_make_ec2(),
            ssm_client=ssm,
            elbv2_client=_make_elbv2(),
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertEqual(rb["status"], "sent")
        self.assertIn("rm -f -- /etc/event-tickets/slow-db.json /etc/event-tickets/slow-db.json.tmp", rb["commands"])
        self.assertEqual(ssm.delete_calls, 0)
        for token in (
            "aws ssm list-commands",
            "--instance-id i-002",
            "Success/Failed/TimedOut/Cancelled",
            ">=30s",
        ):
            self.assertIn(token, rb["lock_cleanup_hint"])

    def test_guardrails_reject_invalid_params_path_offline_ssm_and_keep_lock(self) -> None:
        # Custom control file rejected
        with self.assertRaises(ValueError):
            sc05.run_scenario_05(
                {"asg_name": "basic-chaos-asg", "control_file": "/etc/passwd"},
                sts_client=_make_sts(),
                asg_client=_make_asg(),
                ec2_client=_make_ec2(),
                ssm_client=_FakeSsm(),
                elbv2_client=_make_elbv2(),
                expected_account_id=TEST_ACCOUNT,
            )

        # Invalid sleep_seconds and ttl_seconds rejected
        for bad_payload in (
            {"asg_name": "basic-chaos-asg", "sleep_seconds": 0},
            {"asg_name": "basic-chaos-asg", "sleep_seconds": 11},
            {"asg_name": "basic-chaos-asg", "sleep_seconds": float("nan")},
            {"asg_name": "basic-chaos-asg", "sleep_seconds": True},
            {"asg_name": "basic-chaos-asg", "ttl_seconds": 5},
            {"asg_name": "basic-chaos-asg", "ttl_seconds": 601},
            {"asg_name": "basic-chaos-asg", "ttl_seconds": 60.5},
            {"asg_name": "basic-chaos-asg", "ttl_seconds": False},
        ):
            with self.assertRaises(ValueError):
                sc05.run_scenario_05(
                    bad_payload,
                    sts_client=_make_sts(),
                    asg_client=_make_asg(),
                    ec2_client=_make_ec2(),
                    ssm_client=_FakeSsm(),
                    elbv2_client=_make_elbv2(),
                    expected_account_id=TEST_ACCOUNT,
                )

        # Target offline in SSM blocked
        with self.assertRaises(RuntimeError):
            sc05.run_scenario_05(
                {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=_make_asg(),
                ec2_client=_make_ec2(),
                ssm_client=_FakeSsm(online_ids=["i-001"]),
                elbv2_client=_make_elbv2(),
                expected_account_id=TEST_ACCOUNT,
            )

        # ALB 0 surviving healthy target blocked
        with self.assertRaises(RuntimeError):
            sc05.run_scenario_05(
                {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=_make_asg(),
                ec2_client=_make_ec2(),
                ssm_client=_FakeSsm(),
                elbv2_client=_make_elbv2(healthy_ids=["i-002"]),
                expected_account_id=TEST_ACCOUNT,
            )

        # SendCommand failure keeps SSM lock
        ssm_fail = _FakeSsm()
        ssm_fail.send_command = MagicMock(side_effect=RuntimeError("SSM timeout"))  # type: ignore[method-assign]
        with self.assertRaises(RuntimeError):
            sc05.run_scenario_05(
                {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": False},
                sts_client=_make_sts(),
                asg_client=_make_asg(),
                ec2_client=_make_ec2(),
                ssm_client=ssm_fail,
                elbv2_client=_make_elbv2(),
                expected_account_id=TEST_ACCOUNT,
            )
        self.assertIn("/basic-chaos/locks/basic-chaos-asg", ssm_fail.params)
        self.assertEqual(ssm_fail.delete_calls, 0)

        # Malformed lock during rollback emits WARNING and audits all ASG IDs
        ssm_bad = _FakeSsm()
        ssm_bad.params["/basic-chaos/locks/basic-chaos-asg"] = "{bad-json"
        rb_warn = sc05.run_scenario_05(
            {"asg_name": "basic-chaos-asg", "action": "rollback", "target_instance_id": "i-001", "dry_run": False},
            sts_client=_make_sts(),
            asg_client=_make_asg(),
            ec2_client=_make_ec2(),
            ssm_client=ssm_bad,
            elbv2_client=_make_elbv2(),
            expected_account_id=TEST_ACCOUNT,
        )
        self.assertTrue(rb_warn["lock_cleanup_hint"].startswith("WARNING:"))
        self.assertIn("--instance-id i-001", rb_warn["lock_cleanup_hint"])
        self.assertIn("--instance-id i-002", rb_warn["lock_cleanup_hint"])


if __name__ == "__main__":
    unittest.main()
