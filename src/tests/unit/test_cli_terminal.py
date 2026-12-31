"""Offline keyboard/layout checks; never contact providers or licensing servers."""
from __future__ import annotations

import asyncio
import io
import unittest
from dataclasses import fields
from unittest.mock import patch

from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.vt100 import Vt100_Output
from rich.console import Console

from src.cli import prompts
from src.cli.flows.settings import SETTINGS_METADATA, setting_value
from src.cli.settings import CliSettings
from src.cli.terminal import Table, make_download_progress, print_banner, print_error, print_screen

SIZES = [(32, 8), (40, 12), (60, 18), (80, 24), (120, 40)]


class TerminalLayoutTests(unittest.TestCase):
    def test_every_configuration_key_is_discoverable(self):
        self.assertEqual({field.name for field in fields(CliSettings) if not field.name.startswith("_")}, set(SETTINGS_METADATA))
        settings = CliSettings(proxy="https://secret:password@example.com", proxy_auth="secret")
        self.assertNotIn("secret", setting_value(settings, "proxy"))
        self.assertNotIn("secret", setting_value(settings, "proxy_auth"))

    def test_sections_tables_and_progress_fit_terminal_widths(self):
        for width, height in SIZES:
            with self.subTest(width=width, height=height):
                output = io.StringIO()
                console = Console(file=output, width=width, height=height, color_system=None)
                print_banner(console, "valid")
                print_screen(console, "Queue")
                table = Table(title="Queue")
                for name in ("Title", "Status", "Progress", "URL"):
                    table.add_column(name)
                table.add_row("A long media title for responsive layout", "Paused", "4 / 12 segments", "https://example.com/video")
                console.print(table)
                print_error(console, "Failed", "A literal [filename] could not be opened.")
                progress = make_download_progress(console)
                progress.add_task("Download", completed=4, total=12, unit="segments")
                console.print(progress.get_renderable())
                rendered = output.getvalue()
                self.assertIn("Paused", rendered)
                self.assertIn("4 / 12 segments", rendered)
                self.assertIn("[filename]", rendered)
                self.assertTrue(all(len(line) <= width for line in rendered.splitlines()), rendered)

    def test_plain_menu_filter_disabled_choices_and_validation(self):
        choices = [prompts.Choice("Locked", value="locked", disabled="Premium"),
                   prompts.Choice("Output folder", value="path", description="output_path")]
        with patch("builtins.input", side_effect=["1", "/output_path", "1"]):
            self.assertEqual(prompts.PlainPrompt("select", "Settings", choices).ask(), "path")
        with patch("builtins.input", return_value="b"):
            self.assertIsNone(prompts.PlainPrompt("select", "Settings", choices).ask())
        with patch("builtins.input", side_effect=["invalid", "12"]):
            prompt = prompts.PlainPrompt("text", "Limit", validate=lambda v: True if v.isdigit() else "Use a number")
            self.assertEqual(prompt.ask(), "12")


