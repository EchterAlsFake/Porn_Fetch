"""Interactive profile and playlist discovery/download workflow."""
from __future__ import annotations

from contextlib import aclosing
from typing import Any

from rich.text import Text

from src.shared.access import FREE_COLLECTION_PREVIEW
from src.shared.file_io import run_worker
from src.shared.media import VideoObject, quality_requires_premium, select_allowed_quality
from src.shared.media_errors import stops_listing
from src.shared.media_preparation import prepare_video
from src.shared.provider_routing import unwrap_scrape_result

from .. import prompts as questionary
from ..downloads import download_gallery, download_video
from ..listing import collection_items, set_position
from ..output import OutputTargets
from ..providers import ContentKind, Route, route_url
from ..terminal import Panel, Table, print_queue_summary
from ..tracker import record_cli_download
from .context import WizardContext
from .ui import WIZARD_STYLE, make_download_progress, print_error, print_screen, print_success


async def handle_scrape_profile(ctx: WizardContext) -> None:
    """Prompt for profile/playlist URL or username, preview items, and download."""
    print_screen(ctx.console, "Scrape")
    target_input = await questionary.text(
        "Enter profile / playlist URL (or model username):",
        style=WIZARD_STYLE,
    ).ask_async()
    if not target_input or not target_input.strip():
        return
    target_input = target_input.strip()

    if not target_input.startswith(("http://", "https://")):
        provider = await questionary.select(
            "Select provider for this username:",
            choices=[
                "pornhub", "xhamster", "xvideos", "eporner", "spankbang",
                "porntrex", "porn", "porndoe", "pornhat", "redgifs", "bellesa", "youjizz", "xnxx", "youporn", "redtube", "thumbzilla", "tube8",
            ],
            style=WIZARD_STYLE,
        ).ask_async()
        if not provider:
            return
        if provider == "pornhub":
            url = f"https://www.pornhub.com/model/{target_input}"
        elif provider == "xhamster":
            url = f"https://xhamster.com/creators/{target_input}"
        elif provider == "xvideos":
            url = f"https://www.xvideos.com/pornstars/{target_input}"
        elif provider == "eporner":
            url = f"https://www.eporner.com/pornstar/{target_input}/"
        elif provider == "spankbang":
            url = f"https://spankbang.com/pornstar/{target_input}"
        elif provider == "porntrex":
            url = f"https://www.porntrex.com/models/{target_input}/"
        elif provider == "porn":
            url = f"https://www.porn.com/{target_input}"
        elif provider == "porndoe":
            url = f"https://porndoe.com/pornstars-profile/{target_input}"
        elif provider == "pornhat":
            url = f"https://www.pornhat.com/models/{target_input}/"
        elif provider == "youjizz":
            from urllib.parse import quote
            url = f"https://www.youjizz.com/search/{quote(target_input.replace(' ', '-'), safe='')}-1.html"
        elif provider == "bellesa":
            url = f"https://www.bellesa.co/performers/{target_input}"
        elif provider == "redgifs":
            url = f"https://www.redgifs.com/users/{target_input}"
        elif provider == "xnxx":
            url = f"https://www.xnxx.com/profile/{target_input}"
        else:
            url = f"https://www.{provider}.com/pornstar/{target_input}"
    else:
        url = target_input

    # Multi-select for content types
    content_types = await questionary.checkbox(
        "Select content types to scrape:",
        choices=[
            questionary.Choice("Videos (full length)", value="videos", checked=True),
            questionary.Choice("Uploads / User videos", value="uploads", checked=False),
            questionary.Choice("Both (Videos & Uploads)", value="both", checked=False),
        ],
        style=WIZARD_STYLE,
    ).ask_async()
    if not isinstance(content_types, list) or not content_types:
        return
    mode = "both" if ("both" in content_types or ("videos" in content_types and "uploads" in content_types)) else ("uploads" if "uploads" in content_types else "videos")

    try:
        route = route_url(url)
    except Exception as error:
        print_error(ctx.console, "Invalid URL", str(error))
        return

    premium = ctx.license_service.status.allowed
    if not premium and route.kind in {ContentKind.PROFILE, ContentKind.COLLECTION}:
        ctx.console.print(f"[yellow]Free bulk preview: only the first {FREE_COLLECTION_PREVIEW} videos are available. Activate a premium license for the full model, channel or playlist.[/]")
    items: list[tuple[Route, Any, VideoObject | None]] = []
    skipped = 0
    with ctx.console.status(f"[bold cyan]Scraping {route.provider.title()}...[/]", spinner="dots"):
        try:
            stream = collection_items(ctx.pool, url, premium, ctx.settings.result_limit, profile_mode=mode)
            async with aclosing(stream):
                async for index, result in stream:
                    try:
                        source = unwrap_scrape_result(result)
                        media = None if route.kind == ContentKind.GALLERY else await prepare_video(source, route.provider)
                    except Exception as error:
                        if stops_listing(error):
                            raise
                        skipped += 1
                        continue
                    if media is not None:
                        set_position(media, index, url)
                    items.append((route, source, media))
        except Exception as error:
            report_id = await ctx.report(
                error, "scrape profile or playlist", "src.cli.wizard.handle_scrape_profile", provider=route.provider,
            )
            print_error(ctx.console, "Listing interrupted", f"Could not finish loading this listing. Error ID: {report_id}")
            if not items:
                return

    if skipped:
        ctx.console.print(f"[yellow]Skipped {skipped} unavailable item(s).[/]")
    if not items:
        ctx.console.print(Panel(Text("No media items found for this profile or playlist.", style="yellow")))
        return

    display_name = next(
        (
            str(media.author)
            for _item_route, _source, media in items
            if media is not None and media.author
        ),
        route.provider.title(),
    )

    # Display preview table [Index, Title, Duration, Quality]
    preview_table = Table(
        title=f"Discovered Content ({len(items)} items)",
    )
    preview_table.add_column("Index", style="bold cyan", justify="right")
    preview_table.add_column("Title", style="white", max_width=45, overflow="ellipsis")
    preview_table.add_column("Duration", style="magenta", justify="center")
    preview_table.add_column("Quality", style="green")

    for idx, (rt, src, med) in enumerate(items, 1):
        if med is None:
            preview_table.add_row(str(idx), getattr(src, "title", "Album"), "-", "Gallery")
        else:
            dur = f"{med.length} min" if med.length is not None else "-"
            q_str = ", ".join(f"{q}p" for q in med.qualities) if med.qualities else "Auto"
            preview_table.add_row(str(med.index), med.title, dur, q_str)

    ctx.console.print(preview_table)

    # Prompt action: download all, select specific, track, or cancel
    actions = [
        questionary.Choice(f"Download All ({len(items)} items)", value="all"),
        questionary.Choice("Select specific items to download", value="select"),
    ]
    if route.kind in {ContentKind.PROFILE, ContentKind.COLLECTION}:
        actions.append(questionary.Choice("Save model to Tracked Models database", value="track"))
    actions.append(questionary.Choice("Back to Main Menu", value="cancel"))
    action = await questionary.select(
        "Action for discovered items:",
        choices=actions,
        style=WIZARD_STYLE,
    ).ask_async()

    if not action or action == "cancel":
        return

    if action == "track":
        urls_to_track = [m.url for _, _, m in items if m and m.url]
        added = await run_worker(ctx.model_store.track, url, urls_to_track, mode=mode)
        print_success(ctx.console, "Tracked", f"Added {added} new pending item{'' if added == 1 else 's'}.")
        return

    if action == "all":
        selected_items = items
    else:
        item_choices = []
        for idx, (rt, src, med) in enumerate(items):
            item_title = med.title if med else getattr(src, "title", "Album")
            dur_str = f" ({med.length} min)" if med and med.length else ""
            item_choices.append(questionary.Choice(
                f"[{med.index if med else idx + 1}] {item_title[:45]}{dur_str}",
                value=idx,
                checked=False,
            ))
        chosen_indices = await questionary.checkbox(
            "Select items (space to toggle, enter to proceed):",
            choices=item_choices,
            style=WIZARD_STYLE,
        ).ask_async()
        if not isinstance(chosen_indices, list) or not chosen_indices:
            ctx.console.print("[yellow]No items selected.[/]")
            return
        selected_items = [items[i] for i in chosen_indices]

    # Prompt quality override
    has_premium = ctx.license_service.status.allowed
    q_choices = []
    for q in ["best", "1080", "720", "480", "360", "worst"]:
        req_prem = quality_requires_premium(q)
        is_locked = req_prem and not has_premium
        title = f"{q}p" if q.isdigit() else q
        q_choices.append(questionary.Choice(
            title=title,
            value=q,
            disabled="Locked: Requires License" if is_locked else None,
        ))

    default_q = ctx.settings.quality
    if not has_premium and quality_requires_premium(default_q):
        default_q = "720"

    quality_choice = await questionary.select(
        "Select quality for downloads:",
        choices=q_choices,
        default=default_q,
        style=WIZARD_STYLE,
    ).ask_async()
    if not quality_choice:
        return

    if not has_premium and quality_requires_premium(quality_choice):
        print_error(
            ctx.console,
            "License Required",
            f"Quality '{quality_choice}' is locked. Qualities above 720p require an active license.",
        )
        return
    targets = OutputTargets()
    completed_count = 0
    failed_count = 0

    with make_download_progress(ctx.console) as progress:
        overall_task = progress.add_task("Queue progress", total=len(selected_items), unit="items")

        for rt, src, med in selected_items:
            item_title = med.title if med else getattr(src, "title", "Album")
            current_task = progress.add_task(str(item_title), total=None, action="Downloading")
            on_item_progress = progress.callback(current_task)

            try:
                if med is None:
                    outcome = await download_gallery(
                        src,
                        ctx.settings.output_path, targets=targets,
                        progress=on_item_progress,
                        concurrency=ctx.settings.videos_concurrency,
                    )
                else:
                    target = await run_worker(targets.video, med, ctx.settings, has_premium)
                    eff_q = select_allowed_quality(quality_choice, med.qualities, has_premium) or quality_choice
                    outcome = await download_video(
                        src,
                        target,
                        eff_q,
                        ctx.settings,
                        eporner_account=ctx.pool.eporner_account if rt.provider == "eporner" else None,
                        has_premium=has_premium,
                        progress=on_item_progress,
                        available_qualities=med.qualities,
                        metadata=med, destination_ready=True,
                    )
                if outcome.status == "completed":
                    completed_count += 1
                else:
                    failed_count += 1
                await record_cli_download(
                    ctx.settings,
                    video=med if med is not None else src,
                    outcome=outcome,
                    quality=eff_q if med is not None else None,
                    origin_url=url,
                    origin_name=display_name,
                )
            except Exception as error:
                failed_count += 1
                await ctx.report(
                    error,
                    "download scraped item",
                    "src.cli.flows.scrape.handle_scrape_profile",
                    source_url=url,
                )
                if med is not None:
                    await record_cli_download(
                        ctx.settings,
                        video=med,
                        outcome="failed",
                        origin_url=url,
                        origin_name=display_name,
                    )
            finally:
                progress.remove_task(current_task)
                progress.advance(overall_task)

    print_queue_summary(
        ctx.console, "Queue Summary",
        completed=completed_count, failed=failed_count, total=len(selected_items),
    )
