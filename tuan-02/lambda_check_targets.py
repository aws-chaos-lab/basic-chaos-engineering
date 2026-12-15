"""Read-only AWS Lambda function to verify Week 2 chaos targets using LabRole.

Paste directly into the AWS Lambda Console (Python 3.12 runtime) with LabRole.
Performs read-only checks only: Account ID, Region, running EC2s (and ASG/SSM
status), and RDS Multi-AZ status matching Project/Owner tags.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

try:
    from botocore.exceptions import ClientError
except ImportError:  # Local self-test without botocore installed.
    class ClientError(Exception):
        response: dict[str, Any] = {"Error": {"Code": "Unknown", "Message": ""}}

DEFAULT_PROJECT = "basic-chaos-engineering"
DEFAULT_OWNER = "24110226-24110195"


def _tags_to_dict(tag_list: list[dict[str, str]] | None) -> dict[str, str]:
    return {item["Key"]: item["Value"] for item in (tag_list or []) if "Key" in item}


def _check_asg(asg_client: Any, asg_name: str) -> dict[str, Any]:
    if not asg_name:
        return {"skipped": "No asg_name provided"}
    try:
        resp = asg_client.describe_auto_scaling_groups(AutoScalingGroupNames=[asg_name])
    except ClientError as exc:
        return {"error": exc.response["Error"]["Code"], "message": exc.response["Error"]["Message"]}

    groups = resp.get("AutoScalingGroups", [])
    if not groups:
        return {"error": "NotFound", "asg_name": asg_name}

    group = groups[0]
    return {
        "name": group["AutoScalingGroupName"],
        "min": group["MinSize"],
        "desired": group["DesiredCapacity"],
        "max": group["MaxSize"],
        "health_check_type": group["HealthCheckType"],
        "instances": [
            {
                "id": inst["InstanceId"],
                "az": inst["AvailabilityZone"],
                "lifecycle": inst["LifecycleState"],
                "health": inst["HealthStatus"],
            }
            for inst in group.get("Instances", [])
        ],
    }


def _check_ec2_and_ssm(
    ec2_client: Any, ssm_client: Any, project: str, owner: str
) -> dict[str, Any]:
    try:
        resp = ec2_client.describe_instances(
            Filters=[
                {"Name": "tag:Project", "Values": [project]},
                {"Name": "tag:Owner", "Values": [owner]},
                {"Name": "instance-state-name", "Values": ["running"]},
            ]
        )
    except ClientError as exc:
        return {"error": exc.response["Error"]["Code"], "message": exc.response["Error"]["Message"]}

    instances: list[dict[str, Any]] = []
    for reservation in resp.get("Reservations", []):
        for inst in reservation.get("Instances", []):
            instances.append(
                {
                    "id": inst["InstanceId"],
                    "az": inst["Placement"]["AvailabilityZone"],
                    "state": inst["State"]["Name"],
                    "ssm_status": "Unknown",
                }
            )

    if instances:
        try:
            ssm_resp = ssm_client.describe_instance_information(
                Filters=[{"Key": "InstanceIds", "Values": [i["id"] for i in instances]}]
            )
            ping_by_id = {
                info["InstanceId"]: info.get("PingStatus", "Unknown")
                for info in ssm_resp.get("InstanceInformationList", [])
            }
            for inst in instances:
                inst["ssm_status"] = ping_by_id.get(inst["id"], "NotRegistered")
        except ClientError as exc:
            return {
                "instances": instances,
                "ssm_error": exc.response["Error"]["Code"],
                "ssm_message": exc.response["Error"]["Message"],
            }

    return {"count": len(instances), "instances": instances}


def _check_rds(
    rds_client: Any, db_identifier: str, project: str, owner: str
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"DBInstanceIdentifier": db_identifier} if db_identifier else {}
    try:
        resp = rds_client.describe_db_instances(**kwargs)
    except ClientError as exc:
        return {"error": exc.response["Error"]["Code"], "message": exc.response["Error"]["Message"]}

    matched: list[dict[str, Any]] = []
    for db in resp.get("DBInstances", []):
        tags = _tags_to_dict(db.get("TagList"))
        if not db_identifier and (tags.get("Project") != project or tags.get("Owner") != owner):
            continue
        matched.append(
            {
                "id": db["DBInstanceIdentifier"],
                "engine": db["Engine"],
                "status": db["DBInstanceStatus"],
                "multi_az": db["MultiAZ"],
                "primary_az": db.get("AvailabilityZone"),
                "secondary_az": db.get("SecondaryAvailabilityZone"),
                "publicly_accessible": db["PubliclyAccessible"],
            }
        )
    return {"count": len(matched), "instances": matched}


def inspect_targets(
    event: dict[str, Any] | None,
    *,
    sts_client: Any,
    ec2_client: Any,
    ssm_client: Any,
    asg_client: Any,
    rds_client: Any,
    region: str,
) -> dict[str, Any]:
    payload = event or {}
    project = str(payload.get("project") or os.environ.get("PROJECT", DEFAULT_PROJECT))
    owner = str(payload.get("owner") or os.environ.get("OWNER", DEFAULT_OWNER))
    asg_name = str(payload.get("asg_name") or os.environ.get("ASG_NAME", ""))
    db_identifier = str(payload.get("db_identifier") or os.environ.get("DB_IDENTIFIER", ""))

    account_id = sts_client.get_caller_identity()["Account"]
    ec2_result = _check_ec2_and_ssm(ec2_client, ssm_client, project, owner)
    asg_result = _check_asg(asg_client, asg_name)
    rds_result = _check_rds(rds_client, db_identifier, project, owner)

    ec2_list = ec2_result.get("instances", [])
    ec2_azs = {i["az"] for i in ec2_list}
    all_ssm_online = len(ec2_list) >= 2 and all(i["ssm_status"] == "Online" for i in ec2_list)

    rds_list = rds_result.get("instances", [])
    rds_ready = any(
        db["status"] == "available" and db["multi_az"] and not db["publicly_accessible"]
        for db in rds_list
    )

    return {
        "mode": "read-only-check",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "account_id": account_id,
        "region": region,
        "project": project,
        "owner": owner,
        "ready": len(ec2_azs) >= 2 and all_ssm_online and rds_ready,
        "ec2": ec2_result,
        "asg": asg_result,
        "rds": rds_result,
    }


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    import boto3

    region = os.environ.get("AWS_REGION", "us-east-1")
    return inspect_targets(
        event,
        sts_client=boto3.client("sts", region_name=region),
        ec2_client=boto3.client("ec2", region_name=region),
        ssm_client=boto3.client("ssm", region_name=region),
        asg_client=boto3.client("autoscaling", region_name=region),
        rds_client=boto3.client("rds", region_name=region),
        region=region,
    )


def _self_test() -> None:
    class _FakeSts:
        def get_caller_identity(self) -> dict[str, str]:
            return {"Account": "790881789221"}

    class _FakeEc2:
        def describe_instances(self, **_kwargs: Any) -> dict[str, Any]:
            return {
                "Reservations": [
                    {
                        "Instances": [
                            {
                                "InstanceId": "i-001",
                                "Placement": {"AvailabilityZone": "us-east-1a"},
                                "State": {"Name": "running"},
                            },
                            {
                                "InstanceId": "i-002",
                                "Placement": {"AvailabilityZone": "us-east-1b"},
                                "State": {"Name": "running"},
                            },
                        ]
                    }
                ]
            }

    class _FakeSsm:
        def describe_instance_information(self, **_kwargs: Any) -> dict[str, Any]:
            return {
                "InstanceInformationList": [
                    {"InstanceId": "i-001", "PingStatus": "Online"},
                    {"InstanceId": "i-002", "PingStatus": "Online"},
                ]
            }

    class _FakeAsg:
        def describe_auto_scaling_groups(self, **_kwargs: Any) -> dict[str, Any]:
            return {
                "AutoScalingGroups": [
                    {
                        "AutoScalingGroupName": "chaos-asg",
                        "MinSize": 2,
                        "DesiredCapacity": 2,
                        "MaxSize": 3,
                        "HealthCheckType": "ELB",
                        "Instances": [
                            {
                                "InstanceId": "i-001",
                                "AvailabilityZone": "us-east-1a",
                                "LifecycleState": "InService",
                                "HealthStatus": "Healthy",
                            },
                            {
                                "InstanceId": "i-002",
                                "AvailabilityZone": "us-east-1b",
                                "LifecycleState": "InService",
                                "HealthStatus": "Healthy",
                            },
                        ],
                    }
                ]
            }

    class _FakeRds:
        def describe_db_instances(self, **_kwargs: Any) -> dict[str, Any]:
            return {
                "DBInstances": [
                    {
                        "DBInstanceIdentifier": "chaos-pg",
                        "Engine": "postgres",
                        "DBInstanceStatus": "available",
                        "MultiAZ": True,
                        "AvailabilityZone": "us-east-1a",
                        "SecondaryAvailabilityZone": "us-east-1b",
                        "PubliclyAccessible": False,
                        "TagList": [
                            {"Key": "Project", "Value": DEFAULT_PROJECT},
                            {"Key": "Owner", "Value": DEFAULT_OWNER},
                        ],
                    }
                ]
            }

    result = inspect_targets(
        {"asg_name": "chaos-asg", "db_identifier": "chaos-pg"},
        sts_client=_FakeSts(),
        ec2_client=_FakeEc2(),
        ssm_client=_FakeSsm(),
        asg_client=_FakeAsg(),
        rds_client=_FakeRds(),
        region="us-east-1",
    )
    assert result["ready"] is True, result
    assert result["account_id"] == "790881789221"
    assert result["ec2"]["count"] == 2
    assert result["rds"]["count"] == 1
    assert result["asg"]["health_check_type"] == "ELB"
    print("self-test passed:", result["ready"])


if __name__ == "__main__":
    _self_test()
