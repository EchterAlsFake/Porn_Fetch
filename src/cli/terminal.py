"""Shared Questionary styling and Rich rendering helpers."""
from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from time import monotonic

import questionary
from rich.console import Console, Group
from rich.table import Table as RichTable
from rich.text import Text
from rich.theme import Theme

from src.shared.error_reporting import strip_control_characters
from src.shared.version import __version__

from .terminal_progress import DownloadSpeedColumn as DownloadSpeedColumn
from .terminal_progress import SmartUnitsColumn as SmartUnitsColumn
from .terminal_progress import make_download_progress as make_download_progress

# Cyan indicates interaction; pink is reserved for the application wordmark.
WIZARD_STYLE = questionary.Style([
    ("", "bg:#101820 fg:#e5edf5"),
    ("qmark", "fg:#00e5ff bold"),
    ("question", "bold"),
    ("answer", "fg:#00e5ff bold"),
    ("pointer", "fg:#00e5ff bold"),
    ("highlighted", "bg:#00e5ff fg:#101820 bold"),
    ("selected", "fg:#00e5ff"),
    ("separator", "fg:#aab4c0"),
    ("instruction", "fg:#aab4c0"),
    ("text", ""),
    ("disabled", "fg:#858585 italic"),
])


def plain_mode() -> bool:
    """Use line input and plain output together on limited terminals."""
    return (os.environ.get("PORNFETCH_PLAIN", "").strip().lower() in {"1", "true", "yes"}
            or os.environ.get("TERM") == "dumb"
            or not all(stream and stream.isatty() for stream in (sys.stdin, sys.stdout)))


def terminal_console(**kwargs) -> Console:
    """Respect standard color preferences and offer a line-oriented mode."""
    kwargs.setdefault("theme", Theme({"progress.description": "cyan", "progress.percentage": "cyan"}))
    if plain_mode():
        kwargs.update(color_system=None, force_terminal=False)
    return TerminalConsole(**kwargs)


class _PlainStatus:
    """A line-oriented status that accepts the same countdown updates as Rich."""

    def __init__(self, console: Console):
        self.console = console
        self.next_update = 0.0

    def update(self, status) -> None:
        now = monotonic()
        if now >= self.next_update:
            self.console.print(status)
            self.next_update = now + 5


class TerminalConsole(Console):
    """Loading feedback also remains visible in the line-oriented interface."""

    def status(self, status, **kwargs):
        if self.is_terminal:
            return super().status(status, **kwargs)

        @contextmanager
        def plain_status():
            self.print(status)
            yield _PlainStatus(self)

        return plain_status()


def literal(value: str | Text, *, style: str = "") -> Text:
    """Render untrusted text without interpreting markup or terminal escapes."""
    if isinstance(value, str):
        return Text(strip_control_characters(value, "�"), style=style)
    clean = strip_control_characters(value.plain, "�")
    if clean == value.plain:
        return value
    # One replacement per character keeps the caller's style spans aligned.
    result = value.copy()
    result.plain = clean
    return result


class Panel(Group):
    """A borderless section. Pass styled Text for intentional formatting."""

    def __init__(self, renderable, *, title=None, subtitle=None):
        parts = []
        if title:
            parts.append(literal(title, style="bold cyan"))
        parts.append(literal(renderable) if isinstance(renderable, (str, Text)) else renderable)
        if subtitle:
            parts.append(literal(subtitle, style="dim"))
        super().__init__(*parts)


class Table(RichTable):
    """Quiet tables on desktop and labeled records when columns would be cramped."""

    MIN_TABLE_WIDTH = 64

    def __init__(self, *args, title=None, **kwargs):
        kwargs.update(box=None, header_style="bold cyan", title_style="bold")
        kwargs.setdefault("padding", (0, 1))
        super().__init__(*args, title=literal(title) if title else None, **kwargs)

    def add_row(self, *renderables, **kwargs):
        # Raw cell strings are frequently filenames, URLs or provider metadata.
        cells = (literal(value) if isinstance(value, (str, Text)) else value for value in renderables)
        super().add_row(*cells, **kwargs)

    def __rich_console__(self, console, options):
        if options.max_width >= self.MIN_TABLE_WIDTH or len(self.columns) <= 1:
            yield from super().__rich_console__(console, options)
            return
        if self.title:
            yield self.title
        labels = [str(column.header) for column in self.columns]
        indexed = labels[0] in {"#", "Index"}
        rows = zip(*(column.cells for column in self.columns))
        for index, row in enumerate(rows, 1):
            if not self.show_header:
                for offset in range(0, len(row), 2):
                    yield Text(" ").join(row[offset:offset + 2])
                continue
            number = str(row[0]) if indexed else str(index)
            yield Text(f"{number}.", style="cyan")
            start = int(indexed)
            for label, value in zip(labels[start:], row[start:]):
                yield Text.assemble((f"{label}: ", "bold"), value)


def print_banner(console: Console, license_state: str | None = None) -> None:
    """Compact header that wraps naturally without a decorative frame."""
    banner = Text("PORN FETCH", style="bold #ff2a85")
    banner.append(f"  v{__version__}", style="dim")
    if license_state:
        state = license_state.replace("_", " ").title()
        separator = "\n" if console.width < 42 else "  |  "
        if license_state.lower() in {"valid", "active"}:
            banner.append(separator + "Premium: Active", style="green")
        else:
            banner.append(f"{separator}License: {state}", style="yellow" if license_state in {
                "offline_grace", "emergency_access"
            } else "dim")
    console.print(banner)


def print_screen(console: Console, *path: str) -> None:
    trail = Text("Home", style="dim")
    for part in path:
        trail.append(" / ", style="dim")
        trail.append(part, style="bold cyan")
    console.print()
    console.print(trail)


def print_error(console: Console, title: str, message: str) -> None:
    console.print(literal(f"Error: {title}", style="bold red"))
    console.print(literal(message))


def print_success(console: Console, title: str, message: str | Text) -> None:
    console.print(literal(f"Success: {title}", style="bold green"))
    console.print(literal(message))


def print_queue_summary(console: Console, title: str, *, completed: int, failed: int, total: int) -> None:
    summary = Text.assemble(
        ("Completed: ", "bold green"), f"{completed}\n",
        ("Failed: ", "bold red"), f"{failed}\n",
        ("Total processed: ", "bold cyan"), str(total),
    )
    console.print(Panel(summary, title=title))
