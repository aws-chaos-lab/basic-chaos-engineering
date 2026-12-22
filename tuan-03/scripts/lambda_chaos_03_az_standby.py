"""Chaos Scenario 03: Simulate single-AZ app outage via ASG EnterStandby / ExitStandby.

Paste directly into AWS Lambda Console (Python 3.12, LabRole, timeout >= 15s).
Set Lambda env var EXPECTED_ACCOUNT_ID=<your-aws-account-id> (e.g. 790881789221).
Defaults to dry_run=True; set JSON boolean "dry_run": false to execute.

Example inject event (hold for 2 minutes, then run rollback):
  {"asg_name": "basic-chaos-asg", "target_az": "us-east-1b", "dry_run": false}
Example rollback event:
  {"asg_name": "basic-chaos-asg", "action": "rollback", "target_az": "us-east-1b",
   "restore_min": 2, "restore_desired": 2, "dry_run": false}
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


def _read_lock_meta(ssm_client: Any, asg_name: str) -> dict[str, Any]:
    name = _lock_param_name(asg_name)
    try:
        raw = ssm_client.get_parameter(Name=name).get("Parameter", {}).get("Value", "")
    except Exception as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
        if code == "ParameterNotFound" or "ParameterNotFound" in type(exc).__name__:
            return {}
        raise RuntimeError(f"Failed to read chaos lock {name}: {exc}") from exc
    try:
        meta = json.loads(raw)
    except Exception as exc:
        raise RuntimeError(f"Malformed chaos lock metadata in {name}: {exc}") from exc
    if not isinstance(meta, dict):
        raise RuntimeError(f"Malformed chaos lock metadata in {name}: expected JSON object")
    for req_key in ("lock_token", "run_id", "scenario"):
        if not isinstance(meta.get(req_key), str) or not meta[req_key]:
            raise RuntimeError(f"Malformed chaos lock metadata in {name}: missing/invalid '{req_key}'")
    target_ids = meta.get("target_ids")
    if not isinstance(target_ids, list) or not target_ids or not all(isinstance(x, str) and x for x in target_ids):
        raise RuntimeError(f"Malformed chaos lock metadata in {name}: 'target_ids' must be a non-empty list of strings")
    return meta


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


def run_scenario_03(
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
    run_id = str(payload.get("run_id") or f"sc03-{uuid.uuid4().hex[:8]}")
    action = str(payload.get("action", "inject")).lower()
    dry_run = _parse_dry_run(payload)

    pinned_project = project or os.environ.get("PROJECT") or DEFAULT_PROJECT
    pinned_owner = owner or os.environ.get("OWNER") or DEFAULT_OWNER
    pinned_account = expected_account_id if expected_account_id is not None else os.environ.get("EXPECTED_ACCOUNT_ID", "")
    asg_name = str(os.environ.get("ASG_NAME") or payload.get("asg_name") or "")
    target_az = str(payload.get("target_az") or "")

    if region != DEFAULT_REGION:
        raise ValueError(f"Region guardrail failed: expected {DEFAULT_REGION}, got {region}")
    if not pinned_account:
        raise ValueError("Account guardrail failed: EXPECTED_ACCOUNT_ID must be configured")
    if not asg_name:
        raise ValueError("asg_name is required")
    if not target_az:
        raise ValueError("target_az is required (e.g. 'us-east-1b')")

    account_id = sts_client.get_caller_identity()["Account"]
    if account_id != pinned_account:
        raise ValueError(f"Account guardrail failed: expected {pinned_account}, got {account_id}")

    group = _describe_verified_asg(asg_client, asg_name, pinned_project, pinned_owner)
    instances = group.get("Instances", [])
    orig_min = int(group["MinSize"])
    orig_desired = int(group["DesiredCapacity"])
    max_size = int(group["MaxSize"])

    base_result: dict[str, Any] = {
        "run_id": run_id,
        "timestamp_utc": _iso_utc(),
        "scenario": "03-az-standby",
        "action": action,
        "dry_run": dry_run,
        "account_id": account_id,
        "region": region,
        "asg_name": asg_name,
        "target_az": target_az,
    }

    if action == "rollback":
        restore_min = int(payload.get("restore_min", 2))
        restore_desired = int(payload.get("restore_desired", 2))
        if restore_min < 1 or restore_desired < restore_min or restore_desired > max_size:
            raise ValueError(
                f"Invalid restore capacity: min={restore_min}, desired={restore_desired}, max={max_size}"
            )

        by_id_in_az = {
            i["InstanceId"]: i
            for i in instances
            if i.get("AvailabilityZone") == target_az
        }
        lock_meta = _read_lock_meta(ssm_client, asg_name)
        locked_targets = (
            list(lock_meta.get("target_ids") or [])
            if lock_meta.get("scenario") == "03-az-standby"
            else []
        )
        explicit_ids = payload.get("instance_ids")
        if explicit_ids is not None:
            if not isinstance(explicit_ids, list) or not explicit_ids:
                raise ValueError("instance_ids must be a non-empty list when provided")
            out_of_scope = [iid for iid in explicit_ids if iid not in by_id_in_az]
            if out_of_scope:
                raise ValueError(f"instance_ids outside {asg_name}/{target_az}: {out_of_scope}")
            expected_ids = sorted(set(explicit_ids) | set(locked_targets))
        else:
            expected_ids = sorted(set(by_id_in_az.keys()) | set(locked_targets))

        if not expected_ids:
            raise RuntimeError(f"No instances found in {asg_name}/{target_az} to verify rollback")

        scoped_instances = [by_id_in_az[iid] for iid in expected_ids if iid in by_id_in_az]
        entering = [
            i["InstanceId"] for i in scoped_instances if i.get("LifecycleState") == "EnteringStandby"
        ]
        if entering:
            raise RuntimeError(
                f"Rollback retryable: target(s) still EnteringStandby ({entering}); retry once in Standby"
            )

        standby_ids = sorted(
            i["InstanceId"] for i in scoped_instances if i.get("LifecycleState") == "Standby"
        )
        if standby_ids:
            if orig_desired + len(standby_ids) > max_size:
                raise RuntimeError(
                    f"Cannot exit standby for {len(standby_ids)} instance(s): desired({orig_desired}) + standby > MaxSize({max_size})"
                )
            _verify_all_tags(ec2_client, standby_ids, pinned_project, pinned_owner)
            if not dry_run:
                asg_client.exit_standby(InstanceIds=standby_ids, AutoScalingGroupName=asg_name)

        if dry_run:
            return {
                **base_result,
                "exited_standby_ids": standby_ids,
                "restored_min": max(orig_min, restore_min),
                "restored_desired": max(orig_desired + len(standby_ids), restore_desired),
                "status": "dry_run",
            }

        # Re-read live ASG after ExitStandby; ONLY raise MinSize floor (AWS automatically raises DesiredCapacity
        # to at least MinSize without ever lowering a concurrent scale-out DesiredCapacity).
        post_group = _describe_verified_asg(asg_client, asg_name, pinned_project, pinned_owner)
        post_min = int(post_group["MinSize"])
        post_desired = int(post_group["DesiredCapacity"])
        if post_min < restore_min:
            asg_client.update_auto_scaling_group(AutoScalingGroupName=asg_name, MinSize=restore_min)
            post_min = restore_min
            post_desired = max(post_desired, restore_min)

        post_by_id = {i["InstanceId"]: i for i in post_group.get("Instances", [])}
        still_not_in_service = [
            iid for iid in expected_ids if post_by_id.get(iid, {}).get("LifecycleState") != "InService"
        ]

        return {
            **base_result,
            "exited_standby_ids": standby_ids,
            "restored_min": post_min,
            "restored_desired": post_desired,
            "pending_in_service_ids": still_not_in_service,
            "status": "exiting_standby_pending" if still_not_in_service else "rolled_back",
            "lock_cleanup_hint": f"After confirming 2 healthy targets on ALB/ASG, delete {_lock_param_name(asg_name)}",
        }

    if action != "inject":
        raise ValueError(f"Unsupported action: {action}")

    non_in_service = [i["InstanceId"] for i in instances if i.get("LifecycleState") != "InService"]
    if non_in_service:
        raise RuntimeError(f"Safety stop: all ASG instances must be InService before inject; found non-InService: {non_in_service}")

    in_target_az = [i for i in instances if i.get("AvailabilityZone") == target_az]
    surviving = [
        i
        for i in instances
        if i.get("AvailabilityZone") != target_az and i.get("HealthStatus") == "Healthy"
    ]
    if not in_target_az:
        raise ValueError(f"No InService instances found in target_az={target_az}")
    if len(surviving) < 1:
        raise RuntimeError(
            f"Safety stop: must keep >=1 healthy InService instance outside {target_az}, found 0"
        )

    target_ids = [i["InstanceId"] for i in in_target_az]
    _verify_all_tags(ec2_client, target_ids, pinned_project, pinned_owner)
    _require_alb_surviving_target(elbv2_client, list(group.get("TargetGroupARNs") or []), set(target_ids))

    new_desired = max(1, orig_desired - len(target_ids))
    lowered_min = orig_min > new_desired
    if not dry_run:
        _acquire_asg_lock(ssm_client, asg_name, run_id, "03-az-standby", target_ids)
        try:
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
        except Exception as exc:
            restore_err: Exception | None = None
            if lowered_min:
                try:
                    asg_client.update_auto_scaling_group(
                        AutoScalingGroupName=asg_name,
                        MinSize=orig_min,
                    )
                except Exception as r_exc:
                    restore_err = r_exc
            if restore_err is None:
                raise RuntimeError(
                    f"EnterStandby failed (MinSize restored to {orig_min}; lock {_lock_param_name(asg_name)} "
                    f"intentionally kept until AWS state is verified): {exc}"
                ) from exc
            raise RuntimeError(
                f"EnterStandby failed ({exc}) AND restoring MinSize={orig_min} also failed ({restore_err}); "
                f"manually restore MinSize={orig_min} on {asg_name} and keep lock {_lock_param_name(asg_name)} until stable"
            ) from exc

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
        elbv2_client=boto3.client("elbv2", region_name=region),
        ssm_client=boto3.client("ssm", region_name=region),
        region=region,
    )
