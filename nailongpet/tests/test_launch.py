"""Launch-chain regression tests.

The Finder app used to duplicate Python discovery and never considered the
project virtualenv.  On machines whose default python3 lacked PyQt5 the app
failed before it could use the already prepared .venv.  Keep one launch path
and make the runtime bootstrap's wheel-version window explicit.
"""
import unittest
import subprocess
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from nailongpet import launch


REPO_ROOT = Path(__file__).resolve().parents[2]
APP_LAUNCHER = REPO_ROOT / "奶龙桌宠.app" / "Contents" / "MacOS" / "NailongPet"
MAC_LAUNCHER_SOURCE = REPO_ROOT / "nailongpet" / "desktop" / "macos_launcher.m"


class MacAppLauncherTests(unittest.TestCase):

    def test_app_calls_project_runtime_entrypoint(self):
        source = MAC_LAUNCHER_SOURCE.read_text(encoding="utf-8")
        self.assertIn('nailongpet/launch.py', source)
        self.assertIn('task.launchPath = python', source)
        self.assertNotIn('import PyQt5', source)

    def test_app_has_no_stale_absolute_project_path(self):
        source = MAC_LAUNCHER_SOURCE.read_text(encoding="utf-8")
        self.assertNotIn("/Users/wangjiazhiqiye", source)

    @unittest.skipUnless(sys.platform == "darwin", "macOS app bundle only")
    def test_bundle_executable_is_native(self):
        result = subprocess.run(
            ["file", str(APP_LAUNCHER)], text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Mach-O", result.stdout)


class ProjectPythonTests(unittest.TestCase):

    def test_project_python_prefers_local_venv(self):
        with mock.patch.object(launch, "HERE", Path("/tmp/nailong-project")), \
             mock.patch.object(Path, "is_file", return_value=True):
            self.assertEqual(
                launch._project_python(),
                Path("/tmp/nailong-project/.venv/bin/python"),
            )


class BootstrapRuntimeTests(unittest.TestCase):

    def test_bootstrap_accepts_versions_with_pyqt5_wheels(self):
        self.assertTrue(launch._wheel_python_supported((3, 9)))
        self.assertTrue(launch._wheel_python_supported((3, 13)))
        self.assertFalse(launch._wheel_python_supported((3, 8)))
        self.assertFalse(launch._wheel_python_supported((3, 14)))

    def test_missing_venv_is_created_then_dependencies_installed(self):
        with TemporaryDirectory(prefix="nailong-bootstrap-") as tmp:
            root = Path(tmp)
            requirements = root / "requirements.txt"
            requirements.write_text("PyQt5\n", encoding="utf-8")

            def fake_run(cmd, **_kwargs):
                if "venv" in cmd:
                    python = Path(cmd[-1]) / "bin" / "python"
                    python.parent.mkdir(parents=True)
                    python.touch()
                return SimpleNamespace(returncode=0)

            with mock.patch.object(launch, "HERE", root), \
                 mock.patch.object(launch, "REQUIREMENTS", requirements), \
                 mock.patch.object(launch, "_bootstrap_python_candidates",
                                   return_value=[Path("/usr/bin/python3")]), \
                 mock.patch.object(launch, "_python_version", return_value=(3, 9)), \
                 mock.patch.object(launch, "_dependencies_for",
                                   return_value=(True, [])), \
                 mock.patch.object(launch.subprocess, "run", side_effect=fake_run) as run, \
                 redirect_stdout(StringIO()):
                python = launch._bootstrap_project_runtime()

            self.assertEqual(python, root / ".venv" / "bin" / "python")
            self.assertEqual(run.call_count, 2)
            self.assertIn("venv", run.call_args_list[0].args[0])
            self.assertIn("pip", run.call_args_list[1].args[0])


if __name__ == "__main__":
    unittest.main()
