# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 jameslapc
"""Cross-platform ping, Windows SSH guard, and demo HTTP serve checks."""
from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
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


def fetch_local(port: int, path: str = "/", timeout: float = 2) -> tuple[int, str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
        resp = conn.getresponse()
        return resp.status, resp.read().decode("utf-8", errors="replace")
    finally:
        conn.close()


def start_demo_server(args: list[str], home: str) -> tuple[subprocess.Popen, list[str]]:
    env = dict(
        os.environ,
        HOME=home,
        XDG_CONFIG_HOME=str(Path(home) / ".config"),
        PYTHONUNBUFFERED="1",
        NO_PROXY="127.0.0.1,localhost",
        no_proxy="127.0.0.1,localhost",
    )
    proc = subprocess.Popen(
        args,
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    lines: list[str] = []

    def drain() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line)

    threading.Thread(target=drain, daemon=True).start()
    return proc, lines


def wait_for_demo_page(proc: subprocess.Popen, port: int, lines: list[str], timeout: float = 20) -> str:
    deadline = time.time() + timeout
    last_err = ""
    while time.time() < deadline:
        if proc.poll() is not None:
            raise AssertionError("demo server exited: " + "".join(lines))
        try:
            status, body = fetch_local(port, "/")
            if status == 200 and "Suncomm" in body:
                return body
            last_err = f"HTTP {status}: {body[:200]!r}"
        except Exception as exc:
            last_err = f"{exc.__class__.__name__}: {exc}"
        time.sleep(0.2)
    listening = False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            listening = True
    except OSError:
        listening = False
    raise AssertionError(
        f"demo page missing; listening={listening}; last={last_err}; server={''.join(lines)!r}"
    )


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
        proc, lines = start_demo_server(
            [sys.executable, str(ROOT / "suncomm_ui.py"), "--demo", "--port", str(port)],
            home,
        )
        try:
            body = wait_for_demo_page(proc, port, lines)
            self.assertIn("Suncomm", body)
            status_code, raw = fetch_local(port, "/api/status")
            self.assertEqual(status_code, 200)
            status = json.loads(raw)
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
        proc, lines = start_demo_server(
            [
                sys.executable,
                str(ROOT / "packaging" / "frozen_entry.py"),
                "--browser",
                "--demo",
                "--port",
                str(port),
            ],
            home,
        )
        try:
            body = wait_for_demo_page(proc, port, lines)
            self.assertIn("Suncomm", body)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


if __name__ == "__main__":
    unittest.main()
