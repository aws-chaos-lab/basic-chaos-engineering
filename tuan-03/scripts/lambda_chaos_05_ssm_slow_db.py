"""Chaos Scenario 05: Inject TTL-guarded slow DB query mode on one EC2 via SSM.

Writes /etc/event-tickets/slow-db.json (0640 root:eventtickets, preserving
/etc/event-tickets 0750 root:eventtickets) on one EC2 instance in the ASG,
while keeping /health and the other EC2 healthy.

Paste directly into AWS Lambda Console (Python 3.12, LabRole, timeout >= 15s).
Set Lambda env var EXPECTED_ACCOUNT_ID=<your-aws-account-id> (e.g. 790881789221).
Optionally set ASG_NAME=basic-chaos-asg to pin the target ASG.
Defaults to dry_run=True; set JSON boolean "dry_run": false to execute.

Example inject event:
  {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "sleep_seconds": 2, "ttl_seconds": 120, "dry_run": false}
Example rollback event (use rollback_payload returned by inject):
  {"asg_name": "basic-chaos-asg", "action": "rollback", "target_instance_id": "i-...", "inject_run_id": "sc05-...", "inject_command_id": "cmd-...", "dry_run": false}
"""

from __future__ import annotations

import json
import math
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

DEFAULT_REGION = "us-east-1"
DEFAULT_PROJECT = "basic-chaos-engineering"
DEFAULT_OWNER = "24110226-24110195"
SCENARIO_NAME = "05-ssm-slow-db"
CONTROL_FILE_DIR = "/etc/event-tickets"
CONTROL_FILE_PATH = "/etc/event-tickets/slow-db.json"
CONTROL_FILE_OWNER = "root:eventtickets"
CONTROL_FILE_MODE = "0640"
DEFAULT_SLEEP_SECONDS = 2.0
MAX_SLEEP_SECONDS = 10.0
DEFAULT_TTL_SECONDS = 120
MIN_TTL_SECONDS = 10
MAX_TTL_SECONDS = 600
LOCK_TTL_SECONDS = 300
TERMINAL_SSM_STATUSES = frozenset({"Success", "Failed", "TimedOut", "Cancelled"})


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


def _parse_sleep_seconds(payload: dict[str, Any]) -> float:
    raw = payload.get("sleep_seconds", DEFAULT_SLEEP_SECONDS)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError("sleep_seconds must be a finite number")
    val = float(raw)
    if not math.isfinite(val) or val <= 0 or val > MAX_SLEEP_SECONDS:
        raise ValueError(f"sleep_seconds must be in (0, {MAX_SLEEP_SECONDS}]")
    return val


def _parse_ttl_seconds(payload: dict[str, Any]) -> int:
    raw = payload.get("ttl_seconds", DEFAULT_TTL_SECONDS)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError("ttl_seconds must be an integer")
    if raw < MIN_TTL_SECONDS or raw > MAX_TTL_SECONDS:
        raise ValueError(f"ttl_seconds must be between {MIN_TTL_SECONDS} and {MAX_TTL_SECONDS}")
    return raw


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


def _read_verified_lock(ssm_client: Any, asg_name: str) -> dict[str, Any]:
    name = _lock_param_name(asg_name)
    try:
        raw = ssm_client.get_parameter(Name=name).get("Parameter", {}).get("Value", "")
    except Exception as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
        if code == "ParameterNotFound" or "ParameterNotFound" in type(exc).__name__:
            raise RuntimeError(
                f"Safety stop: active chaos lock {name} not found; refusing to run rollback without a matching Scenario 05 run"
            ) from exc
        raise RuntimeError(f"Safety stop: failed to read chaos lock {name}: {exc}") from exc
    try:
        meta = json.loads(raw)
    except Exception as exc:
        raise RuntimeError(f"Safety stop: malformed chaos lock JSON in {name}: {exc}") from exc
    if (
        not isinstance(meta, dict)
        or not isinstance(meta.get("run_id"), str)
        or not meta["run_id"]
        or not isinstance(meta.get("scenario"), str)
        or not isinstance(meta.get("target_ids"), list)
        or not meta["target_ids"]
        or not all(isinstance(x, str) and x for x in meta["target_ids"])
    ):
        raise RuntimeError(f"Safety stop: invalid chaos lock metadata schema in {name}")
    return meta


def _require_inject_command_terminal(ssm_client: Any, command_id: str, instance_id: str) -> str:
    try:
        resp = ssm_client.get_command_invocation(CommandId=command_id, InstanceId=instance_id)
    except Exception as exc:
        raise RuntimeError(
            f"Safety stop: inject SSM command {command_id} on {instance_id} is not yet queryable/completed ({exc}); "
            f"wait for inject delivery before sending rollback"
        ) from exc
    status = str(resp.get("Status") or "")
    if status not in TERMINAL_SSM_STATUSES:
        raise RuntimeError(
            f"Safety stop: inject SSM command {command_id} on {instance_id} is still '{status}'; "
            f"wait until it reaches a terminal state ({'/'.join(sorted(TERMINAL_SSM_STATUSES))}) before rollback"
        )
    return status


