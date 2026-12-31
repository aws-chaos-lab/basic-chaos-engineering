#!/usr/bin/env python3
"""Local live web dashboard for probe_http.py CSV output (stdlib only).

Reads a CSV file continuously flushed by tuan-03/scripts/probe_http.py and
renders a real-time browser view on http://127.0.0.1:<port> for demo recording,
including detailed stats (2xx rate, 5xx/timeouts, p50/p95/max, instance split,
and recovery time to 10 consecutive 2xx).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import subprocess
import sys
import time
import webbrowser
from collections import Counter
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

RECOVERY_STREAK = 10
STALE_AFTER_SECONDS = 5.0
SAFE_SCENARIO_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, math.ceil((pct / 100.0) * len(ordered)) - 1)
    return round(ordered[min(idx, len(ordered) - 1)], 1)


def _safe_int(val: Any) -> int | None:
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _safe_float(val: Any) -> float | None:
    try:
        num = float(val)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _parse_iso_utc(value: str) -> float | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def compute_recovery_seconds(rows: list[dict[str, Any]], streak: int = RECOVERY_STREAK) -> float | None:
    """Seconds from first failed request to first request of `streak` consecutive 2xx.

    Returns 0.0 if no failures occurred, None if still recovering (streak not yet reached).
    """
    parsed: list[tuple[float, bool]] = []
    for r in rows:
        ts = _parse_iso_utc(r["timestamp_utc"])
        if ts is not None:
            parsed.append((ts, bool(r["ok"])))
    if not parsed:
        return None
    parsed.sort(key=lambda item: item[0])

    first_fail_idx = next((i for i, (_, ok) in enumerate(parsed) if not ok), None)
    if first_fail_idx is None:
        return 0.0

    trigger_ts = parsed[first_fail_idx][0]
    run_start_ts: float | None = None
    run_len = 0
    for ts, ok in parsed[first_fail_idx:]:
        if ok:
            if run_len == 0:
                run_start_ts = ts
            run_len += 1
            if run_len >= streak and run_start_ts is not None:
                return round(max(0.0, run_start_ts - trigger_ts), 2)
        else:
            run_start_ts = None
            run_len = 0
    return None


def load_probe_snapshot(csv_path: Path, window: int = 120) -> dict[str, Any]:
    """Read current CSV rows and build a JSON-serializable live snapshot."""
    now_wall = time.time()
    now_utc = datetime.fromtimestamp(now_wall, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    if not csv_path.exists():
        return {
            "exists": False,
            "is_live": False,
            "csv_name": csv_path.name,
            "server_utc": now_utc,
            "total_rows": 0,
            "last_timestamp_utc": "",
            "endpoints": {},
            "recent": [],
        }

    if csv_path.is_dir():
        raise IsADirectoryError(f"CSV path is a directory: {csv_path}")

    mtime = csv_path.stat().st_mtime
    is_live = (now_wall - mtime) <= STALE_AFTER_SECONDS

    parsed_rows: list[dict[str, Any]] = []
    raw_text = csv_path.read_text(encoding="utf-8", errors="replace")
    last_nl = raw_text.rfind("\n")
    complete_text = raw_text[: last_nl + 1] if last_nl != -1 else ""
    if complete_text:
        for raw in csv.DictReader(io.StringIO(complete_text, newline=""), strict=True):
            # All 9 columns must be present (error column is "" when empty, None if line truncated)
            if raw.get("error") is None:
                continue
            ep = (raw.get("endpoint") or "").strip()
            status = _safe_int(raw.get("http_status"))
            ok_val = _safe_int(raw.get("ok"))
            lat = _safe_float(raw.get("latency_ms"))
            ts = (raw.get("timestamp_utc") or "").strip()
            if not ep or status is None or ok_val is None or lat is None or not ts:
                continue
            parsed_rows.append(
                {
                    "timestamp_utc": ts,
                    "endpoint": ep,
                    "http_status": status,
                    "ok": ok_val == 1,
                    "latency_ms": round(lat, 1),
                    "app_instance": (raw.get("app_instance") or "").strip(),
                    "error": (raw.get("error") or "").strip(),
                }
            )

    by_ep: dict[str, list[dict[str, Any]]] = {}
    for row in parsed_rows:
        by_ep.setdefault(row["endpoint"], []).append(row)

    endpoints_out: dict[str, Any] = {}
    for ep, rows in sorted(by_ep.items()):
        total = len(rows)
        ok_count = sum(1 for r in rows if r["ok"])
        s5xx = sum(1 for r in rows if 500 <= r["http_status"] < 600)
        timeouts = sum(1 for r in rows if r["http_status"] == 0)
        lats = [r["latency_ms"] for r in rows]
        recent_slice = rows[-15:]
        inst_recent = Counter(r["app_instance"] for r in recent_slice if r["app_instance"])
        inst_all = Counter(r["app_instance"] for r in rows if r["app_instance"])
        tail = rows[-window:] if window > 0 else rows
        endpoints_out[ep] = {
            "total": total,
            "ok_2xx": ok_count,
            "http_5xx": s5xx,
            "timeouts": timeouts,
            "success_rate_pct": round((ok_count / total) * 100.0, 2) if total else 0.0,
            "p50_ms": _percentile(lats, 50),
            "p95_ms": _percentile(lats, 95),
            "max_ms": round(max(lats), 1) if lats else None,
            "recovery_s": compute_recovery_seconds(rows),
            "latest": rows[-1],
            "instances_recent_15": dict(inst_recent),
            "instances_all": dict(inst_all),
            "series": [
                {
                    "t": r["timestamp_utc"][11:19] if len(r["timestamp_utc"]) >= 19 else r["timestamp_utc"],
                    "ok": r["ok"],
                    "status": r["http_status"],
                    "ms": r["latency_ms"],
                    "inst": r["app_instance"],
                }
                for r in tail
            ],
        }

    return {
        "exists": True,
        "is_live": is_live and len(parsed_rows) > 0,
        "csv_name": csv_path.name,
        "server_utc": now_utc,
        "total_rows": len(parsed_rows),
        "last_timestamp_utc": parsed_rows[-1]["timestamp_utc"] if parsed_rows else "",
        "endpoints": endpoints_out,
        "recent": list(reversed(parsed_rows[-10:])),
    }


HTML_PAGE = """<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Live Chaos Probe Monitor</title>
<style>
  :root {
    --bg: #0b1120; --card: #111827; --border: #1f2937;
    --text: #f3f4f6; --muted: #9ca3af;
    --ok: #10b981; --err: #ef4444; --warn: #f59e0b; --accent: #38bdf8;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: var(--bg); color: var(--text); font: 14px/1.45 system-ui, -apple-system, sans-serif; padding: 14px; }
  .topbar { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap;
            background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 10px 14px; margin-bottom: 12px; }
  .title { display: flex; align-items: center; gap: 8px; font-weight: 700; font-size: 16px; }
  .dot { width: 10px; height: 10px; border-radius: 50%; background: var(--warn); }
  .dot.live { background: var(--ok); box-shadow: 0 0 8px var(--ok); }
  .state-tag { font-size: 11px; padding: 2px 7px; border-radius: 999px; font-weight: 700;
               background: rgba(245,158,11,.18); color: #fbbf24; border: 1px solid rgba(245,158,11,.4); }
  .state-tag.live { background: rgba(16,185,129,.18); color: #34d399; border-color: rgba(16,185,129,.4); }
  .meta { color: var(--muted); font-size: 12px; font-family: ui-monospace, Consolas, monospace; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; margin-bottom: 12px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }
  .ep-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
  .ep-name { font-size: 18px; font-weight: 700; font-family: ui-monospace, Consolas, monospace; }
  .badge { padding: 3px 10px; border-radius: 999px; font-weight: 700; font-size: 12px; font-family: ui-monospace, Consolas, monospace; }
  .badge.ok { background: rgba(16,185,129,.18); color: #34d399; border: 1px solid rgba(16,185,129,.4); }
  .badge.err { background: rgba(239,68,68,.2); color: #f87171; border: 1px solid rgba(239,68,68,.45); }
  .kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-bottom: 8px; }
  .kpi { background: #0f172a; border: 1px solid var(--border); border-radius: 8px; padding: 6px 8px; }
  .kpi .lbl { color: var(--muted); font-size: 11px; }
  .kpi .val { font-size: 15px; font-weight: 700; font-family: ui-monospace, Consolas, monospace; }
  .kpi .val.ok { color: #34d399; } .kpi .val.err { color: #f87171; } .kpi .val.warn { color: #fbbf24; }
  .subrow { color: var(--muted); font-size: 12px; font-family: ui-monospace, Consolas, monospace; margin-bottom: 8px; }
  .pills { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; min-height: 22px; }
  .pill { background: rgba(56,189,248,.14); color: #7dd3fc; border: 1px solid rgba(56,189,248,.35);
          border-radius: 6px; padding: 2px 7px; font-size: 11px; font-family: ui-monospace, Consolas, monospace; }
  .strip-lbl { color: var(--muted); font-size: 11px; margin-bottom: 4px; display: flex; justify-content: space-between; }
  .strip { display: flex; gap: 2px; height: 22px; align-items: stretch; background: #0f172a; padding: 3px; border-radius: 6px; }
  .bar { flex: 1; min-width: 2px; border-radius: 2px; }
  .bar.ok { background: var(--ok); } .bar.err { background: var(--err); }
  .chart-wrap { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; margin-bottom: 12px; }
  .chart-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; font-size: 13px; font-weight: 600; }
  .legend { display: flex; gap: 12px; font-size: 12px; color: var(--muted); }
  svg { width: 100%; height: 150px; display: block; background: #0f172a; border-radius: 6px; }
  table { width: 100%; border-collapse: collapse; font-family: ui-monospace, Consolas, monospace; font-size: 12px; }
  th, td { text-align: left; padding: 5px 8px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-weight: 600; }
  tr.fail td { background: rgba(239,68,68,.12); color: #fca5a5; }
  .empty { color: var(--muted); text-align: center; padding: 24px; }
</style>
</head>
<body>
  <div class="topbar">
    <div class="title">
      <span id="dot" class="dot"></span>
      <span>Live Chaos Probe Monitor</span>
      <span id="stateTag" class="state-tag">ĐANG CHỜ</span>
    </div>
    <div id="meta" class="meta">Đang chờ dữ liệu CSV...</div>
  </div>
  <div id="cards" class="grid"></div>
  <div class="chart-wrap">
    <div class="chart-head">
      <span>Latency (ms) — nhịp gần nhất</span>
      <div class="legend">
        <span style="color:#38bdf8">&#9632; /db</span>
        <span style="color:#10b981">&#9632; /health</span>
        <span style="color:#ef4444">&#9679; Lỗi 5xx / Timeout</span>
      </div>
    </div>
    <svg id="chart" viewBox="0 0 800 150" preserveAspectRatio="none"></svg>
  </div>
  <div class="card">
    <div class="chart-head"><span>10 request gần nhất</span></div>
    <table>
      <thead><tr><th>UTC</th><th>Endpoint</th><th>Status</th><th>Latency</th><th>Instance</th><th>Error</th></tr></thead>
      <tbody id="recent"></tbody>
    </table>
  </div>
<script>
const el = (tag, cls, txt) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (txt !== undefined) n.textContent = txt;
  return n;
};

function fmtRecovery(val) {
  if (val === 0) return { text: '0s (không lỗi)', cls: 'ok' };
  if (val === null || val === undefined) return { text: 'Đang hồi phục...', cls: 'warn' };
  return { text: `${val}s`, cls: val <= 30 ? 'ok' : 'warn' };
}

function renderCards(endpoints) {
  const wrap = document.getElementById('cards');
  wrap.replaceChildren();
  const names = Object.keys(endpoints);
  if (!names.length) {
    wrap.appendChild(el('div', 'card empty', 'Chưa có dòng dữ liệu nào. Hãy chạy probe_http.py ghi vào file CSV đã chọn.'));
    return;
  }
  for (const name of names) {
    const d = endpoints[name];
    const card = el('div', 'card');
    const head = el('div', 'ep-head');
    head.appendChild(el('span', 'ep-name', name));
    const latest = d.latest;
    const statusText = latest.http_status === 0 ? (latest.error || 'TIMEOUT') : `HTTP ${latest.http_status} · ${latest.latency_ms}ms`;
    head.appendChild(el('span', 'badge ' + (latest.ok ? 'ok' : 'err'), statusText));
    card.appendChild(head);

    const kpis = el('div', 'kpis');
    const addKpi = (lbl, val, cls='') => {
      const box = el('div', 'kpi');
      box.appendChild(el('div', 'lbl', lbl));
      box.appendChild(el('div', 'val ' + cls, val));
      kpis.appendChild(box);
    };
    addKpi('2xx Rate', `${d.success_rate_pct.toFixed(2)}%`, d.success_rate_pct >= 99 ? 'ok' : 'err');
    addKpi('5xx / NetErr', `${d.http_5xx} / ${d.timeouts}`, (d.http_5xx + d.timeouts) > 0 ? 'err' : 'ok');
    const rec = fmtRecovery(d.recovery_s);
    addKpi('Phục hồi 10x2xx', rec.text, rec.cls);
    addKpi('Total (2xx)', `${d.total} (${d.ok_2xx})`);
    card.appendChild(kpis);

    const allInstStr = Object.entries(d.instances_all || {})
      .map(([k, v]) => `${k.replace('.ec2.internal', '')}: ${v}`).join(' · ') || 'n/a';
    card.appendChild(el('div', 'subrow',
      `p50=${d.p50_ms ?? '-'}ms · p95=${d.p95_ms ?? '-'}ms · max=${d.max_ms ?? '-'}ms | Toàn phiên: ${allInstStr}`));

    const pills = el('div', 'pills');
    const instEntries = Object.entries(d.instances_recent_15 || {});
    if (!instEntries.length) {
      pills.appendChild(el('span', 'meta', '15 nhịp gần nhất: chưa có instance'));
    } else {
      for (const [inst, cnt] of instEntries) {
        pills.appendChild(el('span', 'pill', `15 nhịp gần nhất: ${inst.replace('.ec2.internal', '')} (${cnt})`));
      }
    }
    card.appendChild(pills);

    const sl = el('div', 'strip-lbl');
    sl.appendChild(el('span', '', `Timeline ${d.series.length} nhịp gần nhất (xanh = 2xx, đỏ = lỗi)`));
    sl.appendChild(el('span', '', d.series.length ? `${d.series[0].t} → ${d.series[d.series.length-1].t}` : ''));
    card.appendChild(sl);

    const strip = el('div', 'strip');
    for (const pt of d.series) {
      const b = el('div', 'bar ' + (pt.ok ? 'ok' : 'err'));
      b.title = `${pt.t}Z | HTTP ${pt.status} | ${pt.ms}ms | ${pt.inst || 'n/a'}`;
      strip.appendChild(b);
    }
    card.appendChild(strip);
    wrap.appendChild(card);
  }
}

function renderChart(endpoints) {
  const svg = document.getElementById('chart');
  svg.replaceChildren();
  const ns = 'http://www.w3.org/2000/svg';
  const db = (endpoints['/db'] && endpoints['/db'].series) || [];
  const hl = (endpoints['/health'] && endpoints['/health'].series) || [];
  let maxVal = 200;
  for (const p of db) if (p.ms > maxVal) maxVal = p.ms;
  for (const p of hl) if (p.ms > maxVal) maxVal = p.ms;
  if (!db.length && !hl.length) return;
  const maxMs = maxVal * 1.1;
  const W = 800, H = 150, pad = 12;

  const drawLine = (series, color) => {
    if (!series.length) return;
    const step = series.length > 1 ? (W - pad * 2) / (series.length - 1) : 0;
    const pts = series.map((p, i) => {
      const x = pad + i * step;
      const y = H - pad - (Math.min(p.ms, maxMs) / maxMs) * (H - pad * 2);
      return [x, y, p.ok];
    });
    const poly = document.createElementNS(ns, 'polyline');
    poly.setAttribute('fill', 'none');
    poly.setAttribute('stroke', color);
    poly.setAttribute('stroke-width', '2');
    poly.setAttribute('points', pts.map(p => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' '));
    svg.appendChild(poly);
    for (const [x, y, ok] of pts) {
      if (!ok) {
        const c = document.createElementNS(ns, 'circle');
        c.setAttribute('cx', x.toFixed(1));
        c.setAttribute('cy', y.toFixed(1));
        c.setAttribute('r', '3.5');
        c.setAttribute('fill', '#ef4444');
        svg.appendChild(c);
      }
    }
  };
  drawLine(hl, '#10b981');
  drawLine(db, '#38bdf8');
  const lbl = document.createElementNS(ns, 'text');
  lbl.setAttribute('x', '8'); lbl.setAttribute('y', '16');
  lbl.setAttribute('fill', '#9ca3af'); lbl.setAttribute('font-size', '11');
  lbl.textContent = `max ≈ ${Math.round(maxMs)} ms`;
  svg.appendChild(lbl);
}

function renderRecent(rows) {
  const tbody = document.getElementById('recent');
  tbody.replaceChildren();
  for (const r of rows) {
    const tr = el('tr', r.ok ? '' : 'fail');
    const t = r.timestamp_utc.length >= 19 ? r.timestamp_utc.slice(11, 19) + 'Z' : r.timestamp_utc;
    tr.appendChild(el('td', '', t));
    tr.appendChild(el('td', '', r.endpoint));
    tr.appendChild(el('td', '', r.http_status === 0 ? 'ERR' : String(r.http_status)));
    tr.appendChild(el('td', '', `${r.latency_ms} ms`));
    tr.appendChild(el('td', '', (r.app_instance || '-').replace('.ec2.internal', '')));
    tr.appendChild(el('td', '', r.error || '-'));
    tbody.appendChild(tr);
  }
}

async function tick() {
  try {
    const res = await fetch('/api/data', { cache: 'no-store' });
    const data = await res.json();
    const dot = document.getElementById('dot');
    const tag = document.getElementById('stateTag');
    if (!res.ok || data.error) {
      dot.className = 'dot';
      tag.className = 'state-tag';
      tag.textContent = 'LỖI ĐỌC FILE';
      document.getElementById('meta').textContent = data.error || `HTTP ${res.status}`;
      return;
    }
    if (data.is_live) {
      dot.className = 'dot live';
      tag.className = 'state-tag live';
      tag.textContent = 'LIVE';
    } else if (data.exists && data.total_rows > 0) {
      dot.className = 'dot';
      tag.className = 'state-tag';
      tag.textContent = 'DỮ LIỆU TĨNH / ĐÃ DỪNG';
    } else {
      dot.className = 'dot';
      tag.className = 'state-tag';
      tag.textContent = 'ĐANG CHỜ CSV';
    }
    document.getElementById('meta').textContent =
      `CSV: ${data.csv_name} | Rows: ${data.total_rows} | Last: ${data.last_timestamp_utc || 'waiting...'}`;
    renderCards(data.endpoints || {});
    renderChart(data.endpoints || {});
    renderRecent(data.recent || []);
  } catch (e) {
    document.getElementById('dot').className = 'dot';
    document.getElementById('stateTag').className = 'state-tag';
    document.getElementById('stateTag').textContent = 'MẤT KẾT NỐI';
    document.getElementById('meta').textContent = 'Mất kết nối local server...';
  } finally {
    setTimeout(tick, 1000);
  }
}
tick();
</script>
</body>
</html>
"""


def make_handler(csv_path: Path, window: int) -> type[BaseHTTPRequestHandler]:
    class LiveProbeHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path in ("/", "/index.html"):
                body = HTML_PAGE.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/api/data":
                try:
                    payload = json.dumps(load_probe_snapshot(csv_path, window=window)).encode("utf-8")
                    status = HTTPStatus.OK
                except (OSError, csv.Error) as exc:
                    payload = json.dumps({"error": f"{type(exc).__name__}: {exc}"}).encode("utf-8")
                    status = HTTPStatus.INTERNAL_SERVER_ERROR
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            self.send_error(HTTPStatus.NOT_FOUND)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return  # keep terminal clean during demo recording

    return LiveProbeHandler


def validate_live_inputs(alb_url: str, scenario_name: str) -> tuple[str, str]:
    """Validate interactive ALB URL and scenario filename stem."""
    url = alb_url.strip()
    if not (url.startswith("http://") or url.startswith("https://")) or any(ch.isspace() for ch in url):
        raise ValueError("ALB URL must start with http:// or https:// and contain no whitespace.")
    name = (scenario_name.strip() or "exp01-stop-ec2").removesuffix(".csv")
    if not SAFE_SCENARIO_RE.fullmatch(name) or ".." in name:
        raise ValueError("Scenario name may only contain letters, digits, '.', '_' or '-'.")
    return url, name


def run_interactive(port: int, window: int, no_open: bool) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    print("============================================================")
    print("  LIVE CHAOS PROBE MONITOR — Basic Chaos Engineering (Tuan 4)")
    print("============================================================\n")
    print("  [1] Xem thu giao dien + phan tich chi tiet (CSV Tuan 3: sc01-stop-ec2.csv)")
    print("  [2] Chay do THAT Tuan 4 (tu bat probe_http.py + mo giao dien Live)")
    print("  [3] Mo giao dien + phan tich cho 1 file CSV co san bat ky\n")

    choice = input("Chon che do (1/2/3): ").strip()
    if choice == "1":
        csv_path = repo_root / "tuan-03" / "ket-qua" / "sc01-stop-ec2.csv"
    elif choice == "2":
        raw_url = input("Dan ALB URL (vi du http://basic-chaos-alb-xxx.us-east-1.elb.amazonaws.com): ")
        raw_name = input("Ten file CSV (Enter = exp01-stop-ec2): ")
        try:
            alb_url, sc_name = validate_live_inputs(raw_url, raw_name)
        except ValueError as exc:
            print(f"Loi dau vao: {exc}")
            sys.exit(1)
        csv_path = repo_root / "tuan-04" / "ket-qua" / f"{sc_name}.csv"
        probe_script = repo_root / "tuan-03" / "scripts" / "probe_http.py"
        cmd = [
            sys.executable,
            str(probe_script),
            "--base-url",
            alb_url,
            "--duration",
            "0",
            "--output",
            str(csv_path),
        ]
        popen_kwargs: dict[str, Any] = {"cwd": str(repo_root)}
        if sys.platform == "win32" and hasattr(subprocess, "CREATE_NEW_CONSOLE"):
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
        print(f"\n[1/2] Dang bat probe_http.py ghi vao {csv_path} (bam Ctrl+C o cua so probe de dung)...")
        subprocess.Popen(cmd, **popen_kwargs)
    elif choice == "3":
        raw_path = input("Nhap duong dan file CSV (vi du tuan-04/ket-qua/exp01-stop-ec2.csv): ").strip()
        if not raw_path:
            print("Ban chua nhap duong dan file CSV.")
            sys.exit(1)
        candidate = Path(raw_path)
        csv_path = candidate if candidate.is_absolute() else (repo_root / candidate)
    else:
        print("Lua chon khong hop le.")
        sys.exit(1)

    serve_dashboard(csv_path, port=port, window=window, no_open=no_open)


def serve_dashboard(csv_path: Path, *, port: int, window: int, no_open: bool) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(csv_path, window))
    url = f"http://127.0.0.1:{port}"
    print(f"Live Probe Monitor running at {url} (watching: {csv_path}) — Ctrl+C to stop")
    if not no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped Live Probe Monitor.")
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Live local web UI for probe_http.py CSV output.")
    parser.add_argument("--csv", help="Path to CSV file being written by probe_http.py")
    parser.add_argument("--interactive", action="store_true", help="Launch interactive menu (used by mo-live-monitor.bat)")
    parser.add_argument("--port", type=int, default=8765, help="Localhost port 1-65535 (default: 8765)")
    parser.add_argument("--window", type=int, default=120, help="Recent ticks 1-1000 (default: 120)")
    parser.add_argument("--no-open", action="store_true", help="Do not auto-open browser")
    args = parser.parse_args()

    if not (1 <= args.port <= 65535):
        parser.error("--port must be between 1 and 65535.")
    if not (1 <= args.window <= 1000):
        parser.error("--window must be between 1 and 1000.")

    if args.interactive:
        run_interactive(port=args.port, window=args.window, no_open=args.no_open)
        return
    if not args.csv:
        parser.error("--csv is required unless --interactive is set.")
    serve_dashboard(Path(args.csv), port=args.port, window=args.window, no_open=args.no_open)


if __name__ == "__main__":
    main()
