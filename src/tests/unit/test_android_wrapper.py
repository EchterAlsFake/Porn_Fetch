"""Unit tests for Android wrapper and lazy loading of optional dependencies."""
from __future__ import annotations

import http.cookiejar
import os
import sys
import unittest
from unittest.mock import patch


class TestAndroidWrapperAndLazyImports(unittest.TestCase):
    def test_shared_browser_reader_without_browser_cookie3(self) -> None:
        """Both frontends must work without the desktop-only dependency."""
        from src.shared.browser_cookies import read_browser_cookies

        with patch.dict(sys.modules, {"browser_cookie3": None}):
            jar = read_browser_cookies("pornhub", browser_name="chrome")
            self.assertIsInstance(jar, http.cookiejar.CookieJar)
            self.assertEqual(len(jar), 0)

    def test_import_entire_backend(self) -> None:
        """import_entire_backend should successfully load all backend modules."""
        import android_wrapper
        from src.shared import tor_transport

        # Importing application installs the GUI route for auxiliary requests.
        self.addCleanup(tor_transport.configure, tor_transport.active_settings())
        with patch.dict(os.environ, {"PORN_FETCH_TEST_ENV": "1"}):
            android_wrapper.import_entire_backend()

    def test_wrapper_main_success_headless(self) -> None:
        """android_wrapper.py should run with --test in headless mode and return 0."""
        import subprocess

        env = os.environ.copy()
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["PORN_FETCH_TEST_ENV"] = "1"
        cmd = [sys.executable, "android_wrapper.py", "--test", "--android"]
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}")
        self.assertIn("Backend imported successfully!", proc.stdout)
