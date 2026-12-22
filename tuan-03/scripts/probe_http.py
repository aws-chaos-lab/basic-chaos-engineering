#!/usr/bin/env python3
"""Fixed-rate HTTP probe for /health and /db with CSV logging and recovery stats.

Standard library only (Python 3.10+). Designed for Week 3 Chaos Engineering:
- Probes /health and /db concurrently every --interval seconds (default 1.0s).
- Logs every request to CSV (flushed per row) with UTC timestamp, HTTP status,
  latency (ms), X-App-Instance, X-Request-Id, and error/timeout info.
- Computes 2xx success rate (including timeouts), p95 latency, instance split,
  and recovery time (first request of 10 consecutive 2xx after fault trigger).
"""

from __future__ import annotations

import argparse
import csv
import math
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CSV_FIELDS = [
    "timestamp_utc",
    "elapsed_s",
    "endpoint",
    "http_status",
    "ok",
    "latency_ms",
    "app_instance",
    "request_id",
    "error",
]
RECOVERY_STREAK = 10


def _iso_utc(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc)
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse_iso_utc(value: str) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def probe_once(base_url: str, endpoint: str, timeout_s: float, elapsed_s: float) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}{endpoint}"
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "basic-chaos-probe/1.0"})
    started_wall = time.time()
    started_mono = time.perf_counter()

    http_status = 0
    ok = False
    app_instance = ""
    request_id = ""
    error = ""

    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            http_status = int(resp.status)
            resp.read()
            app_instance = resp.headers.get("X-App-Instance", "")
            request_id = resp.headers.get("X-Request-Id", "")
            ok = 200 <= http_status < 300
    except urllib.error.HTTPError as exc:
        http_status = int(exc.code)
        app_instance = exc.headers.get("X-App-Instance", "") if exc.headers else ""
        request_id = exc.headers.get("X-Request-Id", "") if exc.headers else ""
        error = f"HTTPError:{exc.code}"
    except TimeoutError:
        error = "TimeoutError"
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        error = "TimeoutError" if isinstance(reason, TimeoutError) else f"URLError:{type(reason).__name__}"
    except Exception as exc:  # pragma: no cover - defensive boundary for network I/O
        error = f"{type(exc).__name__}:{exc}"

    latency_ms = round((time.perf_counter() - started_mono) * 1000.0, 2)
    return {
        "timestamp_utc": _iso_utc(started_wall),
        "elapsed_s": round(elapsed_s, 3),
        "endpoint": endpoint,
        "http_status": http_status,
        "ok": int(ok),
        "latency_ms": latency_ms,
        "app_instance": app_instance,
        "request_id": request_id,
        "error": error,
    }


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, math.ceil((pct / 100.0) * len(ordered)) - 1)
    return ordered[min(idx, len(ordered) - 1)]


def compute_recovery_seconds(
    rows: list[dict[str, Any]],
    fault_start_utc: str | None = None,
    streak: int = RECOVERY_STREAK,
) -> float | None:
    """Seconds from fault trigger to the first request of `streak` consecutive 2xx."""
    if not rows:
        return None

    parsed = [(_parse_iso_utc(str(r["timestamp_utc"])), int(r["ok"]) == 1) for r in rows]
    parsed.sort(key=lambda item: item[0])

    if fault_start_utc:
        trigger_ts = _parse_iso_utc(fault_start_utc)
        after = [(ts, ok) for ts, ok in parsed if ts >= trigger_ts]
        first_fail_idx = next((i for i, (_, ok) in enumerate(after) if not ok), None)
        if first_fail_idx is None:
            return 0.0
        search_window = after[first_fail_idx:]
    else:
        first_fail_idx = next((i for i, (_, ok) in enumerate(parsed) if not ok), None)
        if first_fail_idx is None:
            return 0.0
        trigger_ts = parsed[first_fail_idx][0]
        search_window = parsed[first_fail_idx:]

    run_start_ts: float | None = None
    run_len = 0
    for ts, ok in search_window:
        if ok:
            if run_len == 0:
                run_start_ts = ts
            run_len += 1
            if run_len >= streak and run_start_ts is not None:
                return round(max(0.0, run_start_ts - trigger_ts), 3)
        else:
            run_start_ts = None
            run_len = 0
    return None


def summarize_rows(
    rows: list[dict[str, Any]], fault_start_utc: str | None = None
) -> dict[str, dict[str, Any]]:
    by_endpoint: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_endpoint.setdefault(str(row["endpoint"]), []).append(row)

    summary: dict[str, dict[str, Any]] = {}
    for endpoint, ep_rows in sorted(by_endpoint.items()):
        total = len(ep_rows)
        ok_count = sum(1 for r in ep_rows if int(r["ok"]) == 1)
        s5xx = sum(1 for r in ep_rows if 500 <= int(r["http_status"]) < 600)
        timeouts = sum(1 for r in ep_rows if int(r["http_status"]) == 0)
        latencies = [float(r["latency_ms"]) for r in ep_rows]
        instances = Counter(str(r["app_instance"]) for r in ep_rows if r.get("app_instance"))
        summary[endpoint] = {
            "total": total,
            "ok_2xx": ok_count,
            "http_5xx": s5xx,
            "timeouts_or_net_err": timeouts,
            "success_rate_pct": round((ok_count / total) * 100.0, 2) if total else 0.0,
            "p50_ms": percentile(latencies, 50),
            "p95_ms": percentile(latencies, 95),
            "max_ms": max(latencies) if latencies else None,
            "recovery_s": compute_recovery_seconds(ep_rows, fault_start_utc=fault_start_utc),
            "instances": dict(instances),
        }
    return summary


