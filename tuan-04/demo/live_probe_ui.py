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
                    "ts": r["timestamp_utc"],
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
    --bg: #090e1a; --card: #111827; --panel: #0d1424; --border: #1e293b;
    --text: #f8fafc; --muted: #94a3b8;
    --ok: #10b981; --err: #ef4444; --warn: #f59e0b; --accent: #38bdf8;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: var(--bg); color: var(--text); font: 14px/1.4 system-ui, -apple-system, sans-serif; padding: 12px; }
  .topbar { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap;
            background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 8px 12px; margin-bottom: 10px; }
  .left { display: flex; align-items: center; gap: 8px; font-weight: 700; font-size: 15px; }
  .right { display: flex; align-items: center; gap: 8px; }
  .dot { width: 9px; height: 9px; border-radius: 50%; background: var(--warn); }
  .dot.live { background: var(--ok); box-shadow: 0 0 8px var(--ok); animation: pulse 1.2s infinite; }
  @keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: .45; } }
  @keyframes flash { 0% { background: rgba(56,189,248,.22); } 100% { background: transparent; } }
  .flash { animation: flash .45s ease-out; }
  .tag { font-size: 11px; padding: 2px 8px; border-radius: 999px; font-weight: 700;
         background: rgba(245,158,11,.15); color: #fbbf24; border: 1px solid rgba(245,158,11,.35); }
  .tag.live { background: rgba(16,185,129,.15); color: #34d399; border-color: rgba(16,185,129,.4); }
  .meta { color: var(--muted); font-size: 12px; font-family: ui-monospace, Consolas, monospace; }
  .btn { background: #1e293b; color: var(--text); border: 1px solid #334155; border-radius: 6px;
         padding: 3px 9px; font-size: 12px; font-weight: 600; cursor: pointer; }
  .btn:hover { background: #334155; }
  .btn.active { background: rgba(56,189,248,.2); border-color: var(--accent); color: #7dd3fc; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(290px, 1fr)); gap: 10px; margin-bottom: 10px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 12px; }
  .ep-head { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 10px; gap: 8px; }
  .ep-name { font-size: 18px; font-weight: 800; font-family: ui-monospace, Consolas, monospace; }
  .live-num { font-size: 22px; font-weight: 800; font-family: ui-monospace, Consolas, monospace;
              font-variant-numeric: tabular-nums; letter-spacing: -.5px; }
  .live-num.ok { color: #34d399; } .live-num.err { color: #f87171; }
  .kpis { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-bottom: 10px; }
  .kpi { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 7px 9px; }
  .kpi .lbl { color: var(--muted); font-size: 11px; margin-bottom: 2px; }
  .kpi .val { font-size: 16px; font-weight: 700; font-family: ui-monospace, Consolas, monospace;
              font-variant-numeric: tabular-nums; }
  .kpi .val.ok { color: #34d399; } .kpi .val.err { color: #f87171; } .kpi .val.warn { color: #fbbf24; }
  .pills { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; min-height: 22px; }
  .pill { background: rgba(56,189,248,.12); color: #7dd3fc; border: 1px solid rgba(56,189,248,.3);
          border-radius: 6px; padding: 2px 7px; font-size: 11px; font-family: ui-monospace, Consolas, monospace; }
  .strip { display: flex; gap: 2px; height: 26px; align-items: stretch; background: var(--panel);
           padding: 3px; border-radius: 6px; border: 1px solid var(--border); }
  .bar { flex: 1; min-width: 2px; border-radius: 2px; transition: opacity .15s; }
  .bar.ok { background: var(--ok); } .bar.err { background: var(--err); }
  .bar.latest { box-shadow: 0 0 6px #fff; }
  .feed-head { display: flex; justify-content: space-between; color: var(--muted); font-size: 11px;
               text-transform: uppercase; letter-spacing: .5px; margin-bottom: 6px; }
  .feed { font-family: ui-monospace, Consolas, monospace; font-size: 12px; display: flex; flex-direction: column; gap: 3px; }
  .row { display: grid; grid-template-columns: 74px 66px 52px 72px 1fr; gap: 8px; padding: 4px 8px;
         border-radius: 6px; background: var(--panel); font-variant-numeric: tabular-nums; }
  .row.fail { background: rgba(239,68,68,.16); color: #fca5a5; }
  .row .st-ok { color: #34d399; font-weight: 700; }
  .row .st-err { color: #f87171; font-weight: 700; }
  .row .inst { color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .empty { color: var(--muted); text-align: center; padding: 20px; }
</style>
</head>
<body>
  <div class="topbar">
    <div class="left">
      <span id="dot" class="dot"></span>
      <span>Chaos Probe</span>
      <span id="stateTag" class="tag">ĐANG CHỜ</span>
    </div>
    <div class="right">
      <span id="meta" class="meta">Đang chờ CSV...</span>
      <button id="replayBtn" class="btn" type="button" title="Chạy thử hiệu ứng streaming trên dữ liệu hiện có">▶ Replay</button>
    </div>
  </div>
  <div id="cards" class="grid"></div>
  <div class="card">
    <div class="feed-head">
      <span>Live Stream (5 nhịp gần nhất)</span>
      <span id="clock" class="meta"></span>
    </div>
    <div id="feed" class="feed"></div>
  </div>
<script>
const el = (tag, cls, txt) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (txt !== undefined) n.textContent = txt;
  return n;
};

let lastTotal = -1;
let lastData = null;
let replayTimer = null;
let replayIdx = 0;

function shortInst(s) {
  return (s || '-').replace('.ec2.internal', '').replace(/^ip-/, '');
}

function renderCards(endpoints, animate) {
  const wrap = document.getElementById('cards');
  wrap.replaceChildren();
  const safeEps = endpoints && typeof endpoints === 'object' ? endpoints : {};
  const names = Object.keys(safeEps);
  if (!names.length) {
    wrap.appendChild(el('div', 'card empty', 'Chưa có dữ liệu. Hãy bật probe_http.py ghi vào file CSV.'));
    return;
  }
  for (const name of names) {
    const d = safeEps[name];
    if (!d || typeof d !== 'object') continue;
    const card = el('div', 'card');
    const latest = d.latest && typeof d.latest === 'object'
      ? d.latest : { http_status: 0, ok: false, latency_ms: 0, error: 'N/A' };
    const head = el('div', 'ep-head');
    head.appendChild(el('span', 'ep-name', name));
    const numTxt = latest.http_status === 0
      ? (latest.error || 'TIMEOUT')
      : `${latest.http_status} · ${latest.latency_ms ?? '-'} ms`;
    const num = el('span', 'live-num ' + (latest.ok ? 'ok' : 'err') + (animate ? ' flash' : ''), numTxt);
    head.appendChild(num);
    card.appendChild(head);

    const kpis = el('div', 'kpis');
    const addKpi = (lbl, val, cls='') => {
      const box = el('div', 'kpi');
      box.appendChild(el('div', 'lbl', lbl));
      box.appendChild(el('div', 'val ' + cls, val));
      kpis.appendChild(box);
    };
    const rate = Number.isFinite(Number(d.success_rate_pct)) ? Number(d.success_rate_pct) : 0;
    const s5xx = Number(d.http_5xx || 0);
    const to = Number(d.timeouts || 0);
    addKpi('2xx Rate', `${rate.toFixed(2)}%`, rate >= 99 ? 'ok' : 'err');
    addKpi('5xx / Timeout', `${s5xx} / ${to}`, (s5xx + to) > 0 ? 'err' : 'ok');
    const recTxt = d.recovery_s === 0 ? '0s' : (d.recovery_s === null || d.recovery_s === undefined ? '…' : `${d.recovery_s}s`);
    addKpi('p95 · Hồi phục', `${d.p95_ms ?? '-'}ms · ${recTxt}`, d.recovery_s === null ? 'warn' : '');
    card.appendChild(kpis);

    const pills = el('div', 'pills');
    const instEntries = Object.entries(d.instances_recent_15 || {});
    if (!instEntries.length) {
      pills.appendChild(el('span', 'meta', 'Instance (15 nhịp): n/a'));
    } else {
      for (const [inst, cnt] of instEntries) {
        pills.appendChild(el('span', 'pill', `${shortInst(inst)} (${cnt})`));
      }
    }
    card.appendChild(pills);

    const strip = el('div', 'strip');
    const slice = Array.isArray(d.series) ? d.series.slice(-60) : [];
    slice.forEach((pt, idx) => {
      if (!pt || typeof pt !== 'object') return;
      const cls = 'bar ' + (pt.ok ? 'ok' : 'err') + (idx === slice.length - 1 ? ' latest' : '');
      const b = el('div', cls);
      b.title = `${pt.t || ''}Z | HTTP ${pt.status ?? 0} | ${pt.ms ?? '-'}ms | ${shortInst(pt.inst)}`;
      strip.appendChild(b);
    });
    card.appendChild(strip);
    wrap.appendChild(card);
  }
}

function renderFeed(rows, animate) {
  const feed = document.getElementById('feed');
  feed.replaceChildren();
  const valid = Array.isArray(rows) ? rows.filter(r => r && typeof r === 'object') : [];
  const top = valid.slice(0, 5);
  if (!top.length) {
    feed.appendChild(el('div', 'empty', 'Đang chờ nhịp request đầu tiên...'));
    return;
  }
  top.forEach((r, idx) => {
    const cls = 'row' + (r.ok ? '' : ' fail') + (animate && idx === 0 ? ' flash' : '');
    const row = el('div', cls);
    const ts = typeof r.timestamp_utc === 'string' ? r.timestamp_utc : '';
    const t = ts.length >= 19 ? ts.slice(11, 19) + 'Z' : (ts || '--:--:--');
    row.appendChild(el('span', '', t));
    row.appendChild(el('span', '', String(r.endpoint || '-')));
    const st = Number(r.http_status || 0);
    row.appendChild(el('span', r.ok ? 'st-ok' : 'st-err', st === 0 ? 'ERR' : String(st)));
    row.appendChild(el('span', '', `${r.latency_ms ?? '-'} ms`));
    row.appendChild(el('span', 'inst', r.error ? `${shortInst(r.app_instance)} · ${r.error}` : shortInst(r.app_instance)));
    feed.appendChild(row);
  });
}

function buildReplayFrame(src, step) {
  const eps = Object.create(null);
  const recent = [];
  const srcEps = src && src.endpoints && typeof src.endpoints === 'object' ? src.endpoints : {};
  const limit = Math.max(0, Number(step || 0));
  for (const [name, d] of Object.entries(srcEps)) {
    const s = (d && Array.isArray(d.series) ? d.series.slice(0, limit) : [])
      .filter(p => p && typeof p === 'object');
    if (!s.length) continue;
    const okCount = s.filter(p => p.ok).length;
    const s5xx = s.filter(p => p.status >= 500 && p.status < 600).length;
    const to = s.filter(p => p.status === 0).length;
    const lats = s.map(p => Number(p.ms || 0)).sort((a, b) => a - b);
    const p95 = lats[Math.min(lats.length - 1, Math.max(0, Math.ceil(0.95 * lats.length) - 1))];
    const instMap = Object.create(null);
    for (const p of s.slice(-15)) if (p.inst) instMap[p.inst] = (instMap[p.inst] || 0) + 1;
    const last = s[s.length - 1];
    eps[name] = {
      success_rate_pct: (okCount / s.length) * 100,
      http_5xx: s5xx, timeouts: to, p95_ms: p95,
      recovery_s: d.recovery_s,
      latest: { http_status: last.status ?? 0, ok: Boolean(last.ok), latency_ms: last.ms ?? 0, error: (last.status ?? 0) === 0 ? 'TIMEOUT' : '' },
      instances_recent_15: instMap,
      series: s,
    };
    for (let i = Math.max(0, s.length - 5); i < s.length; i++) {
      const pt = s[i];
      const ts = typeof pt.ts === 'string' && pt.ts ? pt.ts : `2026-01-01T${pt.t || '00:00:00'}.000Z`;
      recent.push({
        _idx: i,
        timestamp_utc: ts,
        endpoint: name, http_status: pt.status ?? 0, ok: Boolean(pt.ok),
        latency_ms: pt.ms ?? 0, app_instance: pt.inst || '',
        error: pt.ok ? '' : ((pt.status ?? 0) === 0 ? 'Timeout' : `HTTP ${pt.status}`),
      });
    }
  }
  recent.sort((a, b) => b.timestamp_utc.localeCompare(a.timestamp_utc) || (b._idx - a._idx));
  return { endpoints: eps, recent: recent.slice(0, 5) };
}

function stopReplay() {
  if (replayTimer) { clearInterval(replayTimer); replayTimer = null; }
  const btn = document.getElementById('replayBtn');
  btn.classList.remove('active');
  btn.textContent = '▶ Replay';
}

document.getElementById('replayBtn').addEventListener('click', () => {
  if (replayTimer) { stopReplay(); if (lastData) renderFromSnapshot(lastData, false); return; }
  if (!lastData || !Object.keys(lastData.endpoints || {}).length) return;
  const replaySnapshot = JSON.parse(JSON.stringify(lastData));
  const maxLen = Math.max(...Object.values(replaySnapshot.endpoints || {}).map(d => (d && Array.isArray(d.series) ? d.series.length : 0)), 0);
  if (!maxLen) return;
  replayIdx = 1;
  const btn = document.getElementById('replayBtn');
  btn.classList.add('active');
  btn.textContent = '■ Stop';
  const stepFn = () => {
    const frame = buildReplayFrame(replaySnapshot, replayIdx);
    document.getElementById('dot').className = 'dot live';
    document.getElementById('stateTag').className = 'tag live';
    document.getElementById('stateTag').textContent = `REPLAY ${replayIdx}/${maxLen}`;
    renderCards(frame.endpoints, true);
    renderFeed(frame.recent, true);
    replayIdx = replayIdx >= maxLen ? 1 : replayIdx + 1;
  };
  stepFn();
  replayTimer = setInterval(stepFn, 450);
});

function renderFromSnapshot(data, animate) {
  const dot = document.getElementById('dot');
  const tag = document.getElementById('stateTag');
  if (data.is_live) {
    dot.className = 'dot live'; tag.className = 'tag live'; tag.textContent = 'LIVE';
  } else if (data.exists && data.total_rows > 0) {
    dot.className = 'dot'; tag.className = 'tag'; tag.textContent = 'STATIC';
  } else {
    dot.className = 'dot'; tag.className = 'tag'; tag.textContent = 'WAITING';
  }
  document.getElementById('meta').textContent = `${data.csv_name} · #${data.total_rows}`;
  document.getElementById('clock').textContent = data.last_timestamp_utc ? data.last_timestamp_utc.slice(11, 19) + 'Z' : '';
  renderCards(data.endpoints || {}, animate);
  renderFeed(data.recent || [], animate);
}

async function tick() {
  try {
    const res = await fetch('/api/data', { cache: 'no-store' });
    const data = await res.json();
    if (!res.ok || data.error) {
      stopReplay();
      document.getElementById('dot').className = 'dot';
      document.getElementById('stateTag').className = 'tag';
      document.getElementById('stateTag').textContent = 'LỖI';
      document.getElementById('meta').textContent = data.error || `HTTP ${res.status}`;
      return;
    }
    const changed = data.total_rows !== lastTotal;
    lastTotal = data.total_rows;
    lastData = data;
    if (!replayTimer) renderFromSnapshot(data, changed);
  } catch (e) {
    stopReplay();
    document.getElementById('dot').className = 'dot';
    document.getElementById('stateTag').className = 'tag';
    document.getElementById('stateTag').textContent = 'OFFLINE';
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
