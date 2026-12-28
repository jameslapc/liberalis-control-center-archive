# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 jameslapc
"""Update-check and changelog tests. Network is always mocked."""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError, URLError

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import changelog  # noqa: E402
import suncomm_ui as ui  # noqa: E402
import update_check as uc  # noqa: E402


GITHUB_LATEST = "https://api.github.com/repos/jameslapc/suncomm-control-center/releases/latest"
GITHUB_LIST = "https://api.github.com/repos/jameslapc/suncomm-control-center/releases"
ALLOWED_PAGE = "https://github.com/jameslapc/suncomm-control-center/releases/tag/v1.7.0"


def _release(tag, body="Notes", prerelease=False, draft=False, html_url=None):
    ver = tag[1:] if tag.startswith("v") else tag
    return {
        "tag_name": tag,
        "name": "Suncomm Control Center " + ver,
        "body": body,
        "html_url": html_url or ("https://github.com/jameslapc/suncomm-control-center/releases/tag/" + tag),
        "prerelease": prerelease,
        "draft": draft,
    }


class FakeResponse:
    def __init__(self, status=200, body=b"{}", headers=None):
        self.status = status
        self._body = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.headers = headers or {}

    def read(self):
        return self._body

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class UpdateCheckTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {n: getattr(ui, n) for n in ("CONFIG_DIR", "CONFIG_PATH")}
        ui.CONFIG_DIR = Path(self.tmp.name)
        ui.CONFIG_PATH = ui.CONFIG_DIR / "config.json"
        uc.reset_runtime_state()
        self.calls = []

    def tearDown(self):
        uc.reset_runtime_state()
        for n, v in self.saved.items():
            setattr(ui, n, v)
        self.tmp.cleanup()

    def live_app(self):
        app = ui.SuncommApp(force_demo=False)
        app.cfg["mode"] = "wapi"
        app._forced_demo = False
        return app

    def demo_app(self):
        return ui.SuncommApp(force_demo=True)

    def mock_urlopen(self, handler):
        def wrapped(req, timeout=None, context=None):
            url = req.full_url if hasattr(req, "full_url") else req.get_full_url()
            headers = {k: v for k, v in req.header_items()} if hasattr(req, "header_items") else dict(req.headers)
            self.calls.append({"url": url, "headers": headers, "timeout": timeout, "context": context})
            return handler(url, headers)
        return mock.patch("update_check.urllib.request.urlopen", side_effect=wrapped)


class TestVersionCompare(unittest.TestCase):
    def test_semver_order(self):
        self.assertLess(uc.compare_versions("1.6.3", "1.6.4"), 0)
        self.assertGreater(uc.compare_versions("1.7.0", "1.6.9"), 0)
        self.assertEqual(uc.compare_versions("v1.6.4", "1.6.4"), 0)
        self.assertLess(uc.compare_versions("1.6.4-rc.1", "1.6.4"), 0)
        self.assertLess(uc.compare_versions("1.6.4-rc.1", "1.6.4-rc.2"), 0)
        self.assertGreater(uc.compare_versions("1.6.10", "1.6.9"), 0)

    def test_malformed_tags_are_rejected(self):
        for bad in ("", "latest", "1.6", "v", "1.6.4.0.1", "not-a-version", "1.6.x"):
            self.assertIsNone(uc.parse_version(bad), bad)
            self.assertIsNone(uc.compare_versions(bad, "1.6.4"), bad)

    def test_prerelease_and_draft_filtering(self):
        self.assertTrue(uc.is_prerelease_tag("v1.7.0-rc.1"))
        self.assertFalse(uc.is_prerelease_tag("v1.7.0"))
        chosen = uc.pick_latest_release(
            [
                _release("v1.8.0-rc.1", prerelease=True),
                _release("v1.7.0"),
                _release("v1.9.0", draft=True),
                _release("not-a-version"),
            ],
            include_prereleases=False,
        )
        self.assertEqual(chosen["tag_name"], "v1.7.0")
        chosen_pre = uc.pick_latest_release(
            [_release("v1.8.0-rc.1", prerelease=True), _release("v1.7.0")],
            include_prereleases=True,
        )
        self.assertEqual(chosen_pre["tag_name"], "v1.8.0-rc.1")


