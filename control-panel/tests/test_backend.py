"""Security & functional tests for the devc Control Panel backend."""
from __future__ import annotations

import http.client
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

PANEL_ROOT = pathlib.Path(__file__).resolve().parent.parent
REPO_ROOT = PANEL_ROOT.parent
sys.path.insert(0, str(PANEL_ROOT))

from backend.collectors import (  # noqa: E402
    load_brand_config,
    parse_app_ports,
    parse_tools_env,
    SandboxCollector,
)
from backend.security import (  # noqa: E402
    COOKIE_NAME,
    CSRF_HEADER,
    PANEL_CSP,
    PQSessionSecrets,
    detect_openssl_pq_support,
)
from devc_panel import ControlPanelServer  # noqa: E402


class ControlPanelSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        assets = pathlib.Path(self._tmp.name)
        (assets / "index.html").write_text(
            '<!doctype html><meta name="devc-csrf" content="{{CSRF_TOKEN}}"><h1>OK</h1>',
            encoding="utf-8",
        )
        (assets / "app.css").write_text("body{color:#fff}", encoding="utf-8")
        (assets / "app.js").write_text("console.log('ok')", encoding="utf-8")
        self.server = ControlPanelServer(REPO_ROOT, port=0, tls=False, assets_dir=assets)
        self.server.start()

    def tearDown(self) -> None:
        self.server.stop()
        self._tmp.cleanup()

    def _req(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        try:
            hdrs = {"Host": f"127.0.0.1:{self.server.port}"}
            if headers:
                hdrs.update(headers)
            conn.request(method, path, body=body, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
        finally:
            conn.close()

    def _auth_cookie(self) -> str:
        tok = self.server.secrets.capability_token
        st, hdrs, _ = self._req("GET", f"/open?token={tok}")
        self.assertEqual(st, 302)
        self.assertEqual(hdrs.get("location"), "/")
        sc = hdrs.get("set-cookie", "")
        self.assertIn(f"{COOKIE_NAME}=", sc)
        self.assertIn("HttpOnly", sc)
        self.assertIn("SameSite=Strict", sc)
        return sc.split(";", 1)[0]

    def test_unauthenticated_rejected(self) -> None:
        st, hdrs, _ = self._req("GET", "/")
        self.assertEqual(st, 403)
        self.assertEqual(hdrs.get("content-security-policy"), PANEL_CSP)
        self.assertEqual(hdrs.get("referrer-policy"), "no-referrer")
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        st2, _, _ = self._req("GET", "/api/overview")
        self.assertEqual(st2, 403)
        st3, _, _ = self._req("GET", "/open?token=wrong")
        self.assertEqual(st3, 403)

    def test_capability_token_is_one_time_and_rotates(self) -> None:
        tok = self.server.secrets.capability_token
        st1, hdrs1, _ = self._req("GET", f"/open?token={tok}")
        self.assertEqual(st1, 302)
        self.assertIn(f"{COOKIE_NAME}=", hdrs1.get("set-cookie", ""))
        # Replaying the same capability token must be rejected.
        st2, _, body2 = self._req("GET", f"/open?token={tok}")
        self.assertEqual(st2, 403)
        self.assertIn(b"capability_token_consumed", body2)
        # Mint endpoint rejects missing/wrong admin token.
        st3, _, _ = self._req("POST", "/__panel/mint-open", body=b"{}")
        self.assertEqual(st3, 403)
        st4, _, _ = self._req("POST", "/__panel/mint-open", headers={"X-Devc-Admin": "wrong"}, body=b"{}")
        self.assertEqual(st4, 403)
        # Valid admin token rotates and yields a fresh usable one-time URL.
        st5, _, body5 = self._req(
            "POST",
            "/__panel/mint-open",
            headers={"X-Devc-Admin": self.server.admin_token},
            body=b"{}",
        )
        self.assertEqual(st5, 200)
        new_url = json.loads(body5.decode())["url"]
        new_tok = new_url.split("token=", 1)[1]
        self.assertNotEqual(new_tok, tok)
        st6, _, _ = self._req("GET", f"/open?token={new_tok}")
        self.assertEqual(st6, 302)
        st7, _, _ = self._req("GET", f"/open?token={new_tok}")
        self.assertEqual(st7, 403)

    def test_dns_rebinding_host_rejected(self) -> None:
        cookie = self._auth_cookie()
        st, _, _ = self._req("GET", "/api/overview", headers={"Host": "evil.example:80", "Cookie": cookie})
        self.assertEqual(st, 403)

    def test_disallowed_http_methods_405(self) -> None:
        cookie = self._auth_cookie()
        for method in ("PUT", "PATCH", "DELETE", "OPTIONS"):
            st, _, _ = self._req(method, "/api/overview", headers={"Cookie": cookie})
            self.assertEqual(st, 405, f"expected 405 for {method}")

    def test_csrf_and_origin_enforced_on_post(self) -> None:
        cookie = self._auth_cookie()
        payload = json.dumps({"domain": "example.com", "process": "aistudio2api"}).encode()
        # Missing CSRF
        st, _, _ = self._req(
            "POST", "/api/egress/test",
            headers={"Cookie": cookie, "Origin": f"http://127.0.0.1:{self.server.port}"},
            body=payload,
        )
        self.assertEqual(st, 403)
        # Wrong Origin
        st2, _, _ = self._req(
            "POST", "/api/egress/test",
            headers={
                "Cookie": cookie,
                CSRF_HEADER: self.server.secrets.csrf_token,
                "Origin": "https://evil.example",
            },
            body=payload,
        )
        self.assertEqual(st2, 403)
        # Missing both Origin and Sec-Fetch-Site
        st3, _, _ = self._req(
            "POST", "/api/egress/test",
            headers={"Cookie": cookie, CSRF_HEADER: self.server.secrets.csrf_token},
            body=payload,
        )
        self.assertEqual(st3, 403)

    def test_strict_allowlist_and_injection_rejection(self) -> None:
        cookie = self._auth_cookie()
        good_hdrs = {
            "Cookie": cookie,
            CSRF_HEADER: self.server.secrets.csrf_token,
            "Origin": f"http://127.0.0.1:{self.server.port}",
            "Sec-Fetch-Site": "same-origin",
        }
        # Shell injection in service name
        st, _, _ = self._req(
            "POST", "/api/services/control",
            headers=good_hdrs,
            body=json.dumps({"service": "cliproxy; id", "action": "status"}).encode(),
        )
        self.assertEqual(st, 400)
        # Unknown tool
        st2, _, _ = self._req(
            "POST", "/api/tools/set",
            headers=good_hdrs,
            body=json.dumps({"tool": "../../etc/passwd", "enabled": True}).encode(),
        )
        self.assertEqual(st2, 400)
        # Destroy is NOT allowlisted in lifecycle
        st3, _, _ = self._req(
            "POST", "/api/lifecycle",
            headers=good_hdrs,
            body=json.dumps({"action": "destroy", "confirm": True}).encode(),
        )
        self.assertEqual(st3, 400)
        # Rebuild without confirm=true rejected
        st4, _, _ = self._req(
            "POST", "/api/lifecycle",
            headers=good_hdrs,
            body=json.dumps({"action": "rebuild"}).encode(),
        )
        self.assertEqual(st4, 400)
        # Hostname injection rejected
        st5, _, _ = self._req(
            "POST", "/api/egress/test",
            headers=good_hdrs,
            body=json.dumps({"domain": "a.com; rm -rf /", "process": "aistudio2api"}).encode(),
        )
        self.assertEqual(st5, 400)
        # Privileged port rejected
        st6, _, _ = self._req(
            "POST", "/api/forward/control",
            headers=good_hdrs,
            body=json.dumps({"action": "add", "container_port": 22}).encode(),
        )
        self.assertEqual(st6, 400)

    def test_authenticated_read_endpoints(self) -> None:
        cookie = self._auth_cookie()
        hdrs = {"Cookie": cookie}
        st, _, body = self._req("GET", "/", headers=hdrs)
        self.assertEqual(st, 200)
        self.assertIn(self.server.secrets.csrf_token.encode(), body)

        st_logo, hdrs_logo, raw_logo = self._req("GET", "/assets/logo.svg", headers=hdrs)
        self.assertEqual(st_logo, 200)
        self.assertIn("image/svg+xml", hdrs_logo.get("content-type", ""))
        self.assertIn(b"<svg", raw_logo)

        for ep in ("/api/overview", "/api/vitals", "/api/services", "/api/tools", "/api/network", "/api/integrations", "/api/security"):
            st, _, raw = self._req("GET", ep, headers=hdrs)
            self.assertEqual(st, 200, f"{ep} failed: {raw!r}")
            data = json.loads(raw.decode())
            self.assertIsInstance(data, dict)
            if ep == "/api/overview":
                self.assertIn("brand", data)
                self.assertTrue(data["brand"].get("name"))


class PostQuantumTLSTests(unittest.TestCase):
    def test_pq_secrets_entropy(self) -> None:
        s = PQSessionSecrets.generate()
        self.assertGreaterEqual(len(s.capability_token), 40)
        self.assertGreaterEqual(len(s.csrf_token), 40)
        self.assertIn(".", s.session_cookie_value)
        self.assertTrue(s.verify_capability_token(s.capability_token))
        self.assertFalse(s.verify_capability_token("bad"))

    def test_tls13_x25519_mlkem768_handshake(self) -> None:
        pq = detect_openssl_pq_support()
        if not pq.get("pq_kem_available"):
            self.skipTest("OpenSSL ML-KEM not available on this host")
        with tempfile.TemporaryDirectory() as d:
            assets = pathlib.Path(d)
            (assets / "index.html").write_text("<h1>TLS</h1>", encoding="utf-8")
            srv = ControlPanelServer(REPO_ROOT, port=0, tls=True, assets_dir=assets)
            srv.start()
            try:
                res = subprocess.run(
                    ["openssl", "s_client", "-connect", f"127.0.0.1:{srv.port}", "-brief"],
                    input=b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
                    capture_output=True,
                    timeout=6,
                    check=False,
                )
                out = (res.stdout + res.stderr).decode(errors="replace")
                self.assertIn("TLSv1.3", out)
                self.assertIn("X25519MLKEM768", out)
            finally:
                srv.stop()


class ConfigCollectorsTests(unittest.TestCase):
    def test_brand_and_tools_local_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            ws = pathlib.Path(d)
            dc = ws / ".devcontainer"
            dc.mkdir(parents=True)
            (dc / "brand.env").write_text('BRAND_NAME="Glasscage"\nBRAND_CLI="glasscage"\nBRAND_ALIASES="gcage"\n', encoding="utf-8")
            (dc / "brand.local.env").write_text('BRAND_NAME="CustomBox"\nBRAND_ALIASES="cbox cb"\n', encoding="utf-8")
            brand = load_brand_config(ws)
            self.assertEqual(brand["name"], "CustomBox")
            self.assertEqual(brand["cli"], "glasscage")
            self.assertEqual(brand["aliases"], ["cbox", "cb"])

            (dc / "tools.env").write_text("INSTALL_CLAUDE=1\nINSTALL_GROK=1\n", encoding="utf-8")
            (dc / "tools.local.env").write_text("INSTALL_GROK=0\n", encoding="utf-8")
            switches = parse_tools_env(ws)
            self.assertTrue(switches["claude"])
            self.assertFalse(switches["grok"])

    def test_parse_app_ports_expands_local_env_and_live_bindings(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            ws = pathlib.Path(d)
            dc = ws / ".devcontainer"
            dc.mkdir(parents=True)
            (dc / "devcontainer.json").write_text(
                '{"appPort": ["127.0.0.1:${localEnv:CLIPROXY_HOST_PORT:8317}:8317", "127.0.0.1:7900:7900"]}',
                encoding="utf-8",
            )
            ports_default = parse_app_ports(ws)
            by_cp = {p["container_port"]: p for p in ports_default}
            self.assertEqual(by_cp[8317]["host_port"], 8317)
            self.assertEqual(by_cp[8317]["label"], "CLIProxyAPI Gateway")

            ports_live = parse_app_ports(ws, live_bindings={8317: 8319})
            by_cp_live = {p["container_port"]: p for p in ports_live}
            self.assertEqual(by_cp_live[8317]["host_port"], 8319)


class DesktopLinkTests(unittest.TestCase):
    """The desktop must be opened through the CLI token side channel."""

    def _actions(self, stdout: str, returncode: int = 0):
        from backend.actions import ActionDispatcher, JobManager
        from backend.collectors import SandboxCollector

        workspace = pathlib.Path(REPO_ROOT)
        jobs = JobManager(workspace, lambda kind, payload: None, lambda: None)
        collector = SandboxCollector(workspace)
        actions = ActionDispatcher(workspace, collector, jobs)
        seen: list[list[str]] = []

        def fake_run(argv, *, timeout=20.0):
            seen.append(list(argv))
            return returncode, stdout

        actions._run_sync = fake_run
        actions.seen = seen  # type: ignore[attr-defined]
        return actions

    def test_desktop_link_comes_from_display_url(self):
        url = "http://127.0.0.1:7900/open?token=abc123def456"
        actions = self._actions(url + "\n")
        res = actions.get_desktop_open_url()
        self.assertEqual(res["url"], url)
        self.assertEqual(actions.seen[-1][-2:], ["display", "url"])  # type: ignore[attr-defined]

    def test_desktop_link_failure_is_reported(self):
        from backend.actions import ActionError

        actions = self._actions("display not running", returncode=1)
        with self.assertRaises(ActionError):
            actions.get_desktop_open_url()

    def test_desktop_quick_link_requires_auth_url(self):
        """The desktop tile must mint a tokenized link, never a bare href."""
        source = (PANEL_ROOT / "backend" / "collectors.py").read_text()
        block = source.split('"id": "desktop"', 1)[1].split("},", 1)[0]
        self.assertIn('"needs_auth_url": True', block)
        app_js = (PANEL_ROOT / "assets" / "app.js").read_text()
        self.assertNotIn('href="http://127.0.0.1:7900/"', app_js)
        self.assertIn('data-open-url="desktop"', app_js)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class CollectorCacheTests(unittest.TestCase):
    """A job's invalidate() must win over a probe that was already running."""

    def test_probe_started_before_invalidate_does_not_repopulate_cache(self):
        import threading
        collector = SandboxCollector(pathlib.Path(tempfile.mkdtemp()))
        started, release = threading.Event(), threading.Event()

        def stale_probe():
            started.set()
            release.wait(5)
            return {"vpn": "down"}

        t = threading.Thread(target=collector._cached, args=("snap", 60, stale_probe))
        t.start()
        started.wait(5)
        collector.invalidate()  # the job finished while the probe was in flight
        release.set()
        t.join(5)

        fresh = collector._cached("snap", 60, lambda: {"vpn": "up"})
        self.assertEqual(fresh, {"vpn": "up"})

    def test_cache_still_serves_hits_without_invalidation(self):
        collector = SandboxCollector(pathlib.Path(tempfile.mkdtemp()))
        calls = []
        probe = lambda: calls.append(1) or len(calls)  # noqa: E731
        self.assertEqual(collector._cached("k", 60, probe), 1)
        self.assertEqual(collector._cached("k", 60, probe), 1)
        self.assertEqual(len(calls), 1)
