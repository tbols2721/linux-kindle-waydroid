"""Mock the session-manager boundary; never run a real Waydroid session."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("session_status", ROOT / "waydroid_session_status.py")
status = importlib.util.module_from_spec(spec)
spec.loader.exec_module(status)


class Reply(dict):
    signature = "ss"


class FakeBus:
    def __init__(self, reply=None, uid=0, owner=":1.10", new_owner=None,
                 failure=None):
        self.reply = Reply() if reply is None else reply
        self.uid = uid
        self.owner = owner
        self.new_owner = new_owner
        self.failure = failure
        self.calls = []
        self.owner_checks = 0

    def get_name_owner(self, service):
        self.calls.append(("owner", service))
        self.owner_checks += 1
        if self.failure == "owner":
            raise RuntimeError("private synthetic detail")
        return self.new_owner if self.owner_checks > 1 and self.new_owner else self.owner

    def get_unix_user(self, owner):
        self.calls.append(("uid", owner))
        return self.uid

    def call_blocking(self, *args, **kwargs):
        self.calls.append(("method", args, kwargs))
        if self.failure == "query":
            raise RuntimeError("private synthetic detail")
        return self.reply


class SessionStatus(unittest.TestCase):
    def test_empty_authenticated_existing_service(self):
        bus = FakeBus()
        self.assertEqual(status.session_state(bus), "EMPTY")
        self.assertEqual(bus.calls, [
            ("owner", status.SERVICE),
            ("uid", ":1.10"),
            ("method", (":1.10", status.PATH, status.INTERFACE, "GetSession", "", ()),
             {"timeout": 2.0}),
            ("owner", status.SERVICE),
        ])

    def test_all_existing_session_states_block(self):
        for key in ("RUNNING", "STOPPED", "UNKNOWN"):
            bus = FakeBus(Reply(state=key))
            self.assertEqual(status.session_state(bus), "PRESENT")
        self.assertEqual(status.session_state(FakeBus(Reply(other="value"))), "PRESENT")

    def test_unknown_or_malformed_is_not_empty(self):
        bad_signature = Reply()
        bad_signature.signature = "sv"
        for bus in (
            FakeBus(failure="owner"), FakeBus(failure="query"),
            FakeBus(owner="unexpected"), FakeBus(uid=1000),
            FakeBus(new_owner=":1.11"), FakeBus([]),
            FakeBus({}), FakeBus(bad_signature),
            FakeBus(Reply(state=12)),
        ):
            with self.subTest(bus=bus), self.assertRaises((ValueError, RuntimeError)):
                status.session_state(bus)

    def test_failure_diagnostic_does_not_echo_session_or_exception(self):
        fake = types.SimpleNamespace(SystemBus=lambda: FakeBus(failure="query"))
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.dict(sys.modules, {"dbus": fake}), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            self.assertEqual(status.main(), 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(stderr.getvalue(), "Could not establish Waydroid session status.\n")
        self.assertNotIn("private", stderr.getvalue())

    def test_success_main_only_emits_state(self):
        fake = types.SimpleNamespace(SystemBus=lambda: FakeBus(Reply(private="value")))
        stdout = io.StringIO()
        with patch.dict(sys.modules, {"dbus": fake}), contextlib.redirect_stdout(stdout):
            self.assertEqual(status.main(), 0)
        self.assertEqual(stdout.getvalue(), "PRESENT\n")


class LauncherStatus(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()
        self.launcher = self.root / "launch-kindle-android.sh"
        shutil.copyfile(ROOT / self.launcher.name, self.launcher)
        # Absolute Python paths execute these harmless substitutions in isolation.
        (self.root / "kindle-android-viewer.py").write_text(
            'import os, pathlib, sys\n'
            'assert sys.argv[1:] == ["--output-geometry"]\n'
            'pathlib.Path(os.environ["GEOMETRY_MARKER"]).touch()\n'
            'sys.exit(78)\n'
        )
        (self.root / "waydroid_session_status.py").write_text(
            'import os, sys, time\n'
            'mode=os.environ["STATUS_MODE"]\n'
            'if mode=="timeout": time.sleep(4)\n'
            'elif mode=="error": sys.exit(7)\n'
            'else: print({"empty":"EMPTY","present":"PRESENT","invalid":"STOPPED",'
            '"conflict":"EMPTY\\nPRESENT","blank":"","extra":"EMPTY extra"}[mode])\n'
        )
        self.marker = self.root / "geometry-called"
        self.calls = self.root / "unexpected-external-calls"
        for name in ("waydroid", "Xtigervnc", "weston", "xdotool", "xauth", "mcookie", "sudo", "adb"):
            p = self.bin / name
            p.write_text('#!/bin/sh\nprintf "%s\\n" "$0" >> "$CALL_LOG"\nexit 99\n')
            p.chmod(0o700)

    def launch(self, mode, *args):
        env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
                   XDG_RUNTIME_DIR=str(self.runtime), STATUS_MODE=mode,
                   CALL_LOG=str(self.calls), GEOMETRY_MARKER=str(self.marker))
        result = subprocess.run(["bash", str(self.launcher), *args], env=env,
                                text=True, capture_output=True, timeout=10)
        self.assertFalse(self.calls.exists(), "unexpected external operation")
        return result

    def test_error_timeout_and_malformed_stop_before_geometry(self):
        for mode in ("error", "timeout", "invalid", "conflict", "blank", "extra"):
            with self.subTest(mode=mode):
                result = self.launch(mode, "--setup")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("Could not check Waydroid status", result.stderr)
                self.assertFalse(self.marker.exists())

    def test_existing_session_stops_before_geometry(self):
        result = self.launch("present")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Close the other Waydroid session", result.stderr)
        self.assertFalse(self.marker.exists())

    def test_empty_session_reaches_geometry_only(self):
        result = self.launch("empty", "--reopen")
        self.assertEqual(result.returncode, 78, result.stderr)
        self.assertTrue(self.marker.exists())


if __name__ == "__main__":
    unittest.main()
