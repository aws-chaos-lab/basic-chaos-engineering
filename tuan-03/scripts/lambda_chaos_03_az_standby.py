"""Chaos Scenario 03: Simulate single-AZ app outage via ASG EnterStandby / ExitStandby.

Paste directly into AWS Lambda Console (Python 3.12, LabRole, timeout >= 15s).
Defaults to dry_run=True; set "dry_run": false in the test event to execute.

Example inject event (hold for 2 minutes, then run rollback):
  {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": false}
Example rollback event:
  {"asg_name": "basic-chaos-asg", "action": "rollback", "target_az": "us-east-1b",
   "restore_min": 2, "restore_desired": 2, "dry_run": false}
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Any

DEFAULT_REGION = "us-east-1"
DEFAULT_PROJECT = "basic-chaos-engineering"
DEFAULT_OWNER = "24110226-24110195"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _tags_to_dict(tag_list: list[dict[str, str]] | None) -> dict[str, str]:
    return {t["Key"]: t["Value"] for t in (tag_list or []) if "Key" in t}


def _verify_all_tags(ec2_client: Any, instance_ids: list[str], project: str, owner: str) -> None:
    reservations = ec2_client.describe_instances(InstanceIds=instance_ids).get("Reservations", [])
    found: dict[str, dict[str, str]] = {}
    for res in reservations:
        for inst in res.get("Instances", []):
            found[inst["InstanceId"]] = _tags_to_dict(inst.get("Tags"))
    for iid in instance_ids:
        tags = found.get(iid)
        if tags is None:
            raise ValueError(f"EC2 instance not found: {iid}")
        if tags.get("Project") != project or tags.get("Owner") != owner:
            raise ValueError(
                f"Tag guardrail failed on {iid}: got Project={tags.get('Project')}, Owner={tags.get('Owner')}"
            )


def run_scenario_03(
    event: dict[str, Any] | None,
    *,
    sts_client: Any,
    asg_client: Any,
    ec2_client: Any,
    region: str = DEFAULT_REGION,
) -> dict[str, Any]:
    payload = event or {}
    run_id = str(payload.get("run_id") or f"sc03-{uuid.uuid4().hex[:8]}")
    action = str(payload.get("action", "inject")).lower()
    dry_run = bool(payload.get("dry_run", True))
    project = str(payload.get("project") or os.environ.get("PROJECT", DEFAULT_PROJECT))
    owner = str(payload.get("owner") or os.environ.get("OWNER", DEFAULT_OWNER))
    asg_name = str(payload.get("asg_name") or os.environ.get("ASG_NAME", ""))
    target_az = str(payload.get("target_az") or "")
    expected_account = str(payload.get("expected_account_id") or os.environ.get("EXPECTED_ACCOUNT_ID", ""))

    if region != DEFAULT_REGION:
        raise ValueError(f"Region guardrail failed: expected {DEFAULT_REGION}, got {region}")
    if not asg_name:
        raise ValueError("asg_name is required")
    if not target_az:
        raise ValueError("target_az is required (e.g. 'us-east-1b')")

    account_id = sts_client.get_caller_identity()["Account"]
    if expected_account and account_id != expected_account:
        raise ValueError(f"Account guardrail failed: expected {expected_account}, got {account_id}")

    groups = asg_client.describe_auto_scaling_groups(AutoScalingGroupNames=[asg_name]).get(
        "AutoScalingGroups", []
    )
    if not groups:
        raise ValueError(f"Auto Scaling Group not found: {asg_name}")
    group = groups[0]
    instances = group.get("Instances", [])
    orig_min = int(group["MinSize"])
    orig_desired = int(group["DesiredCapacity"])

    base_result: dict[str, Any] = {
        "run_id": run_id,
        "timestamp_utc": _utc_now(),
        "scenario": "03-az-standby",
        "action": action,
        "dry_run": dry_run,
        "account_id": account_id,
        "region": region,
        "asg_name": asg_name,
        "target_az": target_az,
    }

    if action == "rollback":
        explicit_ids = payload.get("instance_ids") or []
        standby_ids = (
            list(explicit_ids)
            if explicit_ids
            else [
                i["InstanceId"]
                for i in instances
                if i.get("AvailabilityZone") == target_az and i.get("LifecycleState") == "Standby"
            ]
        )
        restore_min = int(payload.get("restore_min", 2))
        restore_desired = int(payload.get("restore_desired", 2))

        if standby_ids:
            _verify_all_tags(ec2_client, standby_ids, project, owner)
            if not dry_run:
                asg_client.exit_standby(InstanceIds=standby_ids, AutoScalingGroupName=asg_name)
        if not dry_run:
            asg_client.update_auto_scaling_group(
                AutoScalingGroupName=asg_name,
                MinSize=restore_min,
                DesiredCapacity=restore_desired,
            )
        return {
            **base_result,
            "exited_standby_ids": standby_ids,
            "restored_min": restore_min,
            "restored_desired": restore_desired,
            "status": "dry_run" if dry_run else "rolled_back",
        }

    if action != "inject":
        raise ValueError(f"Unsupported action: {action}")

    in_target_az = [
        i for i in instances if i.get("AvailabilityZone") == target_az and i.get("LifecycleState") == "InService"
    ]
    surviving = [
        i
        for i in instances
        if i.get("AvailabilityZone") != target_az
        and i.get("LifecycleState") == "InService"
        and i.get("HealthStatus") == "Healthy"
    ]
    if not in_target_az:
        raise ValueError(f"No InService instances found in target_az={target_az}")
    if len(surviving) < 1:
        raise RuntimeError(
            f"Safety stop: must keep >=1 healthy InService instance outside {target_az}, found 0"
        )

    target_ids = [i["InstanceId"] for i in in_target_az]
    _verify_all_tags(ec2_client, target_ids, project, owner)

    new_desired = max(1, orig_desired - len(target_ids))
    lowered_min = orig_min > new_desired
    if not dry_run:
        if lowered_min:
            asg_client.update_auto_scaling_group(
                AutoScalingGroupName=asg_name,
                MinSize=new_desired,
            )
        asg_client.enter_standby(
            InstanceIds=target_ids,
            AutoScalingGroupName=asg_name,
            ShouldDecrementDesiredCapacity=True,
        )

    return {
        **base_result,
        "standby_instance_ids": target_ids,
        "surviving_instance_ids": [i["InstanceId"] for i in surviving],
        "original_min": orig_min,
        "original_desired": orig_desired,
        "temporary_min": new_desired if lowered_min else orig_min,
        "status": "dry_run" if dry_run else "entered_standby",
        "rollback_payload": {
            "asg_name": asg_name,
            "action": "rollback",
            "target_az": target_az,
            "instance_ids": target_ids,
            "restore_min": orig_min,
            "restore_desired": orig_desired,
            "dry_run": False,
        },
    }


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    import boto3

    region = os.environ.get("AWS_REGION", DEFAULT_REGION)
    return run_scenario_03(
        event,
        sts_client=boto3.client("sts", region_name=region),
        asg_client=boto3.client("autoscaling", region_name=region),
        ec2_client=boto3.client("ec2", region_name=region),
        region=region,
    )