class KeyboardTests(unittest.IsolatedAsyncioTestCase):
    async def run_prompt(self, keys, *, kind="select", size=(80, 24), choices=None, searchable=False, resize=None, accept="\r"):
        stream = io.StringIO()
        dimensions = [size]
        output = Vt100_Output(stream, lambda: Size(rows=dimensions[0][1], columns=dimensions[0][0]), term="xterm")
        with create_pipe_input() as keyboard, create_app_session(input=keyboard, output=output):
            with patch("src.cli.prompts.plain_mode", return_value=False):
                prompt = getattr(prompts, kind)("Settings", choices=choices or [
                    prompts.Separator("Video"),
                    prompts.Choice("Locked", value="locked", disabled="Premium"),
                    *[prompts.Choice(f"Option {i}", value=i, description=f"Context for setting {i}") for i in range(40)],
                ], searchable=searchable)
            # A busy event loop can resume a timed sleep before the redraw.
            rendered = asyncio.Event()
            prompt.application.after_render += lambda app: rendered.set()
            task = asyncio.create_task(prompt.ask_async())
            await asyncio.wait_for(rendered.wait(), timeout=3)
            if resize:
                rendered.clear()
                dimensions[0] = resize
                prompt.application._on_resize()
                await asyncio.wait_for(rendered.wait(), timeout=3)
            if keys.endswith("\r"):
                rendered.clear()
                keyboard.send_text(keys[:-1])
                await asyncio.wait_for(rendered.wait(), timeout=3)
                screen = prompt.application.renderer._last_screen
                snapshot = "\n".join("".join(char.char for _, char in sorted(row.items()))
                                     for _, row in sorted(screen.data_buffer.items()))
                keyboard.send_text(accept)
            else:
                snapshot = ""
                keyboard.send_text(keys)
            result = await asyncio.wait_for(task, timeout=3)
        return result, snapshot

    async def test_footer_counts_selectable_rows_and_wraps_words(self):
        _, rendered = await self.run_prompt("\x1b[H\r", size=(32, 8))
        self.assertIn("1/40", rendered)
        choices = [prompts.Choice("Resume", description="Resume saved jobs or remove their partial files")]
        _, rendered = await self.run_prompt("\x1b[H\r", size=(32, 8), choices=choices)
        self.assertIn("their partial files", rendered)

    async def test_keyboard_navigation_scrolls_at_multiple_sizes(self):
        for size in SIZES:
            with self.subTest(size=size):
                result, rendered = await self.run_prompt("\x1b[B" * 30 + "\r", size=size)
                self.assertEqual(result, 30)
                self.assertIn("Context for setting 30", rendered)
                self.assertNotIn("Window too small", rendered)
                self.assertLessEqual(len(rendered.splitlines()), size[1])
                self.assertTrue(all(len(line) <= size[0] for line in rendered.splitlines()))

    async def test_search_matches_configuration_keys_and_prevents_empty_accept(self):
        choices = [prompts.Choice("Output folder", value="path", description="Video / output_path"),
                   prompts.Choice("Quality", value="quality", description="Preferred quality")]
        result, _ = await self.run_prompt("output_path\r", choices=choices, searchable=True)
        self.assertEqual(result, "path")
        result, rendered = await self.run_prompt("missing\r\x15quality\r", choices=choices, searchable=True)
        self.assertEqual(result, "quality")
        self.assertNotIn("Exception", rendered)

    async def test_escape_and_resize(self):
        result, _ = await self.run_prompt("\x1b", size=(40, 12))
        self.assertIsNone(result)
        result, _ = await self.run_prompt("\t\r", size=(120, 40), resize=(32, 8))
        self.assertEqual(result, 1)

    async def test_page_keys_clamp_and_home_end_skip_unavailable_rows(self):
        for keys, expected in (("\x1b[5~", 0), ("\x1b[F\x1b[6~", 39), ("\x1b[F\x1b[H", 0)):
            result, _ = await self.run_prompt(keys + "\r", size=(32, 8))
            self.assertEqual(result, expected)

    async def test_details_scroll_to_the_end_and_restore_focus(self):
        choices = ["First", prompts.Choice("Second", description="Details\n" * 10 + "Last line")]
        result, rendered = await self.run_prompt("\t\x1bOP\x1b[F\r", size=(32, 8), choices=choices, accept="\r\r")
        self.assertIn("Last line", rendered)
        self.assertEqual(result, "Second")
        result, _ = await self.run_prompt("\t\x1bOP\x1b\r", choices=choices)
        self.assertEqual(result, "Second")

    async def test_checkbox_filter_and_bulk_keys(self):
        choices = [prompts.Choice("One", value={"id": 1}, checked=True), "Two", prompts.Choice("Locked", disabled=True)]
        result, _ = await self.run_prompt("two \r", kind="checkbox", choices=choices, searchable=True)
        self.assertEqual(result, [{"id": 1}, "Two"])
        result, _ = await self.run_prompt("ai\r", kind="checkbox", choices=choices)
        self.assertEqual(result, [])

    async def test_cancel_keys_eof_and_hidden_input(self):
        for kind in ("checkbox", "select", "text", "confirm", "password"):
            keys = ["\x1b", "\x03", "\x04", "\x11", None]
            if kind == "password":
                keys.append("new-secret\r")
            for key in keys:
                with self.subTest(kind=kind, key=key):
                    stream = io.StringIO()
                    output = Vt100_Output(stream, lambda: Size(rows=12, columns=40), term="xterm")
                    with create_pipe_input() as keyboard, create_app_session(input=keyboard, output=output):
                        with patch("src.cli.prompts.plain_mode", return_value=False):
                            kwargs = {"choices": ["First"]} if kind in {"checkbox", "select"} else {}
                            if kind == "password":
                                kwargs["default"] = "old-secret"
                            prompt = getattr(prompts, kind)("Choose", **kwargs)
                        task = asyncio.create_task(prompt.ask_async())
                        await asyncio.sleep(0.02)
                        if key is None:
                            keyboard.close()
                        elif key == "new-secret\r":
                            keyboard.send_text(key[:-1])
                            await asyncio.sleep(0.06)
                            self.assertIn("**********", stream.getvalue())
                            self.assertNotIn("secret", stream.getvalue())
                            keyboard.send_text("\r")
                        else:
                            keyboard.send_text(key)
                        result = await asyncio.wait_for(task, 3)
                        self.assertEqual(result, "new-secret" if key == "new-secret\r" else None)
                        self.assertNotIn("secret", stream.getvalue())


if __name__ == "__main__":
    unittest.main()
