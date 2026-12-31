#!/usr/bin/env python3
"""Unit tests for tuan-04/demo/live_probe_ui.py."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from live_probe_ui import (
    compute_recovery_seconds,
    load_probe_snapshot,
    make_handler,
    validate_live_inputs,
)

# Note: last line has all 9 columns but intentionally NO trailing newline (simulating mid-flush write)
SAMPLE_CSV = (
    "timestamp_utc,elapsed_s,endpoint,http_status,ok,latency_ms,app_instance,request_id,error\n"
    "2026-12-31T10:00:00.000Z,0.0,/health,200,1,42.5,ip-10-42-1-10.ec2.internal,r1,\n"
    "2026-12-31T10:00:00.000Z,0.0,/db,200,1,65.0,ip-10-42-2-20.ec2.internal,r2,\n"
    "2026-12-31T10:00:01.000Z,1.0,/db,502,0,15.0,,r3,HTTPError:502\n"
    "2026-12-31T10:00:02.000Z,2.0,/db,0,0,3000.0,,,TimeoutError\n"
    "2026-12-31T10:00:03.000Z,3.0,/db,200,1,55.0,ip-10-42-1-10.ec2.internal,r4,\n"
    "2026-12-31T10:00:04.000Z,4.0,/db,502,0,3.0,,r5,HTTPError:5"
)


class LiveProbeUiTests(unittest.TestCase):
    def test_missing_file_returns_empty_snapshot(self) -> None:
        snap = load_probe_snapshot(Path("nonexistent-probe-file.csv"))
        self.assertFalse(snap["exists"])
        self.assertFalse(snap["is_live"])
        self.assertEqual(snap["total_rows"], 0)
        self.assertEqual(snap["endpoints"], {})

    def test_parses_csv_and_skips_unterminated_trailing_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "probe.csv"
            csv_path.write_text(SAMPLE_CSV, encoding="utf-8")
            snap = load_probe_snapshot(csv_path, window=10)

        self.assertTrue(snap["exists"])
        self.assertTrue(snap["is_live"])
        self.assertEqual(snap["total_rows"], 5)
        db = snap["endpoints"]["/db"]
        self.assertEqual(db["total"], 4)
        self.assertEqual(db["ok_2xx"], 2)
        self.assertEqual(db["http_5xx"], 1)
        self.assertEqual(db["timeouts"], 1)
        self.assertEqual(db["success_rate_pct"], 50.0)
        self.assertIsNone(db["recovery_s"])  # only 1 consecutive 2xx after fail (< 10)
        self.assertEqual(snap["recent"][0]["timestamp_utc"], "2026-12-31T10:00:03.000Z")

    def test_stale_file_marks_is_live_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "old.csv"
            csv_path.write_text(SAMPLE_CSV, encoding="utf-8")
            old_ts = time.time() - 60.0
            os.utime(csv_path, (old_ts, old_ts))
            snap = load_probe_snapshot(csv_path)
        self.assertTrue(snap["exists"])
        self.assertFalse(snap["is_live"])

    def test_compute_recovery_seconds_resets_on_interrupted_streak(self) -> None:
        rows = [{"timestamp_utc": "2026-12-31T10:00:00.000Z", "ok": False}]
        for i in range(1, 5):
            rows.append({"timestamp_utc": f"2026-12-31T10:00:{i:02d}.000Z", "ok": True})
        rows.append({"timestamp_utc": "2026-12-31T10:00:05.000Z", "ok": False})
        for i in range(6, 16):
            rows.append({"timestamp_utc": f"2026-12-31T10:00:{i:02d}.000Z", "ok": True})
        self.assertEqual(compute_recovery_seconds(rows), 6.0)

    def test_validate_live_inputs_rejects_shell_injection_and_traversal(self) -> None:
        url, name = validate_live_inputs("http://alb.us-east-1.elb.amazonaws.com", "")
        self.assertEqual(url, "http://alb.us-east-1.elb.amazonaws.com")
        self.assertEqual(name, "exp01-stop-ec2")
        with self.assertRaises(ValueError):
            validate_live_inputs("http://alb.example.com", "audit&echo PWN")
        with self.assertRaises(ValueError):
            validate_live_inputs("http://alb.example.com", "../escape")
        with self.assertRaises(ValueError):
            validate_live_inputs("ftp://bad.example.com", "exp01")

    def test_http_endpoints_serve_html_json_and_handle_dir_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "probe.csv"
            csv_path.write_text(SAMPLE_CSV, encoding="utf-8")
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(csv_path, 50))
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn(b"Live Chaos Probe Monitor", resp.read())
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/data", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    data = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(data["total_rows"], 5)
            finally:
                server.shutdown()
                server.server_close()

            err_server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Path(tmp), 50))
            err_port = err_server.server_address[1]
            err_thread = threading.Thread(target=err_server.serve_forever, daemon=True)
            err_thread.start()
            try:
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{err_port}/api/data", timeout=3)
                self.assertEqual(ctx.exception.code, 500)
                body = json.loads(ctx.exception.read().decode("utf-8"))
                self.assertIn("error", body)
            finally:
                err_server.shutdown()
                err_server.server_close()


if __name__ == "__main__":
    unittest.main()
