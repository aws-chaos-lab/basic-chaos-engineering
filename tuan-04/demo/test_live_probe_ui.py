#!/usr/bin/env python3
"""Unit tests for tuan-04/demo/live_probe_ui.py."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from live_probe_ui import load_probe_snapshot, make_handler

SAMPLE_CSV = """timestamp_utc,elapsed_s,endpoint,http_status,ok,latency_ms,app_instance,request_id,error
2026-12-31T10:00:00.000Z,0.0,/health,200,1,42.5,ip-10-42-1-10.ec2.internal,r1,
2026-12-31T10:00:00.000Z,0.0,/db,200,1,65.0,ip-10-42-2-20.ec2.internal,r2,
2026-12-31T10:00:01.000Z,1.0,/db,502,0,15.0,,r3,HTTPError:502
2026-12-31T10:00:02.000Z,2.0,/db,0,0,3000.0,,,TimeoutError
2026-12-31T10:00:03.000Z,3.0,/db,200,1,55.0,ip-10-42-1-10.ec2.internal,r4,
2026-12-31T10:00:04.000Z,4.0,/db,200,1,truncated_line
"""


class LiveProbeUiTests(unittest.TestCase):
    def test_missing_file_returns_empty_snapshot(self) -> None:
        snap = load_probe_snapshot(Path("nonexistent-probe-file.csv"))
        self.assertFalse(snap["exists"])
        self.assertEqual(snap["total_rows"], 0)
        self.assertEqual(snap["endpoints"], {})

    def test_parses_csv_and_skips_partial_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "probe.csv"
            csv_path.write_text(SAMPLE_CSV, encoding="utf-8")
            snap = load_probe_snapshot(csv_path, window=10)

        self.assertTrue(snap["exists"])
        self.assertEqual(snap["total_rows"], 5)
        db = snap["endpoints"]["/db"]
        self.assertEqual(db["total"], 4)
        self.assertEqual(db["ok_2xx"], 2)
        self.assertEqual(db["http_5xx"], 1)
        self.assertEqual(db["timeouts"], 1)
        self.assertEqual(db["success_rate_pct"], 50.0)
        self.assertEqual(db["instances_recent_15"], {"ip-10-42-2-20.ec2.internal": 1, "ip-10-42-1-10.ec2.internal": 1})
        self.assertEqual(len(snap["recent"]), 5)
        self.assertEqual(snap["recent"][0]["timestamp_utc"], "2026-12-31T10:00:03.000Z")

    def test_http_endpoints_serve_html_and_json(self) -> None:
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


if __name__ == "__main__":
    unittest.main()
