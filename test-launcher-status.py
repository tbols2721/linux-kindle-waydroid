"""Offline preflight tests for the launcher; never open a real Android session."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parent


class LauncherStatus(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.runtime = self.root / 'runtime'
        self.runtime.mkdir()
        self.launcher = self.root / 'launch-kindle-android.sh'
        shutil.copyfile(SOURCE / self.launcher.name, self.launcher)
        # The launcher uses an absolute Python path. Substitute a harmless viewer
        # to prove whether the geometry step was reached, then stop immediately.
        (self.root / 'kindle-android-viewer.py').write_text(
            'import os, pathlib, sys\n'
            'assert sys.argv[1:] == ["--output-geometry"]\n'
            'pathlib.Path(os.environ["GEOMETRY_MARKER"]).touch()\n'
            'sys.exit(78)\n'
        )
        self.marker = self.root / 'geometry-called'
        self.calls = self.root / 'calls'
        self.stub('waydroid', """#!/bin/sh
printf '%s\\n' "$*" >> "$CALL_LOG"
[ "$*" = status ] || exit 99
case "$STATUS_MODE" in
    error) echo 'mock status failure' >&2; exit 7 ;;
    running) printf 'Session: RUNNING\\n' ;;
    stopped) printf 'Session: STOPPED\\n' ;;
    timeout) sleep 4; printf 'Session: STOPPED\\n' ;;
    *) exit 99 ;;
esac
""")
        # If the synthetic geometry guard regresses, still forbid real effects.
        for name in ('Xtigervnc', 'weston', 'xdotool', 'xauth', 'mcookie', 'sudo', 'adb'):
            self.stub(name, '#!/bin/sh\nexit 99\n')

    def stub(self, name, script):
        path = self.bin / name
        path.write_text(script)
        path.chmod(0o700)

    def launch(self, status, *args):
        env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ['PATH'],
                   XDG_RUNTIME_DIR=str(self.runtime), STATUS_MODE=status,
                   CALL_LOG=str(self.calls), GEOMETRY_MARKER=str(self.marker))
        result = subprocess.run(['bash', str(self.launcher), *args], env=env,
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(self.calls.read_text().splitlines(), ['status'])
        return result

    def test_failed_status_stops_before_geometry(self):
        result = self.launch('error')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('Could not check Waydroid status', result.stderr)
        self.assertFalse(self.marker.exists())

    def test_status_timeout_stops_before_geometry(self):
        result = self.launch('timeout', '--setup')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('Could not check Waydroid status', result.stderr)
        self.assertFalse(self.marker.exists())

    def test_existing_session_still_blocks(self):
        result = self.launch('running')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('Close the other Waydroid session', result.stderr)
        self.assertFalse(self.marker.exists())

    def test_stopped_session_reaches_geometry_only(self):
        result = self.launch('stopped', '--reopen')
        self.assertEqual(result.returncode, 78, result.stderr)
        self.assertTrue(self.marker.exists())


if __name__ == '__main__':
    unittest.main()
