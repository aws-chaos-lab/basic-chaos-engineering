"""Chaos Scenario 01: Stop one EC2 instance in the ASG via AWS Lambda.

Paste directly into AWS Lambda Console (Python 3.12, LabRole, timeout >= 15s).
Defaults to dry_run=True; set "dry_run": false in the test event to execute.

Example inject event:
  {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": false}
Example rollback event (optional, before ASG terminates the stopped instance):
  {"asg_name": "basic-chaos-asg", "action": "rollback", "target_instance_id": "i-...", "dry_run": false}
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


def _describe_asg(asg_client: Any, asg_name: str) -> dict[str, Any]:
    groups = asg_client.describe_auto_scaling_groups(AutoScalingGroupNames=[asg_name]).get(
        "AutoScalingGroups", []
    )
    if not groups:
        raise ValueError(f"Auto Scaling Group not found: {asg_name}")
    return groups[0]


def _verify_ec2_tags(ec2_client: Any, instance_id: str, project: str, owner: str) -> dict[str, Any]:
    reservations = ec2_client.describe_instances(InstanceIds=[instance_id]).get("Reservations", [])
    if not reservations or not reservations[0].get("Instances"):
        raise ValueError(f"EC2 instance not found: {instance_id}")
    inst = reservations[0]["Instances"][0]
    tags = _tags_to_dict(inst.get("Tags"))
    if tags.get("Project") != project or tags.get("Owner") != owner:
        raise ValueError(
            f"Tag guardrail failed on {instance_id}: got Project={tags.get('Project')}, Owner={tags.get('Owner')}"
        )
    return inst


def _check_elb_healthy_count(elbv2_client: Any, target_group_arn: str) -> int:
    resp = elbv2_client.describe_target_health(TargetGroupArn=target_group_arn)
    return sum(
        1
        for item in resp.get("TargetHealthDescriptions", [])
        if item.get("TargetHealth", {}).get("State") == "healthy"
    )


def run_scenario_01(
    event: dict[str, Any] | None,
    *,
    sts_client: Any,
    asg_client: Any,
    ec2_client: Any,
    elbv2_client: Any | None = None,
    region: str = DEFAULT_REGION,
) -> dict[str, Any]:
    payload = event or {}
    run_id = str(payload.get("run_id") or f"sc01-{uuid.uuid4().hex[:8]}")
    action = str(payload.get("action", "inject")).lower()
    dry_run = bool(payload.get("dry_run", True))
    project = str(payload.get("project") or os.environ.get("PROJECT", DEFAULT_PROJECT))
    owner = str(payload.get("owner") or os.environ.get("OWNER", DEFAULT_OWNER))
    asg_name = str(payload.get("asg_name") or os.environ.get("ASG_NAME", ""))
    target_group_arn = str(payload.get("target_group_arn") or os.environ.get("TARGET_GROUP_ARN", ""))
    expected_account = str(payload.get("expected_account_id") or os.environ.get("EXPECTED_ACCOUNT_ID", ""))

    if region != DEFAULT_REGION:
        raise ValueError(f"Region guardrail failed: expected {DEFAULT_REGION}, got {region}")
    if not asg_name:
        raise ValueError("asg_name is required")

    account_id = sts_client.get_caller_identity()["Account"]
    if expected_account and account_id != expected_account:
        raise ValueError(f"Account guardrail failed: expected {expected_account}, got {account_id}")

    base_result: dict[str, Any] = {
        "run_id": run_id,
        "timestamp_utc": _utc_now(),
        "scenario": "01-stop-ec2",
        "action": action,
        "dry_run": dry_run,
        "account_id": account_id,
        "region": region,
        "asg_name": asg_name,
    }

    if action == "rollback":
        target_id = str(payload.get("target_instance_id") or "")
        if not target_id:
            raise ValueError("target_instance_id is required for rollback")
        _verify_ec2_tags(ec2_client, target_id, project, owner)
        if not dry_run:
            ec2_client.start_instances(InstanceIds=[target_id])
        return {**base_result, "target_instance_id": target_id, "status": "dry_run" if dry_run else "started"}

    if action != "inject":
        raise ValueError(f"Unsupported action: {action}")

    group = _describe_asg(asg_client, asg_name)
    healthy = [
        i
        for i in group.get("Instances", [])
        if i.get("LifecycleState") == "InService" and i.get("HealthStatus") == "Healthy"
    ]
    healthy_azs = {i["AvailabilityZone"] for i in healthy}
    if len(healthy) < 2 or len(healthy_azs) < 2:
        raise RuntimeError(
            f"Safety stop: need >=2 healthy InService instances across >=2 AZs, found {len(healthy)} in {sorted(healthy_azs)}"
        )

    if target_group_arn and elbv2_client is not None:
        elb_healthy = _check_elb_healthy_count(elbv2_client, target_group_arn)
        if elb_healthy < 2:
            raise RuntimeError(f"Safety stop: ALB target group has only {elb_healthy} healthy target(s)")

    wanted_id = str(payload.get("target_instance_id") or "")
    wanted_az = str(payload.get("target_az") or "")
    candidates = sorted(healthy, key=lambda i: (i["AvailabilityZone"], i["InstanceId"]))
    if wanted_id:
        candidates = [i for i in candidates if i["InstanceId"] == wanted_id]
    elif wanted_az:
        candidates = [i for i in candidates if i["AvailabilityZone"] == wanted_az]
    if not candidates:
        raise ValueError("No healthy InService instance matches target_instance_id / target_az")

    chosen = candidates[0]
    target_id = chosen["InstanceId"]
    _verify_ec2_tags(ec2_client, target_id, project, owner)

    if not dry_run:
        ec2_client.stop_instances(InstanceIds=[target_id])

    return {
        **base_result,
        "target_instance_id": target_id,
        "target_az": chosen["AvailabilityZone"],
        "healthy_before": len(healthy),
        "status": "dry_run" if dry_run else "stopped",
        "rollback_hint": f"ASG will replace {target_id}; emergency restart: action='rollback', target_instance_id='{target_id}'",
    }


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    import boto3

    region = os.environ.get("AWS_REGION", DEFAULT_REGION)
    return run_scenario_01(
        event,
        sts_client=boto3.client("sts", region_name=region),
        asg_client=boto3.client("autoscaling", region_name=region),
        ec2_client=boto3.client("ec2", region_name=region),
        elbv2_client=boto3.client("elbv2", region_name=region),
        region=region,
    )
