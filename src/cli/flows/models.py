"""Interactive tracked-model and queue management flow."""
from __future__ import annotations

from rich.text import Text

from src.shared.file_io import run_worker
from src.shared.media import select_allowed_quality
from src.shared.media_preparation import prepare_video

from .. import prompts as questionary
from ..downloads import download_video
from ..listing import scan_model, set_position
from ..output import OutputTargets
from ..terminal import Panel, Table, literal, print_queue_summary
from ..tracker import record_cli_download
from .context import WizardContext
from .ui import WIZARD_STYLE, make_download_progress, print_screen, print_success


async def handle_batch_management(ctx: WizardContext) -> None:
    """Review tracked models, scan for new URLs, and process pending queues."""
    print_screen(ctx.console, "Queue")
    focused = None
    while True:
        action = await questionary.select(
            "Batch & Queue Management:",
            choices=[
                questionary.Choice("View Tracked Models & Status", value="view"),
                questionary.Choice("Add Profile / Model URL to Track", value="add"),
                questionary.Choice("Scan Tracked Models for New Videos", value="scan"),
                questionary.Choice("Download All Pending Videos", value="download"),
                questionary.Choice("Remove a Tracked Model", value="remove"),
                questionary.Choice("Back to Main Menu", value="back"),
            ],
            default=focused, style=WIZARD_STYLE,
        ).ask_async()
        focused = action

        if not action or action == "back":
            break

        if action == "view":
            models = await run_worker(ctx.model_store.models)
            if not models:
                ctx.console.print(Panel(Text("No models are currently tracked.", style="yellow")))
                continue
            table = Table(title="Tracked Profiles & Models")
            table.add_column("Profile / Model URL", style="white", overflow="ellipsis")
            table.add_column("Downloaded", style="green", justify="center")
            table.add_column("Pending", style="bold yellow", justify="center")
            table.add_column("Total", style="cyan", justify="center")
            for model_url, state in models:
                dl = len(state["downloaded"])
                pd = len(state["pending"])
                table.add_row(model_url, str(dl), str(pd), str(dl + pd))
            ctx.console.print(table)

        elif action == "add":
            url = await questionary.text("Enter model / profile URL to track:", style=WIZARD_STYLE).ask_async()
            if url and url.strip():
                if await run_worker(ctx.model_store.add, url, mode=ctx.settings.profile_video_mode):
                    print_success(ctx.console, "Added", f"Added {url.strip()} to tracked database.")
                else:
                    ctx.console.print(literal(f"{url.strip()} is already being tracked.", style="yellow"))

        elif action == "remove":
            models = await run_worker(ctx.model_store.models)
            if not models:
                ctx.console.print("[yellow]No models available to remove.[/]")
                continue
            choices = [questionary.Choice(url, value=url) for url, _ in models]
            choices.append(questionary.Choice("Cancel", value="__cancel__"))
            target = await questionary.select("Select model to remove:", choices=choices, style=WIZARD_STYLE).ask_async()
            if target and target != "__cancel__":
                if await run_worker(ctx.model_store.remove, target):
                    print_success(ctx.console, "Removed", f"Removed {target} from tracked database.")

        elif action == "scan":
            models = await run_worker(ctx.model_store.models)
            if not models:
                ctx.console.print("[yellow]No tracked models found to scan.[/]")
                continue
            scan_table = Table(title="Scan Results")
            scan_table.add_column("Model URL", style="white")
            scan_table.add_column("New Pending Discovered", style="bold green", justify="center")

            with ctx.console.status("[bold cyan]Scanning tracked models for new videos...[/]", spinner="dots"):
                for model_url, state in models:
                    try:
                        added = await scan_model(ctx.pool, ctx.model_store, model_url,
                                                 ctx.license_service.status.allowed, ctx.settings.result_limit,
                                                 profile_mode=state.get("mode"))
                        scan_table.add_row(model_url, str(added))
                    except Exception as error:
                        await ctx.report(
                            error, "scan tracked model", "src.cli.wizard.handle_batch_management",
                            model_url=model_url,
                        )
                        scan_table.add_row(model_url, Text("Scan failed", style="red"))
            ctx.console.print(scan_table)

        elif action == "download":
            if not ctx.license_service.status.allowed:
                ctx.console.print("[yellow]Downloading tracked-model queues requires an active premium license. Use a public profile or playlist URL for a free 5-video preview.[/]")
                continue
            models = await run_worker(ctx.model_store.models)
            total_pending = sum(len(state["pending"]) for _, state in models)
            if total_pending == 0:
                ctx.console.print(Panel(Text("No pending videos to download.", style="yellow")))
                continue
            confirm = await questionary.confirm(
                f"Download all {total_pending} pending videos across {len(models)} tracked models?",
                default=True,
                style=WIZARD_STYLE,
            ).ask_async()
            if not confirm:
                continue

            has_premium = ctx.license_service.status.allowed
            targets = OutputTargets()
            success_count = 0
            fail_count = 0

            with make_download_progress(ctx.console) as progress:
                overall_task = progress.add_task("Pending downloads", total=total_pending, unit="items")
                for model_url, state in models:
                    completed_urls = []
                    try:
                        for index, pending_url in enumerate(state["pending"], 1):
                            media = None
                            task_id = progress.add_task(f"Pending item {index}", total=None)
                            on_pending_progress = progress.callback(task_id)

                            try:
                                route, source = await ctx.pool.resolve(pending_url)
                                media = await prepare_video(source, route.provider)
                                set_position(media, index, model_url)
                                eff_q = select_allowed_quality(ctx.settings.quality, media.qualities, has_premium) or ctx.settings.quality
                                target = await run_worker(targets.video, media, ctx.settings, has_premium)
                                outcome = await download_video(
                                    source,
                                    target,
                                    eff_q,
                                    ctx.settings,
                                    eporner_account=ctx.pool.eporner_account if route.provider == "eporner" else None,
                                    has_premium=has_premium,
                                    progress=on_pending_progress,
                                    available_qualities=media.qualities,
                                    metadata=media, destination_ready=True,
                                )
                                if outcome.status == "completed":
                                    success_count += 1
                                    completed_urls.append(pending_url)
                                else:
                                    fail_count += 1
                                await record_cli_download(
                                    ctx.settings,
                                    video=media,
                                    outcome=outcome,
                                    quality=eff_q,
                                )
                            except Exception as error:
                                fail_count += 1
                                await ctx.report(
                                    error,
                                    "download tracked video",
                                    "src.cli.flows.models.handle_batch_management",
                                    video_url=pending_url,
                                    model_url=model_url,
                                )
                                if media is not None:
                                    await record_cli_download(
                                        ctx.settings,
                                        video=media,
                                        outcome="failed",
                                    )
                            finally:
                                progress.remove_task(task_id)
                                progress.advance(overall_task)
                    finally:
                        await run_worker(ctx.model_store.mark_downloaded_many, model_url, completed_urls)

            print_queue_summary(
                ctx.console, "Batch Download Summary",
                completed=success_count, failed=fail_count, total=total_pending,
            )
