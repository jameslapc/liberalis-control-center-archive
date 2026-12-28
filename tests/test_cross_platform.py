# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 jameslapc
"""Cross-platform ping, Windows SSH guard, and demo HTTP serve checks."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import suncomm_ui as ui  # noqa: E402

_frozen_spec = __import__("importlib.util").util.spec_from_file_location(
    "frozen_entry", ROOT / "packaging" / "frozen_entry.py"
)
frozen_entry = __import__("importlib.util").util.module_from_spec(_frozen_spec)
assert _frozen_spec.loader is not None
_frozen_spec.loader.exec_module(frozen_entry)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def fetch_local(url: str, timeout: float = 2) -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


class TestPingHelpers(unittest.TestCase):
    def test_linux_ping_args(self):
        self.assertEqual(
            ui.ping_command("1.1.1.1", 4, "linux"),
            ["ping", "-c", "4", "-W", "2", "1.1.1.1"],
        )

    def test_macos_ping_args_use_millisecond_timeout(self):
        self.assertEqual(
            ui.ping_command("1.1.1.1", 4, "darwin"),
            ["ping", "-c", "4", "-W", "2000", "1.1.1.1"],
        )

    def test_windows_ping_args(self):
        self.assertEqual(
            ui.ping_command("1.1.1.1", 4, "win32"),
            ["ping", "-n", "4", "-w", "2000", "1.1.1.1"],
        )

    def test_parse_unix_ping_output(self):
        text = (
            "64 bytes from 1.1.1.1: icmp_seq=1 ttl=57 time=12.3 ms\n"
            "64 bytes from 1.1.1.1: icmp_seq=2 ttl=57 time=11.1 ms\n"
            "2 packets transmitted, 2 received, 0% packet loss\n"
        )
        samples, loss = ui.parse_ping_output(text, 2, "linux")
        self.assertEqual(samples, [12.3, 11.1])
        self.assertEqual(loss, 0.0)

    def test_parse_windows_ping_output(self):
        text = (
            "Reply from 1.1.1.1: bytes=32 time=14ms TTL=57\n"
            "Reply from 1.1.1.1: bytes=32 time=13ms TTL=57\n"
            "Packets: Sent = 2, Received = 2, Lost = 0 (0% loss),\n"
            "Approximate round trip times in milli-seconds:\n"
            "    Minimum = 13ms, Maximum = 14ms, Average = 13ms\n"
        )
        samples, loss = ui.parse_ping_output(text, 2, "win32")
        self.assertEqual(samples, [14.0, 13.0])
        self.assertEqual(loss, 0.0)


class TestWindowsPasswordSsh(unittest.TestCase):
    def test_password_ssh_refused_on_windows(self):
        inspector = ui.SshInspector("192.168.88.1", 22, "root", "dummy-password")
        with mock.patch.object(ui.sys, "platform", "win32"):
            result = inspector.run("echo hi")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["detail"], ui.WINDOWS_PASSWORD_SSH_MSG)
        self.assertIn("Password SSH is not supported on Windows yet", result["detail"])
        self.assertIn("SSH key auth", result["detail"])


class TestDemoAndCheck(unittest.TestCase):
    def test_frozen_entry_check_finds_static_page(self):
        rc = frozen_entry.main(["--check"])
        self.assertEqual(rc, 0)
        self.assertTrue((ROOT / "static" / "index.html").is_file())

    def test_demo_http_serves_app_page(self):
        home = tempfile.mkdtemp(prefix="scc-demo-home-")
        port = free_port()
        env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=str(Path(home) / ".config"))
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / "suncomm_ui.py"), "--demo", "--port", str(port)],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            deadline = time.time() + 15
            body = ""
            while time.time() < deadline:
                try:
                    body = fetch_local(f"http://127.0.0.1:{port}/")
                    break
                except Exception:
                    if proc.poll() is not None:
                        self.fail("demo server exited: " + (proc.stdout.read() if proc.stdout else ""))
                    time.sleep(0.2)
            if "Suncomm" not in body:
                leftover = proc.stdout.read() if proc.stdout and proc.poll() is not None else ""
                self.fail(f"demo page missing; body={body!r} server={leftover!r}")
            status = json.loads(fetch_local(f"http://127.0.0.1:{port}/api/status"))
            self.assertEqual(status.get("mode"), "demo")
            self.assertEqual(status.get("version"), ui.APP_VERSION)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()

    def test_frozen_entry_demo_http_serves_app_page(self):
        home = tempfile.mkdtemp(prefix="scc-frozen-home-")
        port = free_port()
        env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=str(Path(home) / ".config"))
        proc = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "packaging" / "frozen_entry.py"),
                "--browser",
                "--demo",
                "--port",
                str(port),
            ],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            deadline = time.time() + 15
            body = ""
            while time.time() < deadline:
                try:
                    body = fetch_local(f"http://127.0.0.1:{port}/")
                    break
                except Exception:
                    if proc.poll() is not None:
                        self.fail("frozen entry demo server exited: " + (proc.stdout.read() if proc.stdout else ""))
                    time.sleep(0.2)
            if "Suncomm" not in body:
                leftover = proc.stdout.read() if proc.stdout and proc.poll() is not None else ""
                self.fail(f"frozen demo page missing; body={body!r} server={leftover!r}")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


if __name__ == "__main__":
    unittest.main()
