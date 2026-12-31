"""Line-mode input and cancellation without a real user's terminal."""
from __future__ import annotations

import asyncio
import getpass
import io
import os
import signal
import sys
import unittest
import warnings
from contextlib import redirect_stdout
from unittest.mock import patch

from src.cli.prompts import Choice, PlainPrompt, Separator


class PlainMenuTests(unittest.TestCase):
    def test_filter_reset_default_and_invalid_numbers(self):
        choices = ["Alpha", Separator(), {"name": "Beta", "value": 0}, Choice("Locked", disabled="Locked")]
        with redirect_stdout(io.StringIO()), patch("builtins.input", side_effect=[
            "0", "3", "1,2", "/missing", "", "1", "/", "/a", "",
        ]):
            self.assertEqual(PlainPrompt("select", "Pick", iter(choices), default=0).ask(), 0)

    def test_filter_preserves_hidden_checks_and_original_values(self):
        job = {"url": "example"}
        choices = [Choice("One", value=job, checked=True), "Two", Choice("Three", checked=True, disabled=True)]
        with redirect_stdout(io.StringIO()) as output, patch("builtins.input", side_effect=["/two", "1,1"]):
            self.assertEqual(PlainPrompt("checkbox", "Pick", choices).ask(), [job, "Two"])
        self.assertIn("1 checked outside", output.getvalue())

    def test_clear_only_applies_to_text_and_no_visible_password_fallback(self):
        with redirect_stdout(io.StringIO()) as output:
            with patch("builtins.input", return_value="/clear"):
                self.assertEqual(PlainPrompt("text", "Value", default="saved").ask(), "")
            with patch("getpass.getpass", return_value="/clear"):
                self.assertEqual(PlainPrompt("password", "Key", default="secret").ask(), "/clear")
            with patch("getpass.getpass", side_effect=lambda _: warnings.warn("unsafe", getpass.GetPassWarning)):
                self.assertIsNone(PlainPrompt("password", "Key").ask())
        self.assertIn("Hidden input is unavailable", output.getvalue())
        self.assertNotIn("secret", output.getvalue())


class PlainInputTests(unittest.IsolatedAsyncioTestCase):
    async def test_password_refuses_redirected_input_without_consuming_it(self):
        with patch("sys.stdin", io.StringIO("next\n")), redirect_stdout(io.StringIO()):
            self.assertIsNone(await PlainPrompt("password", "Secret").ask_async())
            self.assertEqual(await PlainPrompt("text", "Value").ask_async(), "next")
            self.assertIsNone(await PlainPrompt("confirm", "Continue").ask_async())

    async def test_cancelled_reader_releases_pipe_and_keeps_following_lines_separate(self):
        reader, writer = os.pipe()
        self.addCleanup(os.close, writer)
        with os.fdopen(reader, encoding="utf-8") as stream, patch("sys.stdin", stream), redirect_stdout(io.StringIO()):
            prompt = PlainPrompt("text", "Value")
            task = asyncio.create_task(prompt.ask_async())
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            os.write(writer, "café\r\nsecond\n".encode())
            self.assertEqual(await asyncio.wait_for(prompt.ask_async(), 2), "café")
            self.assertEqual(await asyncio.wait_for(prompt.ask_async(), 2), "second")

    @unittest.skipUnless(os.name == "posix", "POSIX terminal echo")
    async def test_password_restores_echo_on_success_and_cancellation(self):
        import termios

        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        with os.fdopen(slave) as stream, patch("sys.stdin", stream), redirect_stdout(io.StringIO()) as output:
            original = termios.tcgetattr(slave)
            for cancel in (False, True):
                task = asyncio.create_task(PlainPrompt("password", "Secret").ask_async())
                await asyncio.sleep(0)
                self.assertFalse(termios.tcgetattr(slave)[3] & termios.ECHO)
                if cancel:
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                else:
                    os.write(master, b"/clear\n")
                    self.assertEqual(await asyncio.wait_for(task, 2), "/clear")
                self.assertEqual(termios.tcgetattr(slave), original)
            self.assertNotIn("/clear", output.getvalue())

    @unittest.skipUnless(os.name == "posix", "POSIX SIGINT")
    async def test_sigint_exits_with_unfinished_pipe_input(self):
        script = """
import asyncio
from src.cli.prompts import text
try:
    asyncio.run(text('Value').ask_async())
except KeyboardInterrupt:
    raise SystemExit(130)
"""
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", script, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        )
        try:
            assert proc.stdout and proc.stdin
            await asyncio.wait_for(proc.stdout.readuntil(b"> "), 5)
            proc.stdin.write(b"unfinished")
            await proc.stdin.drain()
            proc.send_signal(signal.SIGINT)
            self.assertEqual(await asyncio.wait_for(proc.wait(), 3), 130)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
