"""Chaos Scenario 01: Stop one EC2 instance in the ASG via AWS Lambda.

Paste directly into AWS Lambda Console (Python 3.12, LabRole, timeout >= 15s).
Set Lambda env var EXPECTED_ACCOUNT_ID=<your-aws-account-id> (e.g. 790881789221).
Defaults to dry_run=True; set JSON boolean "dry_run": false to execute.

Example inject event:
  {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": false}
Example rollback event (optional, before ASG terminates the stopped instance):
  {"asg_name": "basic-chaos-asg", "action": "rollback", "target_instance_id": "i-...", "dry_run": false}
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

DEFAULT_REGION = "us-east-1"
DEFAULT_PROJECT = "basic-chaos-engineering"
DEFAULT_OWNER = "24110226-24110195"
LOCK_TTL_SECONDS = 300


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_utc(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_dry_run(payload: dict[str, Any]) -> bool:
    if "dry_run" not in payload:
        return True
    val = payload["dry_run"]
    if not isinstance(val, bool):
        raise ValueError("dry_run must be a JSON boolean (true or false)")
    return val


def _tags_to_dict(tag_list: list[dict[str, Any]] | None) -> dict[str, str]:
    return {str(t["Key"]): str(t["Value"]) for t in (tag_list or []) if "Key" in t}


def _lock_param_name(asg_name: str) -> str:
    return f"/basic-chaos/locks/{asg_name}"


def _acquire_asg_lock(
    ssm_client: Any,
    asg_name: str,
    run_id: str,
    scenario: str,
    target_ids: list[str],
    ttl_s: int = LOCK_TTL_SECONDS,
) -> str:
    name = _lock_param_name(asg_name)
    now = _utc_now()
    lock_token = uuid.uuid4().hex
    value = json.dumps(
        {
            "lock_token": lock_token,
            "run_id": run_id,
            "scenario": scenario,
            "target_ids": list(target_ids),
            "expires_utc": _iso_utc(now + timedelta(seconds=ttl_s)),
        }
    )
    try:
        ssm_client.put_parameter(Name=name, Value=value, Type="String", Overwrite=False)
        return lock_token
    except Exception as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
        if code != "ParameterAlreadyExists" and "ParameterAlreadyExists" not in type(exc).__name__:
            raise
    existing = ssm_client.get_parameter(Name=name).get("Parameter", {}).get("Value", "")
    raise RuntimeError(
        f"Safety stop: chaos lock already exists on {asg_name} ({name}={existing}); "
        f"verify ASG/ALB stability and delete the lock parameter manually before starting a new run"
    )


def _describe_verified_asg(asg_client: Any, asg_name: str, project: str, owner: str) -> dict[str, Any]:
    groups = asg_client.describe_auto_scaling_groups(AutoScalingGroupNames=[asg_name]).get(
        "AutoScalingGroups", []
    )
    if not groups:
        raise ValueError(f"Auto Scaling Group not found: {asg_name}")
    group = groups[0]
    tags = _tags_to_dict(group.get("Tags"))
    if tags.get("Project") != project or tags.get("Owner") != owner:
        raise ValueError(
            f"ASG tag guardrail failed on {asg_name}: got Project={tags.get('Project')}, Owner={tags.get('Owner')}"
        )
    return group


def _verify_ec2_tags(ec2_client: Any, instance_id: str, project: str, owner: str) -> None:
    reservations = ec2_client.describe_instances(InstanceIds=[instance_id]).get("Reservations", [])
    if not reservations or not reservations[0].get("Instances"):
        raise ValueError(f"EC2 instance not found: {instance_id}")
    tags = _tags_to_dict(reservations[0]["Instances"][0].get("Tags"))
    if tags.get("Project") != project or tags.get("Owner") != owner:
        raise ValueError(
            f"Tag guardrail failed on {instance_id}: got Project={tags.get('Project')}, Owner={tags.get('Owner')}"
        )


def _require_alb_surviving_target(
    elbv2_client: Any, target_group_arns: list[str], excluded_ids: set[str]
) -> None:
    if not target_group_arns:
        raise RuntimeError("Safety stop: ASG has no attached ALB Target Group to verify live target health")
    for tg_arn in target_group_arns:
        resp = elbv2_client.describe_target_health(TargetGroupArn=tg_arn)
        surviving = [
            item["Target"]["Id"]
            for item in resp.get("TargetHealthDescriptions", [])
            if item.get("TargetHealth", {}).get("State") == "healthy"
            and item.get("Target", {}).get("Id") not in excluded_ids
        ]
        if len(surviving) < 1:
            raise RuntimeError(
                f"Safety stop: Target Group {tg_arn} would have 0 healthy targets outside {sorted(excluded_ids)}"
            )


def run_scenario_01(
    event: dict[str, Any] | None,
    *,
    sts_client: Any,
    asg_client: Any,
    ec2_client: Any,
    elbv2_client: Any,
    ssm_client: Any,
    region: str = DEFAULT_REGION,
    expected_account_id: str | None = None,
    project: str | None = None,
    owner: str | None = None,
) -> dict[str, Any]:
    payload = event or {}
    run_id = str(payload.get("run_id") or f"sc01-{uuid.uuid4().hex[:8]}")
    action = str(payload.get("action", "inject")).lower()
    dry_run = _parse_dry_run(payload)

    pinned_project = project or os.environ.get("PROJECT") or DEFAULT_PROJECT
    pinned_owner = owner or os.environ.get("OWNER") or DEFAULT_OWNER
    pinned_account = expected_account_id if expected_account_id is not None else os.environ.get("EXPECTED_ACCOUNT_ID", "")
    asg_name = str(os.environ.get("ASG_NAME") or payload.get("asg_name") or "")

    if region != DEFAULT_REGION:
        raise ValueError(f"Region guardrail failed: expected {DEFAULT_REGION}, got {region}")
    if not pinned_account:
        raise ValueError("Account guardrail failed: EXPECTED_ACCOUNT_ID must be configured")
    if not asg_name:
        raise ValueError("asg_name is required")

    account_id = sts_client.get_caller_identity()["Account"]
    if account_id != pinned_account:
        raise ValueError(f"Account guardrail failed: expected {pinned_account}, got {account_id}")

    group = _describe_verified_asg(asg_client, asg_name, pinned_project, pinned_owner)
    asg_instances = group.get("Instances", [])
    asg_ids = {i["InstanceId"] for i in asg_instances}

    base_result: dict[str, Any] = {
        "run_id": run_id,
        "timestamp_utc": _iso_utc(),
        "scenario": "01-stop-ec2",
        "action": action,
        "dry_run": dry_run,
        "account_id": account_id,
        "region": region,
        "asg_name": asg_name,
    }

    if action == "rollback":
        target_id = str(payload.get("target_instance_id") or "")
        if not target_id or target_id not in asg_ids:
            raise ValueError(f"target_instance_id must be a member of {asg_name}")
        _verify_ec2_tags(ec2_client, target_id, pinned_project, pinned_owner)
        if not dry_run:
            ec2_client.start_instances(InstanceIds=[target_id])
        return {
            **base_result,
            "target_instance_id": target_id,
            "status": "dry_run" if dry_run else "started",
            "lock_cleanup_hint": f"After confirming 2 healthy targets on ALB/ASG, delete {_lock_param_name(asg_name)}",
        }

    if action != "inject":
        raise ValueError(f"Unsupported action: {action}")

    non_in_service = [i["InstanceId"] for i in asg_instances if i.get("LifecycleState") != "InService"]
    if non_in_service:
        raise RuntimeError(f"Safety stop: all ASG instances must be InService before inject; found non-InService: {non_in_service}")

    healthy = [i for i in asg_instances if i.get("HealthStatus") == "Healthy"]
    healthy_azs = {i["AvailabilityZone"] for i in healthy}
    if len(healthy) < 2 or len(healthy_azs) < 2:
        raise RuntimeError(
            f"Safety stop: need >=2 healthy InService instances across >=2 AZs, found {len(healthy)} in {sorted(healthy_azs)}"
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
    _verify_ec2_tags(ec2_client, target_id, pinned_project, pinned_owner)
    _require_alb_surviving_target(elbv2_client, list(group.get("TargetGroupARNs") or []), {target_id})

    if not dry_run:
        _acquire_asg_lock(ssm_client, asg_name, run_id, "01-stop-ec2", [target_id])
        try:
            ec2_client.stop_instances(InstanceIds=[target_id])
        except Exception as exc:
            raise RuntimeError(
                f"StopInstances error ({exc}); lock {_lock_param_name(asg_name)} intentionally kept—"
                f"verify EC2/ALB/ASG state before deleting lock manually"
            ) from exc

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
        ssm_client=boto3.client("ssm", region_name=region),
        region=region,
    )
