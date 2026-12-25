"""Phone / mobile support: PWA shell, QR pairing, LAN info, arm64 build.

The QR encoder is checked against reference matrices produced by an
independent implementation (the ``qrcode`` package) at generation time, so
these tests need no third-party code at run time.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

# isolate UData before importing the app (same pattern as the other tests)
os.environ.setdefault("ULTRON_UDATA", tempfile.mkdtemp(prefix="ultron-mobile-"))
os.environ["ULTRON_MOCK"] = "1"

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "ultroncli" / "server" / "static"

# payload, version, sha256 of the module bitmap - produced with the
# reference implementation for the very same payload
REFERENCE = [
    ("http://192.168.1.20:8787/", 2,
     "77880c602ac831ec62d6c5304411798135a0c860c710733cbea3ca3585b0f51b"),
    ("http://10.0.0.7:8787/", 2,
     "573bf0c4c80a887e121b60c02643626540e2d3321ec2b76188c2c17c630a3040"),
    ("http://ultron-pc.local:8787/", 3,
     "41c1b2839bb0dfc12f969707675c3d034653382ad7797b62e9595e0c4546dd2b"),
    ("UltronCLI on your phone", 2,
     "8c9e147ce87133c75fc6201c90cffd9148e4e5baa4fde9314b54d02541bfe14b"),
    ("x" * 120, 7,
     "41c119024543b539bd799ab203cc47261edb7519b807a47253bc9b309594a73e"),
]


def _digest(matrix) -> str:
    return hashlib.sha256(
        "".join("".join(str(v) for v in row) for row in matrix).encode()
    ).hexdigest()


class TestQrEncoder(unittest.TestCase):
    """The QR code in the pairing panel must be scannable, always."""

    def test_matches_reference_matrices(self):
        from ultroncli.server import qr
        for text, version, digest in REFERENCE:
            with self.subTest(text=text[:30]):
                self.assertEqual(qr.pick_version(text.encode()), version)
                self.assertEqual(_digest(qr.matrix(text)), digest)

    def test_capacities_are_consistent(self):
        from ultroncli.server import qr
        # data codewords at level M, per version 1..10
        expected = [16, 28, 44, 64, 86, 108, 124, 154, 182, 216]
        self.assertEqual([qr.data_capacity(v) for v in range(1, 11)], expected)
        for version in range(1, 11):
            size = version * 4 + 17
            self.assertEqual(len(qr.matrix("a" * 1)) is not None, True)
            self.assertTrue(size >= 21)

    def test_version_boundaries(self):
        from ultroncli.server import qr
        self.assertEqual(qr.pick_version(b"x" * 14), 1)   # 1-M holds 14 bytes
        self.assertEqual(qr.pick_version(b"x" * 15), 2)
        with self.assertRaises(ValueError):
            qr.pick_version(b"x" * 214)

    def test_structure(self):
        from ultroncli.server import qr
        m = qr.matrix("http://192.168.1.20:8787/")
        self.assertEqual(len(m), 25)                      # version 2
        self.assertTrue(all(len(row) == 25 for row in m))
        # three finder patterns: 7x7 ring of dark modules + 3x3 core
        for row, col in ((0, 0), (0, 18), (18, 0)):
            self.assertEqual(m[row][col], 1)
            self.assertEqual(m[row + 3][col + 3], 1)
            self.assertEqual(m[row + 1][col + 1], 0)
        # timing patterns
        self.assertEqual(m[6][8], 1)
        self.assertEqual(m[8][6], 1)
        # dark module just above the bottom-left finder
        self.assertEqual(m[len(m) - 8][8], 1)

    def test_deterministic(self):
        from ultroncli.server import qr
        self.assertEqual(qr.matrix("http://a.b:1/"), qr.matrix("http://a.b:1/"))

    def test_svg(self):
        from ultroncli.server import qr
        svg = qr.to_svg("http://192.168.1.20:8787/")
        self.assertTrue(svg.startswith("<svg"))
        self.assertTrue(svg.endswith("</svg>"))
        self.assertIn('fill="#ffffff"', svg)             # scannable on screen
        self.assertIn("<path", svg)
        self.assertIn("shape-rendering=\"crispEdges\"", svg)
        # 25 modules + 2*4 quiet zone = 33 units, 5 px each
        self.assertIn('width="165"', svg)
        self.assertIn('viewBox="0 0 33 33"', svg)


class TestMobileInfo(unittest.TestCase):
    def test_lan_urls(self):
        from ultroncli.server import mobile
        with mock.patch.object(mobile, "lan_addresses",
                               return_value=["192.168.1.20"]):
            info = mobile.mobile_info(8787, "0.0.0.0")
        self.assertTrue(info["ready"])
        self.assertEqual(info["urls"], ["http://192.168.1.20:8787/"])
        self.assertEqual(info["qr_target"], "http://192.168.1.20:8787/")
        self.assertFalse(info["loopback_only"])

    def test_loopback_bind_is_reported(self):
        from ultroncli.server import mobile
        with mock.patch.object(mobile, "lan_addresses",
                               return_value=["192.168.1.20"]):
            info = mobile.mobile_info(8787, "127.0.0.1")
        self.assertTrue(info["loopback_only"])
        self.assertFalse(info["ready"])
        self.assertEqual(info["urls"], [])

    def test_no_network(self):
        from ultroncli.server import mobile
        with mock.patch.object(mobile, "lan_addresses", return_value=[]):
            info = mobile.mobile_info(5000, "0.0.0.0")
        self.assertFalse(info["ready"])
        self.assertEqual(info["qr_target"], "http://localhost:5000/")

    def test_current_host_is_offered(self):
        from ultroncli.server import mobile
        with mock.patch.object(mobile, "lan_addresses", return_value=[]):
            info = mobile.mobile_info(8787, "0.0.0.0", "192.168.1.50:8787")
        self.assertTrue(info["ready"])
        self.assertEqual(info["urls"], ["http://192.168.1.50:8787/"])
        self.assertEqual(info["qr_target"], "http://192.168.1.50:8787/")

    def test_localhost_origin_is_not_advertised(self):
        from ultroncli.server import mobile
        with mock.patch.object(mobile, "lan_addresses",
                               return_value=["192.168.1.20"]):
            info = mobile.mobile_info(8787, "0.0.0.0", "localhost:8787")
        self.assertEqual(info["urls"], ["http://192.168.1.20:8787/"])
        self.assertEqual(info["current_url"], "")

    def test_filters_loopback_addresses(self):
        from ultroncli.server import mobile
        faked = ["127.0.0.1", "169.254.3.4", "192.168.0.9"]

        def fake_socket(ip):
            return ip

        with mock.patch.object(mobile.socket, "socket") as sock, \
                mock.patch.object(mobile.socket, "gethostbyname_ex",
                                  return_value=("pc", [], faked)):
            sock.return_value.__enter__.return_value.getsockname.return_value = \
                ("127.0.0.1", 0)
            addrs = mobile.lan_addresses()
        self.assertEqual(addrs, ["192.168.0.9"])


class TestMobileEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ultroncli.server.httpd import make_server
        cls.httpd = make_server("127.0.0.1", 0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def _get(self, path):
        import urllib.request
        with urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}{path}", timeout=5) as r:
            return r.status, r.headers, r.read()

    def test_mobile_info(self):
        status, _headers, body = self._get("/api/mobile")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertEqual(data["port"], self.port)
        self.assertIsInstance(data["urls"], list)
        self.assertEqual(data["qr"], "/api/mobile/qr.svg")
        self.assertEqual(data["local_url"], f"http://localhost:{self.port}/")

    def test_qr_svg(self):
        status, headers, body = self._get("/api/mobile/qr.svg")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/svg+xml")
        self.assertTrue(body.startswith(b"<svg"))
        self.assertIn(b"<path", body)

    def test_manifest(self):
        status, headers, body = self._get("/manifest.webmanifest")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"],
                         "application/manifest+json")
        data = json.loads(body)
        self.assertEqual(data["display"], "standalone")
        self.assertEqual(data["theme_color"], "#0d1117")
        sizes = {(i["sizes"], i["type"], i["purpose"]) for i in data["icons"]}
        self.assertIn(("192x192", "image/png", "any"), sizes)
        self.assertIn(("512x512", "image/png", "maskable"), sizes)
        for icon in data["icons"]:
            self.assertTrue((STATIC / icon["src"]).is_file(), icon["src"])

    def test_service_worker(self):
        status, headers, body = self._get("/sw.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers["Content-Type"])
        self.assertEqual(headers["Service-Worker-Allowed"], "/")
        text = body.decode("utf-8")
        self.assertIn("ultroncli-shell", text)
        self.assertIn("/api/", text)          # live data is never cached
        self.assertIn("skipWaiting", text)

    def test_icons_served(self):
        for name, ctype in (("icons/icon-192.png", "image/png"),
                            ("icons/icon-maskable-512.png", "image/png"),
                            ("icons/apple-touch-icon.png", "image/png"),
                            ("icons/phone.svg", "image/svg+xml")):
            with self.subTest(name=name):
                status, headers, body = self._get("/" + name)
                self.assertEqual(status, 200)
                self.assertEqual(headers["Content-Type"], ctype)
                self.assertGreater(len(body), 200)


class TestMobileShell(unittest.TestCase):
    """The phone experience: drawer, safe areas, installable app."""

    def _read(self, name):
        return (STATIC / name).read_text(encoding="utf-8")

    def test_index_has_app_metadata(self):
        html = self._read("index.html")
        for needle in (
            "viewport-fit=cover",
            'rel="manifest" href="/manifest.webmanifest"',
            'name="theme-color"',
            'name="apple-mobile-web-app-capable"',
            'rel="apple-touch-icon" href="icons/apple-touch-icon.png"',
            'id="side-back"',
            'id="btn-mobile"',
            'id="modal-mobile"',
            'id="mobile-body"',
        ):
            self.assertIn(needle, html)

    def test_manifest_is_valid_json(self):
        data = json.loads(self._read("manifest.webmanifest"))
        self.assertEqual(data["name"], "UltronCLI")
        self.assertEqual(data["start_url"], "/?src=pwa")
        self.assertEqual(data["scope"], "/")
        self.assertIn("shortcuts", data)
        for icon in data["icons"]:
            self.assertTrue((STATIC / icon["src"]).is_file(), icon["src"])

    def test_icon_sizes(self):
        from PIL import Image
        for name, size in (("icons/icon-192.png", (192, 192)),
                           ("icons/icon-512.png", (512, 512)),
                           ("icons/icon-maskable-512.png", (512, 512)),
                           ("icons/apple-touch-icon.png", (180, 180))):
            with self.subTest(name=name):
                with Image.open(STATIC / name) as im:
                    self.assertEqual(im.size, size)
                    self.assertEqual(im.mode, "RGBA")

    def test_app_js_drawer_and_install(self):
        js = self._read("app.js")
        self.assertIn("function setDrawer", js)
        self.assertIn("function closeDrawer", js)
        self.assertIn("function isSmall", js)
        self.assertIn('navigator.serviceWorker.register("/sw.js"', js)
        self.assertIn("beforeinstallprompt", js)
        self.assertIn("/api/mobile", js)
        self.assertIn("function renderMobile", js)
        self.assertIn("closeDrawer()", js)      # chats close the drawer
        self.assertIn('e.key !== "Escape"', js)

    def test_css_is_phone_ready(self):
        css = self._read("style.css")
        self.assertIn("100dvh", css)
        self.assertIn("env(safe-area-inset-bottom)", css)
        self.assertIn("env(safe-area-inset-top)", css)
        self.assertIn("transform: translateX(-105%)", css)
        self.assertIn("font-size: 16px", css)   # stops iOS zoom-on-focus
        self.assertIn("@media (max-width: 760px)", css)
        self.assertIn("#side-back", css)

    def test_sw_never_caches_api(self):
        js = self._read("sw.js")
        self.assertIn('url.pathname.startsWith("/api/")', js)
        self.assertIn('request.method !== "GET"', js)
        self.assertIn("networkFirst", js)


class TestArm64Build(unittest.TestCase):
    def test_build_script_supports_arm64(self):
        script = (ROOT / "scripts" / "build_windows.py").read_text(
            encoding="utf-8")
        self.assertIn('"arm64"', script)
        self.assertIn('arch in ("x64", "arm64")', script)
        self.assertIn("machine_is_arm", script)
        # never bundle playwright when the wheel for this CPU is missing
        self.assertIn("import playwright", script)
        self.assertEqual(script.count('"--collect-all", "playwright"'), 1)

    def test_workflow_builds_every_architecture(self):
        wf = (ROOT / ".github" / "workflows" /
              "windows-build.yml").read_text(encoding="utf-8")
        self.assertIn("windows-11-arm", wf)
        for arch in ("x64", "x86", "arm64"):
            self.assertIn(f"arch: {arch}", wf)
        self.assertIn("UltronCLI-arm64", wf)
        self.assertIn("bundled/UltronCLI-arm64.exe", wf)
        self.assertIn("fail-fast: false", wf)

    def test_workflow_yaml_is_valid(self):
        # a broken workflow fails in 0s with no useful log, so parse it here
        try:
            import yaml
        except ImportError:                      # pragma: no cover
            self.skipTest("PyYAML not installed")
        wf = (ROOT / ".github" / "workflows" /
              "windows-build.yml").read_text(encoding="utf-8")
        data = yaml.safe_load(wf)
        self.assertIn("build", data["jobs"])
        entries = {e["arch"]: e for e in
                   data["jobs"]["build"]["strategy"]["matrix"]["include"]}
        self.assertEqual(entries["arm64"]["runner"], "windows-11-arm")
        self.assertEqual(entries["arm64"]["python-arch"], "arm64")
        self.assertEqual(entries["x64"]["runner"], "windows-latest")
        # every job needs a real step list, not a parsed scalar
        for name, job in data["jobs"].items():
            self.assertIsInstance(job.get("steps", []), list, name)

    def test_no_extra_workflows(self):
        workflows = sorted(p.name for p in
                           (ROOT / ".github" / "workflows").glob("*.yml"))
        self.assertEqual(workflows, ["windows-build.yml"])


if __name__ == "__main__":
    unittest.main()