class TestChangelog(unittest.TestCase):
    SAMPLE = """# Changelog

## [1.7.0] - 2026-12-28

### Added
- Newer thing

## [1.6.5] - 2026-12-20

### Fixed
- Middle fix

## [1.6.4] - 2026-12-18

### Added
- Installed notes

## [1.6.3] - 2026-12-10

### Fixed
- Old fix
"""

    def test_parser_reads_keep_a_changelog_sections(self):
        parsed = changelog.parse_changelog(self.SAMPLE)
        self.assertEqual([p["version"] for p in parsed], ["1.7.0", "1.6.5", "1.6.4", "1.6.3"])
        self.assertIn("Newer thing", parsed[0]["body"])
        self.assertEqual(changelog.extract_section(self.SAMPLE, "1.6.4").strip().splitlines()[0], "### Added")

    def test_missing_section_raises(self):
        with self.assertRaises(changelog.ChangelogError):
            changelog.extract_section(self.SAMPLE, "9.9.9")

    def test_version_range_is_newest_first_and_excludes_installed(self):
        selected = changelog.versions_between(self.SAMPLE, installed="1.6.4", latest="1.7.0")
        self.assertEqual([s["version"] for s in selected], ["1.7.0", "1.6.5"])

    def test_markdown_escapes_html_and_javascript_links(self):
        raw = (
            "## Hello\n"
            "- item with **bold** and `code`\n"
            "<script>alert(1)</script>\n"
            "[ok](https://github.com/jameslapc/suncomm-control-center/releases)\n"
            "[bad](javascript:alert(1))\n"
            "[other](https://evil.example/x)\n"
        )
        html = changelog.render_markdown(raw)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("<strong>bold</strong>", html)
        self.assertIn("<code>code</code>", html)
        self.assertIn('href="https://github.com/jameslapc/suncomm-control-center/releases"', html)
        self.assertNotIn("javascript:", html)
        self.assertNotIn("evil.example", html)
        self.assertIn("bad", html)

    def test_markdown_length_is_capped(self):
        html = changelog.render_markdown("x" * 50000)
        self.assertLessEqual(len(html), changelog.MAX_HTML_CHARS + 80)

    def test_bundled_changelog_has_backfill_and_current(self):
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        versions = [p["version"] for p in changelog.parse_changelog(text)]
        self.assertIn("1.6.2", versions)
        self.assertIn("1.6.3", versions)
        self.assertIn(ui.APP_VERSION, versions)
        section = changelog.extract_section(text, ui.APP_VERSION)
        self.assertTrue(section.strip())


class TestUrlAllowlist(unittest.TestCase):
    def test_only_this_repo_https_github_urls(self):
        self.assertTrue(uc.allowed_release_url(ALLOWED_PAGE))
        self.assertTrue(uc.allowed_release_url("https://github.com/jameslapc/suncomm-control-center/"))
        for bad in (
            "http://github.com/jameslapc/suncomm-control-center/releases",
            "https://github.com/other/suncomm-control-center/releases",
            "https://evil.example/jameslapc/suncomm-control-center/",
            "javascript:alert(1)",
            "https://github.com/jameslapc/suncomm-control-center.evil.com/",
            "https://api.github.com/repos/jameslapc/suncomm-control-center/releases/latest",
            "",
        ):
            self.assertFalse(uc.allowed_release_url(bad), bad)


