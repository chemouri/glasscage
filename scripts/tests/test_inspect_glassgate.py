"""Unit tests for scripts/inspect-glassgate.py (live Glassgate API inspector)."""
from __future__ import annotations

import importlib.util
import io
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "inspect-glassgate.py"


def _load_mod():
    spec = importlib.util.spec_from_file_location("inspect_glassgate", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class InspectGlassgateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = _load_mod()

    def test_format_stats_table_sorting_and_filtering(self) -> None:
        stats = {
            "total_flows": 42,
            "blocked_flows": 3,
            "dlp_flows": 2,
            "total_up_bytes": 1536,
            "total_down_bytes": 4096,
        }
        endpoints = [
            {
                "domain": "small.example.com",
                "process": "curl",
                "requests": 2,
                "blocked": 0,
                "dlp_alerts": 0,
                "up_bytes": 100,
                "down_bytes": 200,
                "policy_status": "ALLOWED",
            },
            {
                "domain": "api.qoder.com",
                "process": "qoder-ide",
                "requests": 10,
                "blocked": 1,
                "dlp_alerts": 2,
                "up_bytes": 1024,
                "down_bytes": 2048,
                "policy_status": "UNLISTED",
            },
        ]
        out = self.mod.format_stats_output(stats, endpoints, top=10, raw_bytes=False)
        self.assertIn("ENDPOINT", out)
        self.assertIn("Summary: Total flows=42 | Blocked=3 | DLP alerts=2", out)
        # Higher byte endpoint appears first
        self.assertLess(out.index("api.qoder.com"), out.index("small.example.com"))

        filtered = self.mod.format_stats_output(stats, endpoints, pattern="qoder")
        self.assertIn("api.qoder.com", filtered)
        self.assertNotIn("small.example.com", filtered)

        raw_out = self.mod.format_stats_output(stats, endpoints, raw_bytes=True, pattern="small")
        self.assertIn("300", raw_out)
        self.assertIn("Up=1536", raw_out)

        empty_out = self.mod.format_stats_output(stats, endpoints, pattern="no-such-host")
        self.assertIn("No endpoints matched filter 'no-such-host'.", empty_out)

    def test_format_flow_line_and_stream_no_follow(self) -> None:
        flows = [
            {
                "id": "fl-2",
                "timestamp": "2026-12-25T19:50:02Z",
                "ts_epoch": 200,
                "verdict": "BLOCK",
                "process": "curl",
                "pid": 222,
                "method": "GET",
                "host": "blocked.example.org",
                "path": "/secret",
                "status_code": 403,
                "duration_ms": 5,
                "req_bytes": 120,
                "resp_bytes": 64,
                "dlp_alerts": [{"rule": "key"}],
            },
            {
                "id": "fl-1",
                "timestamp": "2026-12-25T19:50:01Z",
                "ts_epoch": 100,
                "verdict": "ALLOW",
                "process": "qoder-ide",
                "pid": 111,
                "method": "POST",
                "host": "download.qoder.com",
                "path": "/v1/check",
                "status_code": 200,
                "duration_ms": 42,
                "req_bytes": 512,
                "resp_bytes": 2048,
                "dissector": "http_json",
                "dlp_alerts": [],
            },
        ]
        line = self.mod.format_flow_line(flows[1])
        self.assertIn("19:50:01", line)
        self.assertIn("ALLOW", line)
        self.assertIn("qoder-ide:111", line)
        self.assertIn("POST", line)
        self.assertIn("download.qoder.com/v1/check", line)
        self.assertIn("-> 200 42ms 512B/2.0KB [http_json]", line)

        buf = io.StringIO()
        with (
            mock.patch.object(self.mod, "_read_local_token", return_value="dummy-tok"),
            mock.patch.object(self.mod, "_api_request", return_value={"flows": flows}),
            mock.patch("sys.stdout", buf),
        ):
            rc = self.mod.main(["--local", "stream", "--no-follow", "--limit", "5", "qoder"])
        self.assertEqual(rc, 0)
        rendered = buf.getvalue()
        self.assertIn("download.qoder.com/v1/check", rendered)
        self.assertNotIn("blocked.example.org", rendered)


if __name__ == "__main__":
    unittest.main()
