"""Choose diagnostic coverage before making any provider requests."""
from __future__ import annotations

from .. import prompts
from .context import WizardContext
from .ui import WIZARD_STYLE, print_screen


async def handle_diagnostics(ctx: WizardContext) -> None:
    print_screen(ctx.console, "Diagnostics")
    suite = await prompts.select(
        "Choose checks:",
        choices=[
            prompts.Choice("Offline checks", value="offline", description="Run local tests without contacting sites"),
            prompts.Choice("Online provider checks", value="online", description="Test supported sites over the network"),
            prompts.Choice("All checks", value="all", description="Run local tests and check supported sites"),
            prompts.Choice("Back", value="back", description="Return to Home"),
        ],
        default="offline", style=WIZARD_STYLE,
    ).ask_async()
    if suite not in {"offline", "online", "all"}:
        return
    if suite != "offline":
        ctx.console.print("Checks use your current connection and skip sample downloads.")
        confirmed = await prompts.confirm(
            "Contact supported sites?", default=False, style=WIZARD_STYLE,
        ).ask_async()
        if confirmed is not True:
            return

    from ..selftest import run_cli_self_test

    await run_cli_self_test(suite=suite, settings=ctx.settings, console=ctx.console)