def print_summary(summary: dict[str, dict[str, Any]]) -> None:
    print("\n=== HTTP Probe Summary ===")
    for endpoint, stats in summary.items():
        print(
            f"{endpoint:8s} | total={stats['total']} 2xx={stats['ok_2xx']} "
            f"5xx={stats['http_5xx']} net_err={stats['timeouts_or_net_err']} "
            f"rate={stats['success_rate_pct']:.2f}% | "
            f"p50={stats['p50_ms']}ms p95={stats['p95_ms']}ms max={stats['max_ms']}ms | "
            f"recovery={stats['recovery_s']}s | instances={stats['instances']}"
        )


def run_probe(
    base_url: str,
    output_csv: Path,
    *,
    endpoints: list[str],
    interval_s: float,
    duration_s: float,
    timeout_s: float,
    fault_start_utc: str | None = None,
) -> dict[str, dict[str, Any]]:
    if not math.isfinite(interval_s) or interval_s <= 0:
        raise ValueError(f"interval_s must be finite and > 0, got {interval_s}")
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError(f"timeout_s must be finite and > 0, got {timeout_s}")
    if not math.isfinite(duration_s) or duration_s < 0:
        raise ValueError(f"duration_s must be finite and >= 0, got {duration_s}")
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    start_mono = time.perf_counter()
    next_tick = start_mono
    missed_ticks = 0

    with output_csv.open("w", newline="", encoding="utf-8") as fh, ThreadPoolExecutor(
        max_workers=max(1, len(endpoints))
    ) as pool:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        writer.writeheader()
        try:
            while True:
                now = time.perf_counter()
                elapsed = now - start_mono
                if duration_s > 0 and elapsed >= duration_s:
                    break

                futures = [
                    pool.submit(probe_once, base_url, ep, timeout_s, elapsed) for ep in endpoints
                ]
                for fut in futures:
                    row = fut.result()
                    rows.append(row)
                    writer.writerow(row)
                fh.flush()

                now_after = time.perf_counter()
                next_tick += interval_s
                if next_tick <= now_after:
                    skipped = int((now_after - next_tick) // interval_s) + 1
                    missed_ticks += skipped
                    next_tick += skipped * interval_s

                sleep_s = next_tick - now_after
                if sleep_s > 0:
                    if duration_s > 0:
                        remaining = (start_mono + duration_s) - now_after
                        if remaining <= 0:
                            break
                        sleep_s = min(sleep_s, remaining)
                    time.sleep(sleep_s)
        except KeyboardInterrupt:
            print("\nStopped by user (Ctrl+C).")

    summary = summarize_rows(rows, fault_start_utc=fault_start_utc)
    if missed_ticks:
        print(f"Note: skipped {missed_ticks} overdue tick(s) to prevent burst catch-up.")
    return summary


def analyze_csv(csv_path: Path, fault_start_utc: str | None = None) -> dict[str, dict[str, Any]]:
    with csv_path.open("r", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    return summarize_rows(rows, fault_start_utc=fault_start_utc)


def main() -> None:
    parser = argparse.ArgumentParser(description="HTTP probe & analyzer for /health and /db.")
    parser.add_argument("--base-url", help="ALB base URL, e.g. http://basic-chaos-alb-xxx.us-east-1.elb.amazonaws.com")
    parser.add_argument("--output", help="Output CSV path (default: tuan-03/ket-qua/probe-<utc>.csv)")
    parser.add_argument("--endpoints", nargs="+", default=["/health", "/db"])
    parser.add_argument("--interval", type=float, default=1.0, help="Seconds between ticks (default: 1.0)")
    parser.add_argument("--duration", type=float, default=300.0, help="Total seconds; 0 = until Ctrl+C (default: 300)")
    parser.add_argument("--timeout", type=float, default=3.0, help="Per-request timeout in seconds (default: 3.0)")
    parser.add_argument("--analyze", help="Analyze an existing CSV instead of probing")
    parser.add_argument("--fault-start-utc", help="ISO-8601 UTC timestamp of fault trigger for recovery calculation")
    args = parser.parse_args()

    if args.analyze:
        summary = analyze_csv(Path(args.analyze), fault_start_utc=args.fault_start_utc)
        print_summary(summary)
        return

    if not args.base_url:
        parser.error("--base-url is required unless --analyze is set.")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = Path(args.output) if args.output else Path("tuan-03/ket-qua") / f"probe-{stamp}.csv"
    print(f"Probing {args.base_url} {args.endpoints} every {args.interval}s -> {out_path}")
    summary = run_probe(
        args.base_url,
        out_path,
        endpoints=args.endpoints,
        interval_s=args.interval,
        duration_s=args.duration,
        timeout_s=args.timeout,
        fault_start_utc=args.fault_start_utc,
    )
    print_summary(summary)


if __name__ == "__main__":
    main()
