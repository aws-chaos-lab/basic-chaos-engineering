"""Chaos Scenario 04: Trigger RDS Multi-AZ ForceFailover via RebootDBInstance.

Paste directly into AWS Lambda Console (Python 3.12, LabRole, timeout >= 15s).
Set Lambda env var EXPECTED_ACCOUNT_ID=<your-aws-account-id> (e.g. 790881789221).
Optionally set ASG_NAME=basic-chaos-asg and DB_IDENTIFIER=basic-chaos-pg.
Defaults to dry_run=True; set JSON boolean "dry_run": false to execute.

Example inject event:
  {"asg_name": "basic-chaos-asg", "db_identifier": "basic-chaos-pg", "dry_run": false}
Example status/verify event (read-only check after failover):
  {"asg_name": "basic-chaos-asg", "db_identifier": "basic-chaos-pg", "action": "status", "duration_minutes": 30}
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
DEFAULT_EVENTS_DURATION_MINUTES = 30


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
        f"verify ASG/ALB/RDS stability and delete the lock parameter manually before starting a new run"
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


def _describe_verified_rds(rds_client: Any, db_identifier: str, project: str, owner: str) -> dict[str, Any]:
    dbs = rds_client.describe_db_instances(DBInstanceIdentifier=db_identifier).get("DBInstances", [])
    if not dbs:
        raise ValueError(f"RDS DB instance not found: {db_identifier}")
    db = dbs[0]
    tags = _tags_to_dict(db.get("TagList"))
    if tags.get("Project") != project or tags.get("Owner") != owner:
        raise ValueError(
            f"RDS tag guardrail failed on {db_identifier}: got Project={tags.get('Project')}, Owner={tags.get('Owner')}"
        )
    if not db.get("MultiAZ"):
        raise RuntimeError(f"Safety stop: RDS {db_identifier} is not Multi-AZ; ForceFailover is not allowed")
    if db.get("PubliclyAccessible"):
        raise RuntimeError(f"Safety stop: RDS {db_identifier} is publicly accessible")
    return db


def _require_alb_min_healthy(elbv2_client: Any, target_group_arns: list[str], min_healthy: int = 2) -> None:
    if not target_group_arns:
        raise RuntimeError("Safety stop: ASG has no attached ALB Target Group to verify live target health")
    for tg_arn in target_group_arns:
        resp = elbv2_client.describe_target_health(TargetGroupArn=tg_arn)
        healthy = [
            item["Target"]["Id"]
            for item in resp.get("TargetHealthDescriptions", [])
            if item.get("TargetHealth", {}).get("State") == "healthy"
        ]
        if len(healthy) < min_healthy:
            raise RuntimeError(
                f"Safety stop: Target Group {tg_arn} has {len(healthy)} healthy target(s), need >={min_healthy} before RDS failover"
            )


def _format_event_time(val: Any) -> str:
    if isinstance(val, datetime):
        return _iso_utc(val.astimezone(timezone.utc) if val.tzinfo else val.replace(tzinfo=timezone.utc))
    return str(val or "")


def _lock_cleanup_guidance(asg_name: str, db_identifier: str) -> str:
    return (
        f"Confirm RDS {db_identifier} is 'available' with primary AZ switched, verify old ticket lookup & new booking "
        f"idempotency, and confirm 2 ALB/ASG targets are healthy across 2 AZs before manually deleting "
        f"{_lock_param_name(asg_name)} (keep lock if uncertain; wait >=30s after deleting)"
    )


def run_scenario_04(
    event: dict[str, Any] | None,
    *,
    sts_client: Any,
    asg_client: Any,
    rds_client: Any,
    elbv2_client: Any,
    ssm_client: Any,
    region: str = DEFAULT_REGION,
    expected_account_id: str | None = None,
    project: str | None = None,
    owner: str | None = None,
) -> dict[str, Any]:
    payload = event or {}
    run_id = str(payload.get("run_id") or f"sc04-{uuid.uuid4().hex[:8]}")
    action = str(payload.get("action", "inject")).lower()
    dry_run = _parse_dry_run(payload)

    pinned_project = project or os.environ.get("PROJECT") or DEFAULT_PROJECT
    pinned_owner = owner or os.environ.get("OWNER") or DEFAULT_OWNER
    pinned_account = expected_account_id if expected_account_id is not None else os.environ.get("EXPECTED_ACCOUNT_ID", "")
    asg_name = str(os.environ.get("ASG_NAME") or payload.get("asg_name") or "")
    db_identifier = str(os.environ.get("DB_IDENTIFIER") or payload.get("db_identifier") or "")

    if region != DEFAULT_REGION:
        raise ValueError(f"Region guardrail failed: expected {DEFAULT_REGION}, got {region}")
    if not pinned_account:
        raise ValueError("Account guardrail failed: EXPECTED_ACCOUNT_ID must be configured")
    if not asg_name:
        raise ValueError("asg_name is required")
    if not db_identifier:
        raise ValueError("db_identifier is required")

    account_id = sts_client.get_caller_identity()["Account"]
    if account_id != pinned_account:
        raise ValueError(f"Account guardrail failed: expected {pinned_account}, got {account_id}")

    group = _describe_verified_asg(asg_client, asg_name, pinned_project, pinned_owner)
    db = _describe_verified_rds(rds_client, db_identifier, pinned_project, pinned_owner)

    base_result: dict[str, Any] = {
        "run_id": run_id,
        "timestamp_utc": _iso_utc(),
        "scenario": "04-rds-force-failover",
        "action": action,
        "dry_run": dry_run,
        "account_id": account_id,
        "region": region,
        "asg_name": asg_name,
        "db_identifier": db_identifier,
    }

    if action in {"status", "verify"}:
        raw_duration = payload.get("duration_minutes", DEFAULT_EVENTS_DURATION_MINUTES)
        if isinstance(raw_duration, bool) or not isinstance(raw_duration, int) or raw_duration < 1 or raw_duration > 1440:
            raise ValueError("duration_minutes must be an integer between 1 and 1440")
        events_resp = rds_client.describe_events(
            SourceIdentifier=db_identifier,
            SourceType="db-instance",
            Duration=raw_duration,
        )
        events = [
            {
                "date_utc": _format_event_time(item.get("Date")),
                "message": str(item.get("Message") or ""),
                "categories": list(item.get("EventCategories") or []),
            }
            for item in events_resp.get("Events", [])
        ]
        return {
            **base_result,
            "db_status": db.get("DBInstanceStatus"),
            "primary_az": db.get("AvailabilityZone"),
            "secondary_az": db.get("SecondaryAvailabilityZone"),
            "multi_az": bool(db.get("MultiAZ")),
            "recent_events": events,
            "status": "available" if db.get("DBInstanceStatus") == "available" else "in_progress",
            "lock_cleanup_hint": _lock_cleanup_guidance(asg_name, db_identifier),
        }

    if action != "inject":
        raise ValueError(f"Unsupported action: {action} (use 'inject' or 'status')")

    asg_instances = group.get("Instances", [])
    non_in_service = [i["InstanceId"] for i in asg_instances if i.get("LifecycleState") != "InService"]
    if non_in_service:
        raise RuntimeError(
            f"Safety stop: all ASG instances must be InService before RDS failover; found non-InService: {non_in_service}"
        )
    healthy = [i for i in asg_instances if i.get("HealthStatus") == "Healthy"]
    healthy_azs = {i["AvailabilityZone"] for i in healthy}
    if len(healthy) < 2 or len(healthy_azs) < 2:
        raise RuntimeError(
            f"Safety stop: need >=2 healthy InService instances across >=2 AZs, found {len(healthy)}"
        )
    _require_alb_min_healthy(elbv2_client, list(group.get("TargetGroupARNs") or []), min_healthy=2)

    db_status = str(db.get("DBInstanceStatus") or "")
    if db_status != "available":
        raise RuntimeError(
            f"Safety stop: RDS {db_identifier} must be 'available' before ForceFailover, got '{db_status}'"
        )
    secondary_az = db.get("SecondaryAvailabilityZone")
    if not secondary_az:
        raise RuntimeError(f"Safety stop: RDS {db_identifier} has no SecondaryAvailabilityZone reported")

    if not dry_run:
        _acquire_asg_lock(ssm_client, asg_name, run_id, "04-rds-force-failover", [db_identifier])
        try:
            rds_client.reboot_db_instance(DBInstanceIdentifier=db_identifier, ForceFailover=True)
        except Exception as exc:
            raise RuntimeError(
                f"RDS RebootDBInstance error ({exc}); lock {_lock_param_name(asg_name)} intentionally kept. "
                f"{_lock_cleanup_guidance(asg_name, db_identifier)}"
            ) from exc

    return {
        **base_result,
        "force_failover": True,
        "db_status_before": db_status,
        "primary_az_before": db.get("AvailabilityZone"),
        "secondary_az_before": secondary_az,
        "status": "dry_run" if dry_run else "rebooting_failover",
        "verify_payload": {
            "asg_name": asg_name,
            "db_identifier": db_identifier,
            "action": "status",
            "duration_minutes": DEFAULT_EVENTS_DURATION_MINUTES,
        },
        "lock_cleanup_hint": _lock_cleanup_guidance(asg_name, db_identifier),
    }


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    import boto3

    region = os.environ.get("AWS_REGION", DEFAULT_REGION)
    return run_scenario_04(
        event,
        sts_client=boto3.client("sts", region_name=region),
        asg_client=boto3.client("autoscaling", region_name=region),
        rds_client=boto3.client("rds", region_name=region),
        elbv2_client=boto3.client("elbv2", region_name=region),
        ssm_client=boto3.client("ssm", region_name=region),
        region=region,
    )
