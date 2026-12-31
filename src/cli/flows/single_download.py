"""Interactive workflow for one video, gallery, or direct URL."""
from __future__ import annotations

import asyncio
import signal
import sys
import threading

from rich.text import Text

from src.shared.file_io import run_worker
from src.shared.media import quality_requires_premium
from src.shared.media_preparation import prepare_video

from .. import prompts as questionary
from ..downloads import DownloadController, download_gallery, download_video, has_resume_state
from ..output import output_path_for
from ..providers import ContentKind
from ..reporting import failure_message
from ..terminal import Panel, Table, literal
from ..tracker import record_cli_download
from .context import WizardContext
from .ui import WIZARD_STYLE, make_download_progress, print_error, print_screen, print_success


async def _interactive_transfer(operation):
    """Let the first terminal interrupt stop only the transfer, keeping the pause menu usable."""
    if threading.current_thread() is not threading.main_thread() or not (sys.stdin and sys.stdin.isatty()):
        return await operation
    previous = signal.getsignal(signal.SIGINT)
    if previous is None or previous == signal.SIG_IGN:
        return await operation
    loop = asyncio.get_running_loop()
    transfer = asyncio.create_task(operation)

    def interrupt(signum, frame):
        signal.signal(signal.SIGINT, previous)
        loop.call_soon_threadsafe(transfer.cancel)

    signal.signal(signal.SIGINT, interrupt)
    try:
        return await transfer
    finally:
        if signal.getsignal(signal.SIGINT) is interrupt:
            signal.signal(signal.SIGINT, previous)


