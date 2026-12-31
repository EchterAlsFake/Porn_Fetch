"""CLI consent and privacy-safe error messages."""
from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING, Any

from src.shared.error_reporting import ERROR_REPORT_CONSENT_VERSION, reporting_decided
from src.shared.file_io import run_worker

if TYPE_CHECKING:
    from .settings import CliSettings, SettingsStore


async def prompt_error_reporting_consent(
    settings: CliSettings,
    store: SettingsStore,
    *,
    console: Any | None = None,
) -> CliSettings:
    """Show the one-time CLI disclosure and persist only an explicit choice."""
    if reporting_decided(enabled=settings.error_reporting, decided=settings.error_reporting_decided,
                         version=settings.error_reporting_consent_version):
        return settings

    from rich.text import Text

    from src.shared.error_reporting import ERROR_REPORT_DISCLOSURE, ERROR_REPORT_EXAMPLE

    from . import prompts as questionary
    from .terminal import Panel, terminal_console

    output = console or terminal_console()
    output.print(Panel(
        Text(ERROR_REPORT_DISCLOSURE),
        title="Optional automatic error reports",
    ))
    output.print(Panel(
        Text(ERROR_REPORT_EXAMPLE, style="dim"),
        title="Synthetic example of a stored report",
    ))
    choice = await questionary.select(
        "Choose automatic error reporting (reports stay private with me):",
        choices=[
            questionary.Choice("Off: do not send reports", value=0),
            questionary.Choice("Basic: no video URLs, exception messages or tracebacks", value=1),
            questionary.Choice("Full • Include filtered tracebacks without video URLs or messages", value=2),
        ],
    ).ask_async()
    if choice is None:
        output.print("[yellow]No change was saved.[/]")
        return settings

    updated = await run_worker(
        store.edit, settings,
        error_reporting=bool(choice),
        error_reporting_full_traceback=choice == 2,
        error_reporting_decided=True,
        error_reporting_consent_version=ERROR_REPORT_CONSENT_VERSION,
    )
    output.print(
        "[green]Error reporting enabled.[/]" if choice
        else "[dim]Error reporting remains disabled.[/]"
    )
    return updated


async def configure_reporting(
    settings: CliSettings, store: SettingsStore, args: argparse.Namespace | None, *, console: Any | None = None,
) -> CliSettings:
    """Apply explicit choices first. Only the wizard or an attached terminal may prompt."""
    explicit_reporting_choice = getattr(args, "error_reporting", None)
    traceback_choice = getattr(args, "error_reporting_full_traceback", None)
    if explicit_reporting_choice is not None or traceback_choice is not None:
        settings = await run_worker(
            store.edit, settings,
            error_reporting=(explicit_reporting_choice if explicit_reporting_choice is not None
                             else settings.error_reporting or traceback_choice is True),
            error_reporting_full_traceback=(traceback_choice if traceback_choice is not None
                                            else settings.error_reporting_full_traceback),
            error_reporting_decided=True,
            error_reporting_consent_version=ERROR_REPORT_CONSENT_VERSION,
        )
    elif not getattr(args, "stats", False) and not reporting_decided(
        enabled=settings.error_reporting, decided=settings.error_reporting_decided,
        version=settings.error_reporting_consent_version,
    ):
        if console is not None or (sys.stdin.isatty() and sys.stderr.isatty()):
            settings = await prompt_error_reporting_consent(settings, store, console=console)
        else:
            print(
                "Error reporting is disabled because no consent choice has been saved. "
                "Use --error-reporting or --no-error-reporting to save a choice.",
                file=sys.stderr,
            )
    return settings


def failure_message(
    error: Exception, report_id: str, *, fallback: str = "Check the public media link and your download settings.",
) -> str:
    from src.shared.file_integrity import ChecksumMismatch
    from src.shared.media_errors import media_failure_kind
    from src.shared.public_media import UNAVAILABLE_MESSAGE

    # Provider errors can contain credentials, signed URLs and local paths.
    if isinstance(error, ChecksumMismatch):
        return f"{error}\nError ID: {report_id}"
    kind = media_failure_kind(error)
    message = {
        "restricted": "Use a public media link without embedded credentials. Paid and private media are unavailable.",
        "missing": UNAVAILABLE_MESSAGE,
        "disabled": UNAVAILABLE_MESSAGE,
        "limited": "The provider is limiting requests. Wait before trying again.",
        "blocked": "The provider blocked this request.",
        "challenge": "The provider requires a browser check.",
        "network": "Check your network connection and try again.",
    }.get(kind, fallback)
    return f"{message}\nError ID: {report_id}"
