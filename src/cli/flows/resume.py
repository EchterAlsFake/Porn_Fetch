"""Interactive workflow for resuming or purging paused downloads."""
from __future__ import annotations

import asyncio
from pathlib import Path

from rich.text import Text

from src.shared.file_integrity import ChecksumMismatch
from src.shared.file_io import run_worker
from src.shared.media_preparation import prepare_video

from .. import prompts as questionary
from ..download_state import paused_origin
from ..downloads import (
    DownloadController,
    PausedStore,
    download_gallery,
    download_video,
)
from ..output import OutputTargets
from ..providers import ContentKind
from ..terminal import Table, literal
from ..tracker import record_cli_download
from .context import WizardContext
from .ui import WIZARD_STYLE, make_download_progress, print_screen, print_success


async def handle_resume_paused(ctx: WizardContext) -> None:
    """Review, resume, or purge saved paused downloads."""
    print_screen(ctx.console, "Paused downloads")
    store = PausedStore()
    paused_items, skipped = await run_worker(store.load_valid)
    if skipped:
        ctx.console.print("[yellow]Skipped invalid paused download entries.[/]")
    if not paused_items:
        ctx.console.print("[yellow]No paused downloads found.[/]")
        return

    table = Table(title=f"Paused Downloads ({len(paused_items)} saved)")
    table.add_column("#", style="cyan", justify="right")
    table.add_column("Title", style="bold white")
    table.add_column("Quality", style="magenta")
    table.add_column("Kind", style="blue")
    table.add_column("Provider", style="green")
    table.add_column("Paused At", style="dim")

    for i, item in enumerate(paused_items, 1):
        paused_dt = str(item.get("paused_at", ""))[:19].replace("T", " ")
        table.add_row(
            str(i),
            str(item.get("title") or "") or Path(item.get("target", "")).name or item.get("url", ""),
            str(item.get("quality", "best")),
            item.get("kind", "video"),
            str(item.get("provider", "unknown")),
            paused_dt,
        )

    ctx.console.print()
    ctx.console.print(table)
    ctx.console.print()

    action = await questionary.select(
        "Choose an action:",
        choices=[
            questionary.Choice("Resume all paused downloads", value="resume_all"),
            questionary.Choice("Resume a specific download", value="resume_single"),
            questionary.Choice("Cancel and delete a paused job", value="delete_single"),
            questionary.Choice("Clear all paused jobs and purge temporary files", value="clear_all"),
            questionary.Choice("Back to Main Menu", value="back"),
        ],
        style=WIZARD_STYLE,
    ).ask_async()

    if action in {None, "back"}:
        return

    if action == "clear_all":
        confirm = await questionary.confirm(
            "Are you sure you want to clear all paused downloads and purge partial files?",
            default=False,
            style=WIZARD_STYLE,
        ).ask_async()
        if confirm:
            kept = await run_worker(store.purge_many, paused_items)
            if kept:
                ctx.console.print(f"[yellow]Kept {kept} jobs whose partial files could not be safely removed.[/]")
            else:
                ctx.console.print("[green]Cleared paused downloads and verified partial files.[/]")
        return

    if action == "delete_single":
        item_choices = [
            questionary.Choice(
                f"{i}. {item.get('title') or Path(item.get('target', '')).name}",
                value=item,
            )
            for i, item in enumerate(paused_items, 1)
        ]
        item_choices.append(questionary.Choice("Cancel", value="__cancel__"))
        picked = await questionary.select("Select job to remove:", choices=item_choices, style=WIZARD_STYLE).ask_async()
        if isinstance(picked, dict):
            if await run_worker(store.purge, picked):
                ctx.console.print(literal(f"Removed '{picked.get('title')}' and verified partial files.", style="green"))
            else:
                ctx.console.print("[yellow]Kept this job because its partial files could not be safely removed.[/]")
        return

    items_to_resume = paused_items if action == "resume_all" else []
    if action == "resume_single":
        item_choices = [
            questionary.Choice(
                f"{i}. {item.get('title') or Path(item.get('target', '')).name}",
                value=item,
            )
            for i, item in enumerate(paused_items, 1)
        ]
        item_choices.append(questionary.Choice("Cancel", value="__cancel__"))
        picked = await questionary.select("Select job to resume:", choices=item_choices, style=WIZARD_STYLE).ask_async()
        if not isinstance(picked, dict):
            return
        items_to_resume = [picked]

    has_premium = (await ctx.check_license()).allowed
    targets = OutputTargets()
    for item in items_to_resume:
        url = item.get("url")
        target_path = Path(item.get("target", ""))
        quality = item.get("quality", "best")
        title = str(item.get("title") or target_path.name)
        kind = item.get("kind", "video")
        media = None

        ctx.console.print(literal(f"\nResuming: {title}", style="bold cyan"))
        controller = DownloadController(
            url=url, target=target_path, title=title, quality=quality, kind=kind,
            origin_url=paused_origin(item.get("origin_url")) if ctx.settings.track_videos else "",
        )

        with make_download_progress(ctx.console) as progress:
            task_id = progress.add_task(title, total=None, action="Resuming")
            on_progress = progress.callback(task_id)

            try:
                route, source = await ctx.pool.resolve(url)
                if (kind == "gallery") != (route.kind == ContentKind.GALLERY):
                    raise ValueError("Saved download type changed")
                if kind == "gallery":
                    outcome = await download_gallery(
                        source,
                        ctx.settings.output_path,
                        resume_target=target_path, targets=targets,
                        controller=controller,
                        progress=on_progress,
                        concurrency=ctx.settings.videos_concurrency,
                    )
                else:
                    media = await prepare_video(source, route.provider)
                    await run_worker(targets.video, media, ctx.settings, has_premium, resume=target_path, job_url=url)
                    outcome = await download_video(
                        source,
                        target_path,
                        quality,
                        ctx.settings,
                        eporner_account=ctx.pool.eporner_account if route.provider == "eporner" else None,
                        has_premium=has_premium,
                        controller=controller,
                        progress=on_progress,
                        available_qualities=media.qualities,
                        metadata=media, destination_ready=True,
                    )
            except asyncio.CancelledError:
                controller.pause_on_interrupt()
                raise
            except KeyboardInterrupt:
                if controller.pause_on_interrupt():
                    ctx.console.print("\n[yellow]Download paused again. Saved to resume list.[/]")
                else:
                    ctx.console.print("[yellow]Could not update the paused download.[/]")
                break
            except ChecksumMismatch as exc:
                ctx.console.print(literal(str(exc), style="red"))
                continue
            except Exception as exc:
                report_id = await ctx.report(exc, "resume paused download", "src.cli.flows.resume")
                ctx.console.print(literal(f"Failed to resume {title} [error {report_id}]", style="red"))
                continue

        if outcome.skipped:
            ctx.console.print(literal(f"File already exists: {outcome.path} (skipped)", style="yellow"))
        elif outcome.status == "completed":
            print_success(
                ctx.console, "Download Completed",
                Text.assemble("Successfully saved to:\n", (str(outcome.path), "bold white")),
            )
        elif outcome.status == "paused":
            ctx.console.print("[yellow]Paused and saved to resume list.[/]")

        await record_cli_download(
            ctx.settings,
            video=media if media is not None else source,
            outcome=outcome,
            quality=quality,
            origin_url=controller.origin_url,
            origin_name=media.author if media else "",
        )