async def handle_download_single(ctx: WizardContext) -> None:
    """Prompt for a single URL, display metadata, select quality, and download."""
    print_screen(ctx.console, "Download")
    url = await questionary.text(
        "Enter video, album, or direct URL:",
        validate=lambda val: True if val.strip().startswith(("http://", "https://")) else "Please enter a valid HTTP or HTTPS URL",
        style=WIZARD_STYLE,
    ).ask_async()
    if not url:
        return
    url = url.strip()

    try:
        with ctx.console.status("[bold cyan]Fetching metadata...[/]", spinner="dots"):
            route, source = await ctx.pool.resolve(url)
            if route.kind == ContentKind.GALLERY:
                media = None
                title = getattr(source, "title", None) or "Album"
                qualities: list[int] = []
            else:
                media = await prepare_video(source, route.provider)
                title = media.title
                qualities = media.qualities
    except Exception as error:
        report_id = await ctx.report(
            error, "fetch video metadata", "src.cli.wizard.handle_download_single",
        )
        print_error(ctx.console, "Metadata Fetch Failed", failure_message(error, report_id))
        return

    # Display clean metadata summary table
    meta_table = Table(show_header=False, box=None, padding=(0, 1))
    meta_table.add_row(Text("Provider:", style="bold cyan"), route.provider.title())
    meta_table.add_row(Text("Content Type:", style="bold cyan"), route.kind.value.capitalize())
    meta_table.add_row(Text("Title:", style="bold cyan"), title)
    if media is not None:
        meta_table.add_row(Text("Author:", style="bold cyan"), media.author)
        dur = f"{media.length} min" if media.length is not None else "Unknown"
        meta_table.add_row(Text("Duration:", style="bold cyan"), dur)
        q_str = ", ".join(f"{q}p" for q in qualities) if qualities else "Auto"
        meta_table.add_row(Text("Available Qualities:", style="bold cyan"), q_str)
    ctx.console.print(Panel(meta_table, title="Media Preview"))

    # Quality selection
    has_premium = ctx.license_service.status.allowed
    if route.kind == ContentKind.GALLERY:
        selected_quality = "best"
    else:
        choices = [
            questionary.Choice(
                "Best available quality",
                value="best",
                disabled="Locked: Requires License" if not has_premium else None,
            ),
        ]
        for q in reversed(qualities):
            req_prem = quality_requires_premium(q)
            is_locked = req_prem and not has_premium
            choices.append(questionary.Choice(
                f"{q}p",
                value=str(q),
                disabled="Locked: Requires License" if is_locked else None,
            ))
        choices.extend([
            questionary.Choice("audio only / worst video", value="worst"),
            questionary.Choice("Cancel", value="__cancel__"),
        ])

        default_val = "best" if has_premium else "720"
        available_str = [str(q) for q in qualities]
        if not has_premium:
            allowed = [q for q in available_str if not quality_requires_premium(q)]
            default_val = allowed[0] if allowed else ("720" if "720" in available_str else "worst")

        selected_quality = await questionary.select(
            "Select download quality:",
            choices=choices,
            default=default_val,
            style=WIZARD_STYLE,
        ).ask_async()
        if not selected_quality or selected_quality == "__cancel__":
            return

        if not has_premium and quality_requires_premium(selected_quality):
            print_error(
                ctx.console,
                "License Required",
                f"Quality '{selected_quality}' is locked. Qualities above 720p require an active license.",
            )
            return

    # Gallery destinations are chosen after loading the album. An existing
    # directory can still contain an incomplete set of images.
    target = None
    if media is not None:
        target = await run_worker(output_path_for, media, ctx.settings, premium=has_premium, job_url=url)
    controller = DownloadController(
        url=url,
        target=target,
        title=title,
        quality=selected_quality,
        kind="video" if media is not None else "gallery",
        provider=route.provider,
    )
    if target is not None and await run_worker(has_resume_state, target):
        ctx.console.print(literal(f"ℹ Found existing partial download for {title[:35]}. Resuming...", style="cyan"))

    # Stop the live renderer before showing the interrupt menu.
    try:
        with make_download_progress(ctx.console) as progress:
            task_id = progress.add_task(str(title), total=None, action="Downloading")
            on_progress = progress.callback(task_id)
            if media is None or target is None:
                operation = download_gallery(
                    source,
                    ctx.settings.output_path,
                    controller=controller,
                    progress=on_progress,
                    concurrency=ctx.settings.videos_concurrency,
                )
            else:
                operation = download_video(
                    source,
                    target,
                    selected_quality,
                    ctx.settings,
                    eporner_account=ctx.pool.eporner_account if route.provider == "eporner" else None,
                    has_premium=has_premium,
                    controller=controller,
                    progress=on_progress,
                    available_qualities=media.qualities,
                    metadata=media, destination_ready=True,
                )
            outcome = await _interactive_transfer(operation)
    except (KeyboardInterrupt, asyncio.CancelledError):
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            if controller.state != "completed":
                controller.pause_on_interrupt()
            raise
        if controller.state == "completed":
            ctx.console.print("[yellow]The file was saved. Final processing was interrupted.[/]")
            return
        ctx.console.print("\n[yellow]Download interrupted.[/]")
        interrupt_choice = await questionary.select(
            "Choose action for interrupted download:",
            choices=[
                questionary.Choice("Pause and save progress (resume later)", value="pause"),
                questionary.Choice("Cancel and delete partial files", value="cancel_clean"),
                questionary.Choice("Cancel without deleting partial files", value="cancel"),
            ],
            style=WIZARD_STYLE,
        ).ask_async()
        if interrupt_choice == "pause":
            if not controller.pause_on_interrupt():
                ctx.console.print("[yellow]Could not save this download. Start it again to retry.[/]")
                return
            ctx.console.print("[yellow]  Download paused and progress saved. You can resume it from the Main Menu.[/]")
            return
        elif interrupt_choice == "cancel_clean":
            controller.cancel(cleanup=True)
            ctx.console.print("[red]Download cancelled. Only verified partial files were removed.[/]")
            return
        else:
            controller.cancel(cleanup=False)
            ctx.console.print("[red]Download cancelled.[/]")
            return
    except Exception as error:
        report_id = await ctx.report(
            error, "download selected media", "src.cli.wizard.handle_download_single",
            provider=route.provider,
        )
        print_error(ctx.console, "Download Failed", failure_message(error, report_id))
        return

    if outcome.skipped:
        ctx.console.print(literal(f"File already exists: {outcome.path} (skipped)", style="yellow"))
        return
    if outcome.status == "completed":
        print_success(
            ctx.console,
            "Download Completed",
            Text.assemble("Successfully saved to:\n", (str(outcome.path), "bold white")),
        )
    elif outcome.status == "paused":
        ctx.console.print("[yellow]  Download paused and saved. You can resume it anytime from the Main Menu.[/]")
    elif outcome.status == "cancelled":
        ctx.console.print("[yellow]Download was cancelled.[/]")
    else:
        report_id = await ctx.report(
            RuntimeError(f"Downloader returned status {outcome.status}"),
            "download selected media", "src.cli.wizard.handle_download_single",
            provider=route.provider, quality=selected_quality,
        )
        print_error(
            ctx.console, "Download Incomplete",
            f"Could not finish saving the download.\nError ID: {report_id}",
        )

    await record_cli_download(
        ctx.settings,
        video=media if media is not None else source,
        outcome=outcome,
        quality=selected_quality,
    )