def _lock_cleanup_guidance(asg_name: str, instance_ids: list[str], warning: str | None = None) -> str:
    unique_ids = sorted(set(instance_ids))
    checks = ", ".join(f"`aws ssm list-commands --region {DEFAULT_REGION} --instance-id {iid}`" for iid in unique_ids)
    prefix = f"{warning}. " if warning else ""
    return (
        f"{prefix}Check SSM Run Command history ({checks}) by timestamp, Comment, and InstanceIds (re-check if results "
        f"are not yet visible due to eventual consistency) to confirm ALL related commands are in a terminal state "
        f"(Success/Failed/TimedOut/Cancelled) AND /db p95 latency + 2 ALB/ASG targets are healthy across 2 AZs before "
        f"manually deleting {_lock_param_name(asg_name)} (keep lock if uncertain; wait >=30s after deleting)"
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


def _require_ssm_online(ssm_client: Any, instance_id: str) -> None:
    info_list = ssm_client.describe_instance_information(
        Filters=[{"Key": "InstanceIds", "Values": [instance_id]}]
    ).get("InstanceInformationList", [])
    if not info_list or info_list[0].get("PingStatus") != "Online":
        raise RuntimeError(f"Target {instance_id} is not Online in SSM")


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


def run_scenario_05(
    event: dict[str, Any] | None,
    *,
    sts_client: Any,
    asg_client: Any,
    ec2_client: Any,
    ssm_client: Any,
    elbv2_client: Any,
    region: str = DEFAULT_REGION,
    expected_account_id: str | None = None,
    project: str | None = None,
    owner: str | None = None,
) -> dict[str, Any]:
    payload = event or {}
    run_id = str(payload.get("run_id") or f"sc05-{uuid.uuid4().hex[:8]}")
    action = str(payload.get("action", "inject")).lower()
    dry_run = _parse_dry_run(payload)

    pinned_project = project or os.environ.get("PROJECT") or DEFAULT_PROJECT
    pinned_owner = owner or os.environ.get("OWNER") or DEFAULT_OWNER
    pinned_account = expected_account_id if expected_account_id is not None else os.environ.get("EXPECTED_ACCOUNT_ID", "")
    env_asg = os.environ.get("ASG_NAME", "")
    payload_asg = str(payload.get("asg_name") or "")
    if env_asg and payload_asg and payload_asg != env_asg:
        raise ValueError(f"ASG guardrail failed: payload asg_name '{payload_asg}' does not match pinned '{env_asg}'")
    asg_name = env_asg or payload_asg

    if "control_file" in payload and payload["control_file"] != CONTROL_FILE_PATH:
        raise ValueError(f"Only {CONTROL_FILE_PATH} is permitted")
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
        "scenario": SCENARIO_NAME,
        "action": action,
        "dry_run": dry_run,
        "account_id": account_id,
        "region": region,
        "asg_name": asg_name,
        "control_file": CONTROL_FILE_PATH,
    }

    if action == "rollback":
        target_id = str(payload.get("target_instance_id") or "")
        inject_run_id = str(payload.get("inject_run_id") or "")
        inject_command_id = str(payload.get("inject_command_id") or "")
        if not target_id or target_id not in asg_ids:
            raise ValueError(f"target_instance_id must be a member of {asg_name}")
        if not inject_run_id:
            raise ValueError("inject_run_id is required for rollback to match the active chaos lock")
        if not inject_command_id:
            raise ValueError("inject_command_id is required for rollback to verify inject command delivery")

        lock_meta = _read_verified_lock(ssm_client, asg_name)
        if lock_meta["scenario"] != SCENARIO_NAME:
            raise RuntimeError(
                f"Safety stop: active chaos lock belongs to scenario '{lock_meta['scenario']}', not '{SCENARIO_NAME}'"
            )
        if lock_meta["run_id"] != inject_run_id:
            raise RuntimeError(
                f"Safety stop: inject_run_id '{inject_run_id}' does not match active lock run_id '{lock_meta['run_id']}'"
            )
        if target_id not in lock_meta["target_ids"]:
            raise RuntimeError(
                f"Safety stop: target_instance_id '{target_id}' is not in active lock target_ids {lock_meta['target_ids']}"
            )

        _verify_ec2_tags(ec2_client, target_id, pinned_project, pinned_owner)
        _require_ssm_online(ssm_client, target_id)
        inject_cmd_status = _require_inject_command_terminal(ssm_client, inject_command_id, target_id)

        commands = [
            "set -e",
            f"rm -f -- {CONTROL_FILE_PATH}",
            f"test ! -e {CONTROL_FILE_PATH}",
        ]
        command_id = None
        if not dry_run:
            resp = ssm_client.send_command(
                InstanceIds=[target_id],
                DocumentName="AWS-RunShellScript",
                Comment=f"Chaos {run_id} rollback (for {inject_run_id}): remove {CONTROL_FILE_PATH}",
                Parameters={"commands": commands},
            )
            command_id = resp["Command"]["CommandId"]
        audit_ids = sorted({target_id, *lock_meta["target_ids"]})
        return {
            **base_result,
            "target_instance_id": target_id,
            "inject_run_id": inject_run_id,
            "inject_command_id": inject_command_id,
            "inject_command_status": inject_cmd_status,
            "ssm_command_id": command_id,
            "commands": commands,
            "status": "dry_run" if dry_run else "sent",
            "lock_cleanup_hint": _lock_cleanup_guidance(asg_name, audit_ids),
        }

    if action != "inject":
        raise ValueError(f"Unsupported action: {action}")

    sleep_seconds = _parse_sleep_seconds(payload)
    ttl_seconds = _parse_ttl_seconds(payload)

    non_in_service = [i["InstanceId"] for i in asg_instances if i.get("LifecycleState") != "InService"]
    if non_in_service:
        raise RuntimeError(
            f"Safety stop: all ASG instances must be InService before inject; found non-InService: {non_in_service}"
        )

    healthy = [i for i in asg_instances if i.get("HealthStatus") == "Healthy"]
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
    _verify_ec2_tags(ec2_client, target_id, pinned_project, pinned_owner)
    _require_ssm_online(ssm_client, target_id)
    _require_alb_surviving_target(elbv2_client, list(group.get("TargetGroupARNs") or []), {target_id})

    now = _utc_now()
    expires_dt = now + timedelta(seconds=ttl_seconds)
    expires_at = int(expires_dt.timestamp())
    control_json = json.dumps({"sleep_seconds": sleep_seconds, "expires_at": expires_at})
    commands = [
        "set -e",
        f"test -d {CONTROL_FILE_DIR}",
        f"control=$(mktemp {CONTROL_FILE_DIR}/.slow-db.XXXXXX)",
        "trap 'rm -f -- \"$control\"' EXIT",
        f"printf '%s\\n' '{control_json}' > \"$control\"",
        f"chown {CONTROL_FILE_OWNER} \"$control\"",
        f"chmod {CONTROL_FILE_MODE} \"$control\"",
        f"mv -f -- \"$control\" {CONTROL_FILE_PATH}",
        "trap - EXIT",
        f"cat -- {CONTROL_FILE_PATH}",
    ]

    command_id = None
    if not dry_run:
        _acquire_asg_lock(
            ssm_client,
            asg_name,
            run_id,
            SCENARIO_NAME,
            [target_id],
            ttl_s=max(LOCK_TTL_SECONDS, ttl_seconds + 60),
        )
        try:
            resp = ssm_client.send_command(
                InstanceIds=[target_id],
                DocumentName="AWS-RunShellScript",
                Comment=f"Chaos {run_id} inject: slow-db sleep={sleep_seconds}s ttl={ttl_seconds}s",
                Parameters={"commands": commands},
            )
            command_id = resp["Command"]["CommandId"]
        except Exception as exc:
            raise RuntimeError(
                f"SSM SendCommand error ({exc}); lock {_lock_param_name(asg_name)} intentionally kept. "
                f"{_lock_cleanup_guidance(asg_name, [target_id])}"
            ) from exc

    return {
        **base_result,
        "target_instance_id": target_id,
        "target_az": chosen["AvailabilityZone"],
        "sleep_seconds": sleep_seconds,
        "ttl_seconds": ttl_seconds,
        "expires_at": expires_at,
        "expires_utc": _iso_utc(expires_dt),
        "ssm_command_id": command_id,
        "commands": commands,
        "status": "dry_run" if dry_run else "sent",
        "rollback_payload": {
            "asg_name": asg_name,
            "action": "rollback",
            "target_instance_id": target_id,
            "inject_run_id": run_id,
            "inject_command_id": command_id,
            "dry_run": False,
        },
        "lock_cleanup_hint": _lock_cleanup_guidance(asg_name, [target_id]),
    }


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    import boto3

    region = os.environ.get("AWS_REGION", DEFAULT_REGION)
    return run_scenario_05(
        event,
        sts_client=boto3.client("sts", region_name=region),
        asg_client=boto3.client("autoscaling", region_name=region),
        ec2_client=boto3.client("ec2", region_name=region),
        ssm_client=boto3.client("ssm", region_name=region),
        elbv2_client=boto3.client("elbv2", region_name=region),
        region=region,
    )
