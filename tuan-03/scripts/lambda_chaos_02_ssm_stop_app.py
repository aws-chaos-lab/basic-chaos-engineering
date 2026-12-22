"""Chaos Scenario 02: Stop event-tickets.service on one EC2 via SSM Run Command.

Paste directly into AWS Lambda Console (Python 3.12, LabRole, timeout >= 15s).
Keeps the EC2 running so ALB marks it unhealthy and ASG replaces it via ELB health check.
Defaults to dry_run=True; set "dry_run": false in the test event to execute.

Example inject event:
  {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": false}
Example rollback event (restart service if aborting early):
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
DEFAULT_SERVICE = "event-tickets.service"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _tags_to_dict(tag_list: list[dict[str, str]] | None) -> dict[str, str]:
    return {t["Key"]: t["Value"] for t in (tag_list or []) if "Key" in t}


def _verify_ec2_tags(ec2_client: Any, instance_id: str, project: str, owner: str) -> None:
    reservations = ec2_client.describe_instances(InstanceIds=[instance_id]).get("Reservations", [])
    if not reservations or not reservations[0].get("Instances"):
        raise ValueError(f"EC2 instance not found: {instance_id}")
    tags = _tags_to_dict(reservations[0]["Instances"][0].get("Tags"))
    if tags.get("Project") != project or tags.get("Owner") != owner:
        raise ValueError(
            f"Tag guardrail failed on {instance_id}: got Project={tags.get('Project')}, Owner={tags.get('Owner')}"
        )


def _require_ssm_online(ssm_client: Any, instance_id: str) -> None:
    info_list = ssm_client.describe_instance_information(
        Filters=[{"Key": "InstanceIds", "Values": [instance_id]}]
    ).get("InstanceInformationList", [])
    if not info_list or info_list[0].get("PingStatus") != "Online":
        raise RuntimeError(f"Target {instance_id} is not Online in SSM")


def run_scenario_02(
    event: dict[str, Any] | None,
    *,
    sts_client: Any,
    asg_client: Any,
    ec2_client: Any,
    ssm_client: Any,
    region: str = DEFAULT_REGION,
) -> dict[str, Any]:
    payload = event or {}
    run_id = str(payload.get("run_id") or f"sc02-{uuid.uuid4().hex[:8]}")
    action = str(payload.get("action", "inject")).lower()
    dry_run = bool(payload.get("dry_run", True))
    project = str(payload.get("project") or os.environ.get("PROJECT", DEFAULT_PROJECT))
    owner = str(payload.get("owner") or os.environ.get("OWNER", DEFAULT_OWNER))
    asg_name = str(payload.get("asg_name") or os.environ.get("ASG_NAME", ""))
    service_name = str(payload.get("service_name") or DEFAULT_SERVICE)
    expected_account = str(payload.get("expected_account_id") or os.environ.get("EXPECTED_ACCOUNT_ID", ""))

    if region != DEFAULT_REGION:
        raise ValueError(f"Region guardrail failed: expected {DEFAULT_REGION}, got {region}")
    if not asg_name:
        raise ValueError("asg_name is required")
    if not service_name.replace("-", "").replace("_", "").replace(".", "").isalnum():
        raise ValueError(f"Invalid service_name: {service_name}")

    account_id = sts_client.get_caller_identity()["Account"]
    if expected_account and account_id != expected_account:
        raise ValueError(f"Account guardrail failed: expected {expected_account}, got {account_id}")

    base_result: dict[str, Any] = {
        "run_id": run_id,
        "timestamp_utc": _utc_now(),
        "scenario": "02-ssm-stop-app",
        "action": action,
        "dry_run": dry_run,
        "account_id": account_id,
        "region": region,
        "asg_name": asg_name,
        "service_name": service_name,
    }

    if action == "rollback":
        target_id = str(payload.get("target_instance_id") or "")
        if not target_id:
            raise ValueError("target_instance_id is required for rollback")
        _verify_ec2_tags(ec2_client, target_id, project, owner)
        _require_ssm_online(ssm_client, target_id)
        commands = [f"systemctl start {service_name}", f"systemctl is-active {service_name}"]
        command_id = None
        if not dry_run:
            resp = ssm_client.send_command(
                InstanceIds=[target_id],
                DocumentName="AWS-RunShellScript",
                Comment=f"Chaos {run_id} rollback: start {service_name}",
                Parameters={"commands": commands},
            )
            command_id = resp["Command"]["CommandId"]
        return {
            **base_result,
            "target_instance_id": target_id,
            "ssm_command_id": command_id,
            "commands": commands,
            "status": "dry_run" if dry_run else "sent",
        }

    if action != "inject":
        raise ValueError(f"Unsupported action: {action}")

    groups = asg_client.describe_auto_scaling_groups(AutoScalingGroupNames=[asg_name]).get(
        "AutoScalingGroups", []
    )
    if not groups:
        raise ValueError(f"Auto Scaling Group not found: {asg_name}")
    group = groups[0]
    healthy = [
        i
        for i in group.get("Instances", [])
        if i.get("LifecycleState") == "InService" and i.get("HealthStatus") == "Healthy"
    ]
    healthy_azs = {i["AvailabilityZone"] for i in healthy}
    if len(healthy) < 2 or len(healthy_azs) < 2:
        raise RuntimeError(
            f"Safety stop: need >=2 healthy InService instances across >=2 AZs, found {len(healthy)}"
        )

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
    _require_ssm_online(ssm_client, target_id)

    commands = [
        f"systemctl stop {service_name}",
        f"systemctl is-active {service_name} || true",
    ]
    command_id = None
    if not dry_run:
        resp = ssm_client.send_command(
            InstanceIds=[target_id],
            DocumentName="AWS-RunShellScript",
            Comment=f"Chaos {run_id} inject: stop {service_name}",
            Parameters={"commands": commands},
        )
        command_id = resp["Command"]["CommandId"]

    return {
        **base_result,
        "target_instance_id": target_id,
        "target_az": chosen["AvailabilityZone"],
        "ssm_command_id": command_id,
        "commands": commands,
        "status": "dry_run" if dry_run else "sent",
        "rollback_hint": f"Invoke with action='rollback', target_instance_id='{target_id}', dry_run=false",
    }


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    import boto3

    region = os.environ.get("AWS_REGION", DEFAULT_REGION)
    return run_scenario_02(
        event,
        sts_client=boto3.client("sts", region_name=region),
        asg_client=boto3.client("autoscaling", region_name=region),
        ec2_client=boto3.client("ec2", region_name=region),
        ssm_client=boto3.client("ssm", region_name=region),
        region=region,
    )
