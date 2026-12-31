"""Interactive PocketBase statistics and history flow."""
from __future__ import annotations

from src.database import PocketBaseError

from .. import prompts as questionary
from ..tracker import (
    close_cli_tracker,
    dashboard_stats,
    load_cli_history,
    print_dashboard_stats,
    print_failed_downloads,
    print_origin_iterators,
)
from .context import WizardContext
from .ui import WIZARD_STYLE, print_error, print_screen, print_success


async def handle_statistics_dashboard(ctx: WizardContext) -> None:
    """Display PocketBase download statistics, history, and tracked origins."""
    print_screen(ctx.console, "History")
    focused = None
    while True:
        status_badge = "Active" if ctx.settings.track_videos else "Disabled"
        action = await questionary.select(
            f"PocketBase Statistics & History (Tracking: {status_badge}):",
            choices=[
                questionary.Choice("View Overview Statistics & Source Breakdown", value="overview"),
                questionary.Choice("View Failed Downloads", value="failed"),
                questionary.Choice("View Tracked Sources / Collections", value="origins"),
                questionary.Choice(
                    f"{'Disable' if ctx.settings.track_videos else 'Enable'} Download Tracking",
                    value="toggle",
                ),
                questionary.Choice("Auto-Install / Verify PocketBase Binary", value="install_pb"),
                questionary.Choice("Configure Database Paths", value="config"),
                questionary.Choice("Back to Main Menu", value="back"),
            ],
            default=focused, style=WIZARD_STYLE,
        ).ask_async()
        focused = action

        if not action or action == "back":
            break

        if action == "install_pb":
            from .settings import handle_pocketbase_install_flow
            await handle_pocketbase_install_flow(ctx)
            continue

        if action == "toggle":
            new_state = not ctx.settings.track_videos
            if not new_state:
                await close_cli_tracker()
            await ctx.edit_settings(track_videos=new_state)
            ctx.console.print(
                f"[bold green]Download tracking {'enabled' if new_state else 'disabled'}.[/]"
            )
            continue

        if action == "config":
            new_path = await questionary.text(
                "PocketBase data directory path:",
                default=ctx.settings.pocketbase_data_path,
                style=WIZARD_STYLE,
            ).ask_async()
            if new_path and new_path.strip():
                await close_cli_tracker()
                await ctx.edit_settings(pocketbase_data_path=new_path.strip())
                print_success(ctx.console, "Configuration Saved", f"Data path set to: {new_path.strip()}")
            continue

        if not ctx.settings.track_videos:
            ctx.console.print("[yellow]Tracking is currently disabled in settings.[/]")
            ask_start = await questionary.confirm(
                "Would you like to start PocketBase anyway to inspect existing stored data?",
                default=True,
                style=WIZARD_STYLE,
            ).ask_async()
            if not ask_start:
                continue

        try:
            with ctx.console.status("[bold cyan]Connecting to PocketBase service...[/]"):
                tracker = await load_cli_history(ctx.settings)
            if action == "overview":
                print_dashboard_stats(dashboard_stats(tracker, ctx.settings), ctx.console)
            elif action == "failed":
                print_failed_downloads(tracker.get_failed_videos(), ctx.console)
            elif action == "origins":
                print_origin_iterators(tracker.get_available_iterators(), ctx.console)
        except PocketBaseError as exc:
            print_error(ctx.console, "PocketBase Unavailable", str(exc))
            if "binary was not found" in str(exc).lower():
                should_install = await questionary.confirm(
                    "PocketBase executable was not found. Would you like to auto-install it now?",
                    default=True, style=WIZARD_STYLE,
                ).ask_async()
                if should_install:
                    from .settings import handle_pocketbase_install_flow
                    await handle_pocketbase_install_flow(ctx)
        except Exception as exc:
            print_error(ctx.console, "Database Error", str(exc))
        finally:
            if not ctx.settings.track_videos:
                await close_cli_tracker()
