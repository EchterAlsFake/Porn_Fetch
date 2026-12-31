"""The builder's GUI startup check must not consume the user's first-use state."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class BuildSmokeIsolationTests(unittest.TestCase):
    def test_test_environment_uses_disposable_settings_and_a_separate_restart_cache(self):
        script = """
import os
from pathlib import Path
from PySide6.QtCore import QSettings
from src.backend.config import TEMP_DIRECTORY, app_settings
settings = app_settings._settings
assert settings.format() == QSettings.IniFormat
assert not settings.contains("Diagnostics/sentinel")
settings.setValue("Diagnostics/sentinel", True)
settings.sync()
assert settings.status() == QSettings.NoError
test_cache = Path(os.environ["XDG_CACHE_HOME"]).resolve() / "PornFetch-tests"
assert TEMP_DIRECTORY == test_cache
print(settings.fileName())
"""
        with tempfile.TemporaryDirectory() as directory:
            env = {**os.environ, "PORN_FETCH_TEST_ENV": "1", "XDG_CACHE_HOME": directory}
            for _ in range(2):
                result = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[3],
                                        env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(Path(result.stdout.strip()).exists(), "Test preferences survived process exit")

    def test_gui_smoke_accepts_the_embedded_update_root_without_a_loose_file(self):
        root = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory() as directory:
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(root)}
            # The desktop deployment ships the Qt bundle, not the CLI source tree.
            command = """
import sys
from pathlib import Path
sys.argv = ["main.py", "--smoke-test"]
from src.shared import release
release.ROOT_FILE = Path.cwd() / "absent" / "update_root.json"
from src.backend.packaging_smoke import run_isolated_smoke
raise SystemExit(run_isolated_smoke())
"""
            result = subprocess.run([sys.executable, "-c", command], cwd=directory, env=env,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("GUI smoke test passed", result.stdout)

    def test_early_qt_exit_fails_and_releases_only_smoke_state(self):
        root = Path(__file__).resolve().parents[3]
        command = """
import logging, os, sys
from pathlib import Path
from PySide6.QtCore import QSettings, QTimer

code = int(sys.argv[1])
sys.argv = ["main.py", "--smoke-test", *sys.argv[2:]]
from src.backend import application_startup as startup
from src.backend.packaging_smoke import run_isolated_smoke

caller_log = logging.FileHandler("caller.log")
logging.getLogger("caller").addHandler(caller_log)
default_format = QSettings.defaultFormat()
keys = ("PORN_FETCH_TEST_ENV", "PORN_FETCH_LOG_DIR", "XDG_DATA_HOME", "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME", "XDG_STATE_HOME", "QT_QUICK_BACKEND", "QML_DISK_CACHE_PATH",
        "QML_DISABLE_DISK_CACHE", "QT_WAYLAND_DISABLED_INTERFACES")
before = {key: os.environ.get(key) for key in keys}
vault_paths = []
def audit(event, args):
    if event == "open" and isinstance(args[0], str) and args[0].endswith(".vault"):
        vault_paths.append(Path(args[0]).resolve())
sys.addaudithook(audit)

run_loop = startup._run_smoke_loop
def exit_early(app):
    from src.backend.config import TEMP_DIRECTORY, app_settings
    workspace = TEMP_DIRECTORY.resolve().parent
    assert Path(os.environ["PORN_FETCH_LOG_DIR"]) == workspace / "logs"
    assert Path(app_settings._settings.fileName()).resolve().parent == workspace
    assert vault_paths and all(p.parent == workspace / "account-sessions" for p in vault_paths)
    QTimer.singleShot(0, lambda: app.exit(code))
    run_loop(app)
startup._run_smoke_loop = exit_early

try:
    raise SystemExit(run_isolated_smoke())
finally:
    from src.backend.config import TEMP_DIRECTORY
    assert not TEMP_DIRECTORY.parent.exists()
    assert {key: os.environ.get(key) for key in keys} == before
    assert QSettings.defaultFormat() == default_format
    assert caller_log.stream is not None and not caller_log.stream.closed
    caller_log.close()
    print("Cleanup verified")
"""
        for code, flags in ((17, []), (0, ["--android"])):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as directory:
                env = dict(os.environ, HOME=directory, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(root),
                           PORN_FETCH_TEST_ENV="1", PORN_FETCH_LOG_DIR=directory, XDG_DATA_HOME=directory,
                           XDG_CONFIG_HOME=directory, XDG_CACHE_HOME=directory, XDG_STATE_HOME=directory)
                env.pop("QT_QUICK_BACKEND", None)
                result = subprocess.run([sys.executable, "-c", command, str(code), *flags], cwd=directory,
                                        env=env, capture_output=True, text=True, timeout=30)
                self.assertIn("Cleanup verified", result.stdout, result.stderr)
                self.assertNotIn("GUI smoke test passed", result.stdout)
                if code:
                    self.assertEqual(result.returncode, code, result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("exited before the startup timer completed", result.stderr)

    def test_desktop_and_mobile_smoke_leave_real_settings_and_download_cache_untouched(self):
        root = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            settings = state / 'config/EchterAlsFake/Porn Fetch.conf'
            checkpoint = state / 'cache/PornFetch/states/download.json'
            settings.parent.mkdir(parents=True)
            checkpoint.parent.mkdir(parents=True)
            settings.write_text('[Onboarding]\nlicense_offer_seen=false\nukraine_message_seen=false\n')
            checkpoint.write_text('{"sentinel": "existing download"}')
            originals = {file: file.read_bytes() for file in (settings, checkpoint)}
            launch_directory = state / 'readonly'
            launch_directory.mkdir(mode=0o555)
            env = {**os.environ, 'QT_QPA_PLATFORM': 'offscreen', 'XDG_CONFIG_HOME': str(state / 'config'),
                   'XDG_CACHE_HOME': str(state / 'cache'), 'XDG_DATA_HOME': str(state / 'data'),
                   'PYTHONPATH': str(root), 'PORN_FETCH_LOG_DIR': str(state / 'logs')}
            direct = """
import os, sys
os.environ.pop('PORN_FETCH_TEST_ENV', None)
sys.argv = ['main.py', '--smoke-test']
from src.backend.application import main
from src.backend.config import app_settings
main()
assert not app_settings.license_offer_seen
assert not app_settings.license_accepted
assert not app_settings.setup_completed
"""
            commands = ([str(root / 'main.py'), '--smoke-test'],
                        [str(root / 'main.py'), '--smoke-test', '--android'], ['-c', direct])
            for command in commands:
                with self.subTest(command=command[:2]):
                    result = subprocess.run([sys.executable, *command],
                                            cwd=launch_directory, env=env, capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn('GUI smoke test passed', result.stdout)
                    for file, original in originals.items():
                        self.assertEqual(file.read_bytes(), original)
                    self.assertEqual(list((state / 'config').rglob('*.conf')), [settings])
                    self.assertEqual(list(launch_directory.iterdir()), [])
                    if command[0] != '-c':
                        self.assertFalse((state / 'logs').exists(), 'Smoke logs escaped their disposable directory')
