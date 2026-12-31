"""Interactive CLI composition root and backwards-compatible public façade."""
from __future__ import annotations

import argparse
import asyncio

from src.shared.file_io import run_worker

from . import prompts as questionary
from .downloads import PausedStore
from .flows import (
    handle_account_auth,
    handle_batch_management,
    handle_diagnostics,
    handle_download_single,
    handle_license_management,
    handle_resume_paused,
    handle_scrape_profile,
    handle_settings,
    handle_statistics_dashboard,
)
from .flows.context import SessionRefreshError, WizardContext
from .flows.settings import prompt_guest_check
from .flows.ui import (
    WIZARD_STYLE,
    DownloadSpeedColumn,
    SmartUnitsColumn,
    make_download_progress,
    print_banner,
    print_error,
    print_screen,
    print_success,
)
from .model_store import ModelStoreError
from .reporting import configure_reporting, failure_message
from .settings import SettingsStore
from .settings_store import SettingsError
from .terminal import terminal_console

__all__ = [
    "DownloadSpeedColumn",
    "SmartUnitsColumn",
    "WIZARD_STYLE",
    "WizardContext",
    "handle_account_auth",
    "handle_batch_management",
    "handle_diagnostics",
    "handle_download_single",
    "handle_license_management",
    "handle_resume_paused",
    "handle_scrape_profile",
    "handle_self_update",
    "handle_settings",
    "handle_statistics_dashboard",
    "make_download_progress",
    "print_banner",
    "print_error",
    "print_success",
    "run_wizard",
]


async def handle_self_update() -> bool:
    """Run the signed updater and signal when the menu must exit for replacement."""
    from .self_update import run_self_update_async

    staged = False

    def mark_staged() -> None:
        nonlocal staged
        staged = True

    await run_self_update_async(check_only=False, assume_yes=False, on_staged=mark_staged)
    return staged


async def run_wizard(args: argparse.Namespace | None = None) -> int:
    """Run the interactive terminal menu and close session resources cleanly."""
    console = terminal_console()
    try:
        store = SettingsStore()
        settings = await run_worker(store.load)
        settings = settings.overridden(
            quality=getattr(args, "quality", None), output_path=getattr(args, "output", None),
        )
        settings = await configure_reporting(settings, store, args, console=console)
        ctx = WizardContext(settings, store, console)
    except SettingsError:
        raise
    except Exception:
        print_error(console, "Startup failed", "Check your CLI settings and installation, then restart.")
        return 1

    try:
        await ctx.check_license(force=True)
        await _home(ctx)
        return 0
    except SessionRefreshError:
        print_error(console, "Session closed", "Could not apply the new settings. Restart the CLI before continuing.")
        return 1
    except Exception as error:
        await _show_failure(ctx, error, "home")
        return 1
    finally:
        await ctx.close()
        console.print()
        console.print("[dim]Session closed.[/]")


async def _show_failure(ctx: WizardContext, error: Exception, action: str) -> None:
    report_id = await ctx.report(
        error, "run interactive CLI action", "src.cli.wizard.run_wizard", action=action,
    )
    message = failure_message(error, report_id, fallback="The action failed. Check your settings and try again.")
    print_error(ctx.console, "Unexpected Error", message)


async def _offer_guest_check(ctx: WizardContext) -> bool:
    """Offer to review the disclosure. Only the second prompt authorizes a request."""
    ctx.console.print("Can’t reach the license server. " + (
        "Premium still works offline." if ctx.license_service.status.allowed else "Premium needs online verification."
    ))
    review = await questionary.confirm(
        "Review a one-time guest check?", default=False, style=WIZARD_STYLE,
    ).ask_async()
    if review is not True:
        return False
    result = await prompt_guest_check(ctx)
    if result is None:
        return False
    if result.allowed:
        print_success(ctx.console, "Premium verified", "The guest session has ended.")
    else:
        print_error(ctx.console, "License rejected", ctx.license_service.reason)
    return True


def _home_menu(paused: int):
    downloads = [("single", "Download URL", "Video, album or direct link", handle_download_single)]
    if paused:
        downloads.append(("resume", f"Resume paused downloads ({paused})",
                          "Resume saved jobs or remove their partial files", handle_resume_paused))
    downloads.extend([
        ("scrape", "Scrape profile or playlist", "Browse videos and select what to download", handle_scrape_profile),
        ("batch", "Queue and tracked profiles", "Manage queued links and tracked profiles", handle_batch_management),
    ])
    tools = [
        ("stats", "Statistics and history", "Review downloads and manage tracking", handle_statistics_dashboard),
        ("auth", "Accounts and authentication", "Manage website sign-ins", handle_account_auth),
        ("settings", "Settings", "Change download and connection preferences", handle_settings),
        ("license", "License", "Check or manage your license", handle_license_management),
        ("update", "Check for Updates", "Check for a newer CLI version", handle_self_update),
        ("test", "Diagnostics", "Choose offline or online checks", handle_diagnostics),
    ]
    choices = []
    handlers = {}
    for heading, items in (("Downloads", downloads), ("Tools and preferences", tools)):
        choices.append(questionary.Separator(heading))
        for key, title, description, handler in items:
            choices.append(questionary.Choice(title, value=key, description=description))
            handlers[key] = handler
    choices.extend([questionary.Separator(), questionary.Choice("Exit", value="exit", description="Close this session")])
    return choices, handlers


async def _home(ctx: WizardContext) -> None:
    focused = None
    guest_offered = 0
    warned_invalid = False
    store = PausedStore()
    while True:
        status = ctx.license_service.status
        print_banner(ctx.console, license_state=status.state)
        print_screen(ctx.console)

        if getattr(status, "can_check_as_guest", False) is not True:
            guest_offered = 0
        elif (urgency := 1 if status.allowed else 2) > guest_offered:
            guest_offered = urgency
            if await _offer_guest_check(ctx):
                continue

        jobs, skipped = await run_worker(store.load_valid)
        if skipped and not warned_invalid:
            ctx.console.print("[yellow]Skipped invalid paused jobs.[/]")
            warned_invalid = True
        choices, handlers = _home_menu(len(jobs))
        action = await questionary.select(
            "Choose an action:", choices=choices, default=focused, style=WIZARD_STYLE,
        ).ask_async()
        if action in {None, "exit"}:
            return
        focused = action
        try:
            if action == "update":
                if await handlers[action]():
                    return
            else:
                await handlers[action](ctx)
        except SessionRefreshError:
            raise
        except SettingsError as error:
            print_error(ctx.console, "Settings", str(error))
        except ModelStoreError as error:
            print_error(ctx.console, "Tracked models", str(error))
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise
            ctx.console.print("[yellow]Operation cancelled.[/]")
        except Exception as error:
            await _show_failure(ctx, error, action)
