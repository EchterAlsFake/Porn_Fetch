"""Terminal views for download history and statistics."""
from __future__ import annotations

from typing import Any

from rich.console import Console
from rich.text import Text

from .terminal import Panel, Table, terminal_console


def print_dashboard_stats(stats: dict[str, Any], console: Console | None = None) -> None:
    """Render a styled Rich dashboard table and overview panel for statistics."""
    out = console or terminal_console()
    enabled = stats.get("enabled", False)
    total = stats.get("total", 0)
    successful = stats.get("successful", 0)
    failed = stats.get("failed", 0)
    other = stats.get("other", 0)
    rate = stats.get("successRate", 0)
    size_mb = stats.get("totalSizeMb", 0.0)
    last_dt = stats.get("lastDownloaded", "")

    size_display = f"{size_mb / 1024:.2f} GiB" if size_mb >= 1024 else f"{size_mb:.1f} MiB"
    status_text = Text("Active", style="bold green") if enabled else Text("Disabled", style="dim yellow")

    grid = Table.grid(padding=(0, 3))
    grid.add_column(style="bold cyan")
    grid.add_column(style="bold")
    grid.add_column(style="bold cyan")
    grid.add_column(style="bold")

    grid.add_row("Tracking:", status_text, "Total tracked:", str(total))
    grid.add_row("Successful:", Text(str(successful), style="bold green"), "Success rate:", f"{rate}%" if successful + failed else "—")
    grid.add_row("Failed:", Text(str(failed), style="bold red"), "Recorded size:", size_display)
    grid.add_row("Other/pending:", Text(str(other), style="yellow"), "Last activity:", last_dt or Text("None", style="dim"))

    out.print(Panel(grid, title="PocketBase Download Statistics"))

    sources = stats.get("sources", [])
    if sources:
        table = Table(title="Download sources")
        table.add_column("Source", style="bold", min_width=18)
        table.add_column("Total", justify="right")
        table.add_column("Successful", justify="right", style="green")
        table.add_column("Failed", justify="right", style="red")
        table.add_column("Other", justify="right", style="yellow")

        for s in sources:
            table.add_row(
                s.get("name", "Unknown"),
                str(s.get("total", 0)),
                str(s.get("successful", 0)),
                str(s.get("failed", 0)),
                str(s.get("other", 0)),
            )
        out.print(table)


def print_failed_downloads(failed_records: list[dict[str, Any]], console: Console | None = None) -> None:
    """Render a table displaying failed downloads."""
    out = console or terminal_console()
    if not failed_records:
        out.print("[bold green] No failed downloads recorded in the database.[/]")
        return

    table = Table(
        title=f"Failed Downloads ({len(failed_records)} records)",
    )
    table.add_column("Title", style="bold", max_width=36)
    table.add_column("Video ID", style="cyan", max_width=18)
    table.add_column("Status", style="red")
    table.add_column("URL", style="dim", overflow="fold")

    for r in failed_records:
        table.add_row(
            r.get("title", "") or Text("Untitled", style="dim"),
            r.get("video_id", "") or "-",
            r.get("status", "failed"),
            r.get("url", ""),
        )
    out.print(table)


def print_origin_iterators(iterators: list[dict[str, Any]], console: Console | None = None) -> None:
    """Render a table of tracked origin iterators (profiles and collections)."""
    out = console or terminal_console()
    if not iterators:
        out.print("[dim]No origin iterators or collections recorded yet.[/]")
        return

    table = Table(
        title=f"Tracked Origins & Collections ({len(iterators)})",
    )
    table.add_column("Name", style="bold", min_width=20)
    table.add_column("Source URL", style="cyan", overflow="fold")

    for item in iterators:
        table.add_row(item.get("name", "Unknown"), item.get("url", ""))
    out.print(table)
