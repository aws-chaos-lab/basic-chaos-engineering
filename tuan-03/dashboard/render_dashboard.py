#!/usr/bin/env python3
"""Render CloudWatch Dashboard JSON from template with real AWS resource IDs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

TEMPLATE_PATH = Path(__file__).with_name("cloudwatch-dashboard.json")


def _replace_placeholders(node: object, mapping: dict[str, str]) -> object:
    if isinstance(node, str):
        return mapping.get(node, node)
    if isinstance(node, list):
        return [_replace_placeholders(item, mapping) for item in node]
    if isinstance(node, dict):
        return {k: _replace_placeholders(v, mapping) for k, v in node.items()}
    return node


def render_dashboard(
    alb_arn_suffix: str,
    tg_arn_suffix: str,
    asg_name: str,
    rds_id: str,
    *,
    template_path: Path = TEMPLATE_PATH,
) -> dict:
    parsed = json.loads(template_path.read_text(encoding="utf-8"))
    mapping = {
        "REPLACE_ALB_ARN_SUFFIX": alb_arn_suffix.strip(),
        "REPLACE_TG_ARN_SUFFIX": tg_arn_suffix.strip(),
        "REPLACE_ASG_NAME": asg_name.strip(),
        "REPLACE_RDS_ID": rds_id.strip(),
    }
    return _replace_placeholders(parsed, mapping)  # type: ignore[return-value]


def main() -> None:
    parser = argparse.ArgumentParser(description="Fill resource IDs into cloudwatch-dashboard.json.")
    parser.add_argument("--alb", required=True, help="ALB ARN suffix, e.g. app/basic-chaos-alb/1234567890abcdef")
    parser.add_argument("--tg", required=True, help="Target Group ARN suffix, e.g. targetgroup/basic-chaos-tg/1234567890abcdef")
    parser.add_argument("--asg", required=True, help="Auto Scaling Group name, e.g. basic-chaos-asg")
    parser.add_argument("--rds", required=True, help="RDS DBInstanceIdentifier, e.g. basic-chaos-pg")
    parser.add_argument("--output", default="tuan-03/dashboard/cloudwatch-dashboard.rendered.json")
    args = parser.parse_args()

    body = render_dashboard(args.alb, args.tg, args.asg, args.rds)
    out = Path(args.output)
    out.write_text(json.dumps(body, indent=2), encoding="utf-8")
    print(f"Wrote {out}")
    print(
        f'Apply with AWS CLI:\n  aws cloudwatch put-dashboard --region us-east-1 '
        f'--dashboard-name basic-chaos-week3 --dashboard-body file://{out.as_posix()}'
    )


if __name__ == "__main__":
    main()
