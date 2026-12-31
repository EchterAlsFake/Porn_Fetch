"""Responsive Rich progress for transfers, queues and signed updates."""
from __future__ import annotations

from collections.abc import Callable

from rich.console import Console
from rich.progress import BarColumn, Progress, ProgressColumn, Task, TaskID, TimeRemainingColumn
from rich.table import Column
from rich.text import Text

from src.shared.download_progress import progress_percentage
from src.shared.error_reporting import strip_control_characters


def _bytes(value: float) -> str:
    for label in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or label == "TiB":
            break
        value /= 1024
    return f"{int(value)} B" if label == "B" else f"{value:.1f} {label}"


class SmartUnitsColumn(ProgressColumn):
    """Render the amount received even while discovery is still in progress."""

    def render(self, task: Task) -> Text:
        unit = task.fields.get("unit")
        if unit is None and not task.total and not task.completed:
            return Text("Preparing", style="dim")
        if unit == "remux":
            return Text("Remuxing", style="cyan")
        if unit == "percent" and task.completed >= 100:
            return Text("Saved", style="green")
        if unit == "bytes":
            amount = _bytes(task.completed)
            if task.total:
                amount += f" / {_bytes(task.total)}"
        else:
            amount = str(int(task.completed))
            if task.total:
                amount += f" / {int(task.total)}"
            amount += " segments" if unit == "segments" else " items"
        return Text(amount, style="cyan")


class DownloadSpeedColumn(ProgressColumn):
    def render(self, task: Task) -> Text:
        unit = task.fields.get("unit")
        if unit in {"remux", "percent"}:
            return Text("")
        speed = task.finished_speed or task.speed
        if unit == "bytes":
            return Text("? B/sec", style="dim") if speed is None else Text(f"{_bytes(speed)}/sec", style="green")
        label = "segments" if unit == "segments" else "items"
        if speed is None:
            return Text(f"? {label}/sec", style="dim")
        return Text(f"{speed:.1f} {label}/sec", style="green")


class _PercentageColumn(ProgressColumn):
    def render(self, task: Task) -> Text:
        # A transfer may reach the expected size before its output is validated.
        complete = task.fields.get("unit") in (None, "items", "percent") or task.fields.get("verified", False)
        percent = progress_percentage(task.completed, task.total, allow_complete=complete)
        return Text("" if percent is None else f"{percent:3}%", style="cyan")


class _DescriptionColumn(ProgressColumn):
    def __init__(self, width: int):
        super().__init__(table_column=Column(ratio=3, overflow="ellipsis", no_wrap=True))
        self.compact = width < 90

    def render(self, task: Task) -> Text:
        description = strip_control_characters(task.description, "�").replace("\n", " ").replace("\t", " ")
        action = task.fields.get("action")
        if action and not self.compact:
            description = f"{action} {description}"
        return Text(description, style="bold cyan" if task.fields.get("unit") == "items" else "")


def _columns(width: int) -> tuple[ProgressColumn, ...]:
    # Reserve the measured counts and speeds first. Split spare space between title and bar.
    columns: list[ProgressColumn] = [_DescriptionColumn(width)]
    if width >= 64:
        columns.append(BarColumn(
            bar_width=None, complete_style="cyan", finished_style="green", table_column=Column(ratio=2),
        ))
    if width >= 40:
        columns.append(_PercentageColumn())
    columns.append(SmartUnitsColumn(table_column=Column(no_wrap=True)))
    if width >= 90:
        columns.extend([DownloadSpeedColumn(), TimeRemainingColumn(compact=True)])
    return tuple(columns)


class TerminalProgress(Progress):
    """Keep the live tasks when the terminal is resized or a transfer changes phase."""

    def __init__(self, console: Console):
        self._output = console
        self._width = console.width
        super().__init__(*_columns(self._width), console=console, auto_refresh=console.is_terminal, expand=True)

    def make_tasks_table(self, tasks):
        width = self._output.width
        if self._width != width:
            self.columns = _columns(width)
            self._width = width
        return super().make_tasks_table(tasks)

    def callback(self, task_id: TaskID) -> Callable[[int, int, str], None]:
        task = next(item for item in self.tasks if item.id == task_id)

        def report(completed: int, total: int, unit: str = "items") -> None:
            known = total if total > 0 else None
            if unit == "percent":
                self.update(task_id, completed=completed, total=known, unit=unit)
            elif (task.fields.get("unit") != unit or completed < task.completed
                  or (known is None and task.total is not None)):
                # Rich treats total=None as "keep the old total" even in reset().
                if known is None:
                    task.total = None
                self.reset(task_id, completed=completed, total=known, **(task.fields | {"unit": unit}))
            else:
                self.update(task_id, completed=completed, total=known)

        return report


def make_download_progress(console: Console) -> TerminalProgress:
    return TerminalProgress(console)