class TestNetworkAndCache(UpdateCheckTestCase):
    def test_user_agent_and_https_only(self):
        def handler(url, headers):
            self.assertTrue(url.startswith("https://api.github.com/repos/jameslapc/suncomm-control-center/"))
            ua = headers.get("User-agent") or headers.get("User-Agent")
            self.assertEqual(ua, "SuncommControlCenter/" + ui.APP_VERSION)
            joined = " ".join(headers.keys()).lower() + " " + " ".join(str(v) for v in headers.values()).lower()
            for leak in ("imei", "router", "telemetry", "uuid"):
                self.assertNotIn(leak, joined)
            if url.endswith("/releases/latest"):
                return FakeResponse(200, _release("v9.9.9", "Hello"), {"ETag": '"abc"'})
            return FakeResponse(200, [_release("v9.9.9", "Hello")], {"ETag": '"list"'})

        app = self.live_app()
        with self.mock_urlopen(handler):
            result = uc.check_for_updates(app, force=True)
        self.assertTrue(result["update_available"])
        self.assertEqual(result["latest"], "9.9.9")
        self.assertTrue(self.calls)
        ctx = self.calls[0]["context"]
        self.assertIsNotNone(ctx)
        self.assertTrue(getattr(ctx, "check_hostname", True))

    def test_etag_if_none_match_and_304(self):
        state = {"n": 0}

        def handler(url, headers):
            state["n"] += 1
            inm = headers.get("If-none-match") or headers.get("If-None-Match")
            if state["n"] > 2:
                self.assertEqual(inm, '"abc"' if url.endswith("/latest") else '"list"')
                raise HTTPError(url, 304, "Not Modified", hdrs={"ETag": inm}, fp=None)
            if url.endswith("/releases/latest"):
                return FakeResponse(200, _release("v9.9.9"), {"ETag": '"abc"'})
            return FakeResponse(200, [_release("v9.9.9")], {"ETag": '"list"'})

        app = self.live_app()
        with self.mock_urlopen(handler):
            first = uc.check_for_updates(app, force=True)
            second = uc.check_for_updates(app, force=True)
        self.assertEqual(first["latest"], "9.9.9")
        self.assertEqual(second["latest"], "9.9.9")
        cache = json.loads((ui.CONFIG_DIR / "update-check.json").read_text(encoding="utf-8"))
        self.assertEqual(cache.get("etag_latest"), '"abc"')

    def test_24_hour_throttle(self):
        def handler(url, headers):
            if url.endswith("/releases/latest"):
                return FakeResponse(200, _release("v9.9.9"), {"ETag": '"abc"'})
            return FakeResponse(200, [_release("v9.9.9")], {"ETag": '"list"'})

        app = self.live_app()
        with self.mock_urlopen(handler):
            uc.check_for_updates(app, force=True)
            n = len(self.calls)
            again = uc.check_for_updates(app, force=False)
        self.assertEqual(len(self.calls), n)
        self.assertEqual(again["latest"], "9.9.9")

        cache_path = ui.CONFIG_DIR / "update-check.json"
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
        cache["last_checked"] = time.time() - (25 * 3600)
        cache_path.write_text(json.dumps(cache), encoding="utf-8")
        with self.mock_urlopen(handler):
            uc.check_for_updates(app, force=False)
        self.assertGreater(len(self.calls), n)

    def test_offline_404_403_timeout_and_bad_json_are_quiet(self):
        app = self.live_app()

        def boom_offline(url, headers):
            raise URLError("offline")

        def boom_timeout(url, headers):
            raise TimeoutError("timed out")

        def http_err(code):
            def handler(url, headers):
                raise HTTPError(url, code, "err", hdrs={}, fp=None)
            return handler

        def bad_json(url, headers):
            return FakeResponse(200, b"{not json", {"ETag": '"x"'})

        for handler in (boom_offline, boom_timeout, http_err(404), http_err(403), bad_json):
            uc.reset_runtime_state()
            with self.mock_urlopen(handler):
                result = uc.check_for_updates(app, force=True)
            self.assertTrue(result["ok"])
            self.assertFalse(result["update_available"])
            self.assertEqual(result["message"], "Couldn't check, try again later")
            self.assertFalse(result["notify"])

    def test_cache_file_is_private(self):
        def handler(url, headers):
            if url.endswith("/releases/latest"):
                return FakeResponse(200, _release("v9.9.9"), {"ETag": '"abc"'})
            return FakeResponse(200, [_release("v9.9.9")], {"ETag": '"list"'})

        app = self.live_app()
        with self.mock_urlopen(handler):
            uc.check_for_updates(app, force=True)
        path = ui.CONFIG_DIR / "update-check.json"
        mode = stat.S_IMODE(path.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_skip_and_remind_later(self):
        def handler(url, headers):
            if url.endswith("/releases/latest"):
                return FakeResponse(200, _release("v9.9.9", "Hello"), {"ETag": '"abc"'})
            return FakeResponse(200, [_release("v9.9.9", "Hello")], {"ETag": '"list"'})

        app = self.live_app()
        with self.mock_urlopen(handler):
            found = uc.check_for_updates(app, force=True)
        self.assertTrue(found["notify"])
        reminded = uc.remind_later(app)
        self.assertFalse(reminded["notify"])
        skipped = uc.skip_version(app, "9.9.9")
        self.assertFalse(skipped["notify"])
        self.assertEqual(app.cfg.get("update_skipped_version"), "9.9.9")
        status = uc.status_payload(app)
        self.assertFalse(status["notify"])

    def test_demo_never_contacts_network(self):
        app = self.demo_app()

        def handler(url, headers):
            raise AssertionError("demo mode must not contact the network: " + url)

        with self.mock_urlopen(handler):
            result = uc.check_for_updates(app, force=True)
            notes = uc.whats_new_payload(app)
        self.assertEqual(self.calls, [])
        self.assertTrue(result["demo"])
        self.assertTrue(result["update_available"])
        self.assertTrue(result["notify"])
        self.assertGreaterEqual(len(notes["versions"]), 2)
        self.assertEqual(notes["versions"][0]["version"], result["latest"])

    def test_whats_new_range_from_releases_list(self):
        releases = [
            _release("v1.7.0", "Latest notes"),
            _release("v1.6.5", "Middle notes"),
            _release("v" + ui.APP_VERSION, "Installed notes"),
            _release("v1.6.3", "Old notes"),
        ]

        def handler(url, headers):
            if url.endswith("/releases/latest"):
                return FakeResponse(200, releases[0], {"ETag": '"abc"'})
            self.assertIn("/releases?", url)
            return FakeResponse(200, releases, {"ETag": '"list"'})

        app = self.live_app()
        with mock.patch.object(ui, "APP_VERSION", "1.6.4"), mock.patch.object(uc, "APP_VERSION", "1.6.4"):
            with self.mock_urlopen(handler):
                uc.check_for_updates(app, force=True)
                notes = uc.whats_new_payload(app)
        self.assertEqual([v["version"] for v in notes["versions"]], ["1.7.0", "1.6.5"])
        self.assertIn("Latest notes", notes["versions"][0]["body"])

    def test_whats_new_falls_back_to_latest_body(self):
        def handler(url, headers):
            if "/releases?" in url:
                raise HTTPError(url, 404, "nope", hdrs={}, fp=None)
            return FakeResponse(200, _release("v9.9.9", "Only latest body"), {"ETag": '"abc"'})

        app = self.live_app()
        with self.mock_urlopen(handler):
            uc.check_for_updates(app, force=True)
            notes = uc.whats_new_payload(app)
        self.assertEqual(len(notes["versions"]), 1)
        self.assertIn("Only latest body", notes["versions"][0]["body"])

    def test_open_url_rejects_foreign_links(self):
        app = self.live_app()
        bad = uc.open_release_url(app, "https://evil.example/")
        self.assertFalse(bad["ok"])
        with mock.patch("update_check.webbrowser.open") as opened:
            good = uc.open_release_url(app, ALLOWED_PAGE)
        self.assertTrue(good["ok"])
        opened.assert_called_once()

    def test_api_routes_exist(self):
        app = self.demo_app()
        st = ui.dispatch_api(app, "GET", "/api/updates")
        self.assertEqual(st.status, 200)
        self.assertTrue(st.payload["ok"])
        notes = ui.dispatch_api(app, "GET", "/api/updates/notes")
        self.assertEqual(notes.status, 200)
        current = ui.dispatch_api(app, "GET", "/api/changelog")
        self.assertEqual(current.status, 200)
        self.assertEqual(current.payload["version"], ui.APP_VERSION)
        denied = ui.dispatch_api(app, "POST", "/api/updates/open", {"url": "https://evil.example/"})
        self.assertGreaterEqual(denied.status, 400)


class TestRepoFiles(unittest.TestCase):
    def test_changelog_and_workflow_extraction(self):
        changelog_text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        body = changelog.extract_section(changelog_text, ui.APP_VERSION)
        self.assertIn("###", body)
        workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn("permissions:", workflow)
        self.assertIn("contents: read", workflow)
        self.assertIn("contents: write", workflow)
        self.assertRegex(workflow, r"actions/checkout@[0-9a-f]{40}")
        self.assertIn("changelog.py", workflow)
        self.assertIn("extract", workflow)
        self.assertNotIn("generate_release_notes: true", workflow)
        self.assertIn("CHANGELOG.md", workflow)

        missing = changelog.extract_for_release(changelog_text, "0.0.1")
        self.assertFalse(missing["ok"])

        extracted = changelog.extract_for_release(changelog_text, "v" + ui.APP_VERSION)
        self.assertTrue(extracted["ok"])
        self.assertEqual(extracted["body"].strip(), body.strip())

    def test_changelog_is_shipped_with_the_app(self):
        self.assertTrue((ROOT / "CHANGELOG.md").is_file())
        installer = (ROOT / "install-desktop.sh").read_text(encoding="utf-8")
        self.assertIn("CHANGELOG.md", installer)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("## Update notifications", readme)
        self.assertIn("Copyright (C) 2026 jameslapc", readme)


class TestBrowserUpdates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pytest = __import__("pytest")
        cls.sync_api = pytest.importorskip("playwright.sync_api")
        import socket
        import subprocess

        cls.home = tempfile.mkdtemp(prefix="scc-update-home-")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        env = dict(os.environ, HOME=cls.home, XDG_CONFIG_HOME=str(Path(cls.home) / ".config"))
        cls.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "suncomm_ui.py"), "--demo", "--port", str(cls.port)],
            cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        cls.base = f"http://127.0.0.1:{cls.port}"
        import urllib.request
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(cls.base + "/api/status", timeout=2) as r:
                    json.loads(r.read())
                    break
            except Exception:
                if cls.proc.poll() is not None:
                    raise RuntimeError("demo server exited")
                time.sleep(0.2)
        else:
            raise RuntimeError("demo server did not start")
        cls.pw = cls.sync_api.sync_playwright().start()
        try:
            cls.browser = cls.pw.chromium.launch(headless=True)
        except Exception:
            cls.browser = cls.pw.chromium.launch(headless=True, channel="chrome")

    @classmethod
    def tearDownClass(cls):
        try:
            cls.browser.close()
        finally:
            cls.pw.stop()
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except Exception:
                cls.proc.kill()

    def setUp(self):
        import urllib.request
        req = urllib.request.Request(
            self.base + "/api/updates/settings",
            data=json.dumps({"reset_prompts": True, "check_enabled": True, "include_prereleases": False}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=5).read()
        self.ctx = self.browser.new_context(viewport={"width": 1400, "height": 1000})
        self.page = self.ctx.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))

    def tearDown(self):
        self.ctx.close()

    def open_app(self):
        self.page.goto(self.base + "/#overview")
        self.page.wait_for_selector("#updateBanner", timeout=15000)

    def test_demo_banner_and_buttons(self):
        self.open_app()
        text = self.page.locator("#updateBanner").inner_text()
        self.assertIn("is out. You have", text)
        self.assertTrue(self.page.locator("#updateDownload").is_visible())
        self.assertTrue(self.page.locator("#updateWhatsNew").is_visible())
        self.assertTrue(self.page.locator("#updateRemind").is_visible())
        self.assertTrue(self.page.locator("#updateSkip").is_visible())
        self.page.locator("#updateRemind").focus()
        self.assertEqual(self.page.evaluate("() => document.activeElement && document.activeElement.id"), "updateRemind")
        self.page.click("#updateRemind")
        self.page.wait_for_selector("#updateBanner", state="hidden", timeout=5000)
        self.assertEqual(self.errors, [])

    def test_skip_this_version_hides_banner(self):
        self.open_app()
        self.page.click("#updateSkip")
        self.page.wait_for_selector("#updateBanner", state="hidden", timeout=5000)

    def test_whats_new_panel_lists_versions_newest_first(self):
        self.open_app()
        self.page.click("#updateWhatsNew")
        self.page.wait_for_selector("#whatsNewPanel [data-version]", timeout=8000)
        headings = self.page.eval_on_selector_all(
            "#whatsNewPanel [data-version]",
            "els => els.map(e => e.getAttribute('data-version'))",
        )
        self.assertGreaterEqual(len(headings), 2)
        parsed = [tuple(int(p) for p in h.split(".")) for h in headings]
        self.assertEqual(parsed, sorted(parsed, reverse=True))
        html = self.page.locator("#whatsNewPanel").inner_html()
        self.assertNotIn("<script>", html.lower())
        self.page.keyboard.press("Escape")
        self.page.wait_for_selector("#whatsNewPanel", state="hidden", timeout=5000)

    def test_settings_check_now_and_about_changelog(self):
        self.page.goto(self.base + "/#connection")
        self.page.wait_for_selector("#updateSettings", timeout=15000)
        self.assertTrue(self.page.locator("#updateAuto").is_checked())
        self.assertFalse(self.page.locator("#updatePrerelease").is_checked())
        note = self.page.locator("#updateSettings").inner_text()
        self.assertIn("latest version number", note.lower())
        self.page.click("#updateCheckNow")
        self.page.wait_for_function(
            """() => {
              const el = document.querySelector('#updateCheckResult');
              const t = (el && el.textContent || '').trim();
              return t && t !== 'Checking…';
            }""",
            timeout=8000,
        )
        result = self.page.locator("#updateCheckResult").inner_text()
        self.assertTrue(
            "up to date" in result.lower() or "available" in result.lower() or "couldn't check" in result.lower(),
            result,
        )
        self.page.click("#whatsNewThisVersion")
        self.page.wait_for_selector("#whatsNewPanel [data-version]", timeout=8000)
        panel = self.page.locator("#whatsNewPanel").inner_text()
        self.assertIn(ui.APP_VERSION, panel)
        badge = self.page.locator("#nav a[data-view='connection'] .update-dot")
        self.assertGreater(badge.count(), 0)
        self.assertEqual(self.errors, [])

    def test_light_theme_banner_still_readable(self):
        self.open_app()
        self.page.click("#themeToggle")
        self.page.wait_for_timeout(300)
        theme = self.page.evaluate("() => document.documentElement.getAttribute('data-ui-theme')")
        self.assertEqual(theme, "light")
        self.assertTrue(self.page.locator("#updateBanner").is_visible())
        color = self.page.evaluate(
            """() => {
              const el = document.querySelector('#updateBanner');
              const s = getComputedStyle(el);
              return { color: s.color, bg: s.backgroundColor };
            }"""
        )
        self.assertTrue(color["color"])
        self.assertTrue(color["bg"])


if __name__ == "__main__":
    unittest.main()
