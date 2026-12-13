"""Argument parsing and headless CLI execution."""
from __future__ import annotations

import argparse
import asyncio
import sys
from contextlib import aclosing
from pathlib import Path
from typing import Any

from src.licensing.service import create_license_service, rejection_notice
from src.shared.access import download_parallelism, public_collection_items
from src.shared.error_reporting import ERROR_REPORT_CONSENT_VERSION, report_exception
from src.shared.legal import legal_document
from src.shared.media import select_allowed_quality
from src.shared.post_quantum import PQ_MODES
from src.shared.tor_transport import configure as configure_tor_transport

from .concurrency import bounded_map
from .downloads import DownloadController, PausedStore, download_gallery, download_video
from .media import prepare_video
from .model_store import ModelStore
from .output import output_path_for
from .providers import PROVIDER_MODULES, ClientPool, ContentKind, route_url
from .settings import CliSettings, SettingsStore, prompt_error_reporting_consent
from .tracker import close_cli_tracker, record_cli_download

ACTION_DESTINATIONS = {
    "url", "model", "playlist", "add_model_to_database", "remove_model_from_database",
    "update_pending_urls", "update_models", "test_mode", "test_downloads", "resume",
    "info", "quality", "output", "stats",
    "export_metadata_for", "retry_jellyfin",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="Porn_Fetch_CLI.py",
        description="Porn Fetch terminal application and batch downloader. Keyword search is unavailable for legal reasons.",
    )
    parser.add_argument("command", nargs="?", choices=["self-update"], help="update a standalone CLI build")
    parser.add_argument("--channel", choices=("stable", "beta"), help="update channel for this self-update invocation")
    parser.add_argument("--check", action="store_true", help="check for a signed CLI update without installing it")
    parser.add_argument("--yes", action="store_true", help="install a CLI update without a confirmation prompt")
    parser.add_argument("--batch", action="store_true", help="force headless compatibility mode")
    parser.add_argument("--interactive", "-i", action="store_true", help="launch interactive terminal wizard")
    parser.add_argument("--info", action="store_true", help="show CLI usage and supported content types")
    parser.add_argument("--license", action="store_true", help="show the application source license")
    parser.add_argument("--third-party-notices", action="store_true", help="show the bundled third-party notice inventory")
    parser.add_argument("--test-mode", action="store_true", help="run comprehensive CLI self-test with every URL across all supported sites")
    parser.add_argument("--test-downloads", action="store_true", help="opt-in to a live sample download during test mode; the test helper offers separate pause/resume and cleanup workflows")
    parser.add_argument("--resume", action="store_true", help="resume all paused downloads from previous sessions")
    parser.add_argument("--stats", action="store_true", help="display PocketBase download statistics and exit")
    parser.add_argument(
        "--track-downloads", "--track-videos",
        dest="track_videos",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="enable or disable PocketBase download tracking",
    )
    parser.add_argument("--pocketbase-data", dest="pocketbase_data", help="custom PocketBase data directory path")
    parser.add_argument("--pocketbase-binary", dest="pocketbase_binary", help="custom PocketBase binary path")
    parser.add_argument(
        "--install-pocketbase",
        action="store_true",
        help="auto-detect PATH or download and install PocketBase binary",
    )
    parser.add_argument("--filter", help="filter specific test names or URLs when running in test mode")
    parser.add_argument("--url", action="append", default=[], help="video or album URL (repeatable)")
    parser.add_argument("--model", "--profile", dest="model", action="append", default=[], help="profile URL (repeatable)")
    parser.add_argument("--playlist", "--collection", dest="playlist", action="append", default=[], help="collection URL (repeatable)")
    parser.add_argument("--pq-mode", choices=PQ_MODES,
                        help="post-quantum key exchange for this invocation only (use Settings for interactive mode)")
    parser.add_argument("--quality", help="quality override for this invocation")
    parser.add_argument("--output", help="output directory override for this invocation")
    parser.add_argument("--metadata-export", choices=["off", "jellyfin"], help="Premium media library export")
    parser.add_argument("--metadata-layout", choices=["alongside", "scene-folder"], help="layout for new downloads")
    parser.add_argument("--metadata-genres", action=argparse.BooleanOptionalAction, default=None, help="map source categories to genres")
    parser.add_argument("--metadata-studio-fallback", action=argparse.BooleanOptionalAction, default=None, help="use credited providers/channels as studios")
    parser.add_argument("--export-metadata-for", action="append", default=[], metavar="FILE", help="export metadata for an existing file without downloading media (repeatable)")
    parser.add_argument("--source-url", action="append", default=[], help="original video URL for each metadata-only file; omit to regenerate saved JSON")
    parser.add_argument("--dry-run", action="store_true", help="preview metadata-only export without writing files")
    parser.add_argument("--replace-metadata", action="store_true", help="explicitly replace edited sidecars during metadata-only export")
    parser.add_argument("--retry-jellyfin", action="append", default=[], metavar="FILE", help="notify Jellyfin about a previously exported file without rewriting metadata")
    parser.add_argument("--jellyfin-url", help="optional Jellyfin server URL; API key comes from PORNFETCH_JELLYFIN_API_KEY")
    parser.add_argument("--jellyfin-local-root", help="local media root")
    parser.add_argument("--jellyfin-server-root", help="media root as seen by Jellyfin")
    parser.add_argument("--auto-process", "--auto_process", dest="auto_process", action="store_true", help="download every discovered item")
    parser.add_argument("--ignore-errors", "--ignore_errors", dest="ignore_errors", action="store_true", help="continue after a failed item")
    parser.add_argument(
        "--error-reporting",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="save your choice for private GlitchTip errors and 1% sampling of video lookup duration",
    )
    parser.add_argument("--error-reporting-full-traceback", action=argparse.BooleanOptionalAction, default=None,
                        help="explicitly include or exclude Python tracebacks and video URLs in reports")
    parser.add_argument("--add-model-to-database", action="append", default=[], metavar="URL")
    parser.add_argument("--remove-model-from-database", action="append", default=[], metavar="URL")
    parser.add_argument("--update-pending-urls", action="store_true")
    parser.add_argument("--update-models", action="store_true")
    return parser


def has_action(args: argparse.Namespace) -> bool:
    return bool(args.batch or any(getattr(args, name, None) for name in ACTION_DESTINATIONS))


def main(argv: list[str] | None = None) -> int:
    import logging

    from src.shared.logging_setup import protect_logs
    logging.basicConfig(level=logging.WARNING)
    protect_logs(logging.getLogger())
    raw_args = sys.argv[1:] if argv is None else argv
    if raw_args[:1] == ["--apply-update"]:
        if len(raw_args) != 3:
            return 2
        from .self_update import apply_from_helper
        return apply_from_helper(raw_args[1], raw_args[2])
    parser = build_parser()
    args = parser.parse_args(raw_args)
    if args.source_url and len(args.source_url) != len(args.export_metadata_for):
        parser.error("Provide one --source-url for each --export-metadata-for file, or omit URLs to use saved metadata")
    if (args.dry_run or args.replace_metadata) and not args.export_metadata_for:
        parser.error("--dry-run and --replace-metadata require --export-metadata-for")
    if (args.export_metadata_for or args.retry_jellyfin) and (args.url or args.model or args.playlist or args.resume):
        parser.error("Run metadata-only operations separately from downloads")
    if args.interactive and args.pq_mode:
        parser.error("Choose post-quantum key exchange in interactive Settings, or use --pq-mode with a batch action")
    if args.command == "self-update":
        from .self_update import run_self_update
        return run_self_update(check_only=args.check, assume_yes=args.yes, channel=args.channel, pq_mode=args.pq_mode)
    if args.check or args.yes or args.channel:
        parser.error("--check, --yes and --channel require self-update")
    if args.info:
        parser.print_help()
        return 0
    if args.license:
        print(legal_document("LICENSE"))
        return 0
    if args.third_party_notices:
        print(legal_document("THIRD_PARTY_NOTICES.md"))
        return 0
    if args.test_mode:
        from .selftest import run_cli_self_test
        return asyncio.run(run_cli_self_test(
            filter_pattern=getattr(args, "filter", None),
            pq_mode=args.pq_mode,
            include_downloads=getattr(args, "test_downloads", False),
        ))
    if getattr(args, "stats", False):
        return asyncio.run(run_stats(args))

    is_interactive = getattr(args, "interactive", False) or len(raw_args) == 0

    if is_interactive:
        from .wizard import run_wizard
        return asyncio.run(run_wizard(args))

    return asyncio.run(run_batch(args))


async def run_stats(args: argparse.Namespace) -> int:
    """Display PocketBase download statistics and exit."""
    store = SettingsStore()
    persisted = store.load().overridden(pq_mode=getattr(args, "pq_mode", None))
    configure_tor_transport(persisted)
    overrides: dict[str, Any] = {}
    if getattr(args, "pocketbase_data", None):
        overrides["pocketbase_data_path"] = args.pocketbase_data
    if getattr(args, "pocketbase_binary", None):
        overrides["pocketbase_binary"] = args.pocketbase_binary
    if overrides:
        persisted = persisted.overridden(**overrides)

    from src.database import PocketBaseError, PocketBaseTracker

    from .tracker import print_dashboard_stats
    tracker = PocketBaseTracker(
        data_path=persisted.pocketbase_data_path,
        enabled=True,
        binary_path=persisted.pocketbase_binary or None,
        legacy_sqlite_path=persisted.legacy_database_path,
    )
    try:
        await tracker.start()
        stats = tracker.get_dashboard_stats()
        print_dashboard_stats(stats)
        return 0
    except PocketBaseError as exc:
        print(f"PocketBase error: {exc}", file=sys.stderr)
        if "binary was not found" in str(exc).lower():
            print("Tip: Run with --install-pocketbase to automatically install PocketBase.", file=sys.stderr)
        return 1
    finally:
        await tracker.close()


def offline_self_test() -> int:
    """Packaged-build smoke test: no sessions, DNS, credentials or downloads."""
    examples = {
        "pornhub": "https://www.pornhub.com/view_video.php?viewkey=test",
        "eporner": "https://www.eporner.com/hd-porn/test/title/",
        "xnxx": "https://www.xnxx.com/video-test/title",
        "xvideos": "https://www.xvideos.com/video.test/title",
        "xhamster": "https://xhamster.com/videos/title-test",
        "spankbang": "https://spankbang.com/test/video/title",
        "youporn": "https://www.youporn.com/watch/123/title/",
        "beeg": "https://beeg.com/-123",
        "porntrex": "https://www.porntrex.com/video/123/title/",
        "xfreehd": "https://xfreehd.com/video/123/title",
        "redtube": "https://www.redtube.com/123",
        "thumbzilla": "https://www.thumbzilla.com/watch/123/title",
        "tube8": "https://www.tube8.com/porn-video/123/title/",
        "empflix": "https://www.empflix.com/amateur-porn/example/video123",
        "tnaflix": "https://www.tnaflix.com/amateur-porn/example/video123",
        "bellesa": "https://www.bellesa.co/videos/7054",
        "youjizz": "https://www.youjizz.com/videos/video-55374481.html",
        "porn": "https://www.porn.com/scene/208974141",
        "porndoe": "https://porndoe.com/watch/pd4y7n5e2j8r",
        "pornhat": "https://www.pornhat.com/video/armani-black-wants-her-husband-s-friend-deep-inside/",
    }
    examples["redgifs"] = "https://www.redgifs.com/watch/hotpinkacrobatickitfox"
    assert set(PROVIDER_MODULES) == set(examples)
    assert all(route_url(url).provider == provider for provider, url in examples.items())
    settings = CliSettings()
    settings.validate()
    assert select_allowed_quality("best", [360, 720, 1080], False) == "720"
    assert route_url("https://xfreehd.com/album/123/example").kind == ContentKind.GALLERY
    print("Porn Fetch CLI offline self-test passed")
    return 0


async def run_batch(args: argparse.Namespace) -> int:
    store = SettingsStore()
    persisted = store.load()
    pq_mode = getattr(args, "pq_mode", None)
    # The installer runs before the pool opens. Apply the invocation override
    # here too, without saving it with consent or the installed binary path.
    configure_tor_transport(persisted.overridden(pq_mode=pq_mode))
    explicit_reporting_choice = getattr(args, "error_reporting", None)
    traceback_choice = getattr(args, "error_reporting_full_traceback", None)
    if explicit_reporting_choice is not None or traceback_choice is not None:
        persisted = persisted.overridden(
            error_reporting=(explicit_reporting_choice if explicit_reporting_choice is not None
                             else persisted.error_reporting or traceback_choice is True),
            error_reporting_full_traceback=(traceback_choice if traceback_choice is not None
                                            else persisted.error_reporting_full_traceback),
            error_reporting_decided=True,
            error_reporting_consent_version=ERROR_REPORT_CONSENT_VERSION,
        )
        store.save(persisted)
    elif not persisted.error_reporting_decided:
        if sys.stdin.isatty() and sys.stderr.isatty():
            persisted = await prompt_error_reporting_consent(persisted, store)
        else:
            print(
                "Error reporting is disabled because no consent choice has been saved. "
                "Use --error-reporting or --no-error-reporting to save a choice.",
                file=sys.stderr,
            )

    if getattr(args, "install_pocketbase", False):
        from src.database.installer import install_pocketbase, verify_pocketbase_binary
        try:
            print("Checking and installing PocketBase...")
            binary_path, source = install_pocketbase()
            version = verify_pocketbase_binary(binary_path)
            print(f"PocketBase ready ({source}): {binary_path} ({version})")
            persisted = persisted.overridden(pocketbase_binary=str(binary_path))
            store.save(persisted)
            has_other_actions = bool(
                getattr(args, "url", None)
                or getattr(args, "model", None)
                or getattr(args, "playlist", None)
                or getattr(args, "resume", False)
                or getattr(args, "stats", False)
            )
            if not has_other_actions:
                return 0
        except Exception as exc:
            print(f"Failed to install PocketBase: {exc}", file=sys.stderr)
            return 1

    overrides: dict[str, Any] = {
        "quality": args.quality,
        "pq_mode": pq_mode,
        "output_path": args.output,
    }
    for name in ("metadata_export", "metadata_layout", "metadata_genres", "metadata_studio_fallback",
                 "jellyfin_url", "jellyfin_local_root", "jellyfin_server_root"):
        if getattr(args, name, None) is not None:
            overrides[name] = getattr(args, name)
    if getattr(args, "track_videos", None) is not None:
        overrides["track_videos"] = args.track_videos
    if getattr(args, "pocketbase_data", None):
        overrides["pocketbase_data_path"] = args.pocketbase_data
    if getattr(args, "pocketbase_binary", None):
        overrides["pocketbase_binary"] = args.pocketbase_binary
    settings = persisted.overridden(**{k: v for k, v in overrides.items() if v is not None})
    models = ModelStore()
    for url in args.add_model_to_database:
        models.add(url)
    for url in args.remove_model_from_database:
        models.remove(url)

    configure_tor_transport(settings)
    pool = ClientPool(settings.to_runtime_config(), reporting_enabled=lambda: settings.error_reporting)
    license_service = create_license_service(settings)
    failures = 0
    try:
        license_status = await license_service.check(force=True)
        settings.parallel_downloads = download_parallelism(settings.parallel_downloads, license_status.allowed)
        if license_status.server_rejected:
            print(f"License rejected: {rejection_notice(license_status.state)}", file=sys.stderr)

        if getattr(args, "export_metadata_for", None) or getattr(args, "retry_jellyfin", None):
            return await _metadata_actions(args, pool, settings, license_status.allowed)

        if getattr(args, "resume", False):
            paused_items = PausedStore().load()
            if paused_items:
                print(f"Found {len(paused_items)} paused download(s). Resuming...")
                for item in paused_items:
                    url = item.get("url")
                    target = item.get("target")
                    quality = item.get("quality", settings.quality)
                    if url:
                        ok = await _download_url(
                            pool, url, settings, license_status.allowed,
                            target_override=target, quality_override=quality,
                        )
                        if not ok:
                            failures += 1
            else:
                print("No paused downloads found to resume.")

        if args.update_pending_urls:
            for model_url, _ in models.models():
                failures += await _scan_model(pool, models, model_url, settings, args.ignore_errors, license_status.allowed)
        if args.update_models and not license_status.allowed:
            print("Downloading tracked-model queues requires an active premium license. Use a model URL for a free 5-video preview.", file=sys.stderr)
            failures += 1
        if args.update_models and license_status.allowed:
            for model_url, state in models.models():
                pending = list(state["pending"])
                outcomes = await _download_many(pool, pending, settings, license_status.allowed)
                await asyncio.to_thread(
                    models.mark_downloaded_many, model_url,
                    [url for url, outcome in zip(pending, outcomes) if outcome],
                )
                failures += sum(not outcome for outcome in outcomes)

        direct_outcomes = await _download_many(pool, args.url, settings, license_status.allowed)
        for outcome in direct_outcomes:
            if not outcome:
                failures += 1
                if not args.ignore_errors:
                    break
        for source_url in [*args.model, *args.playlist]:
            try:
                prepared = []
                provider = route_url(source_url).provider
                if not license_status.allowed:
                    print("Free bulk preview: loading only the first 5 videos. Activate a premium license for the full collection.")
                stream = public_collection_items(pool.media_stream(source_url, pages=5), license_status.allowed)
                async with aclosing(stream):
                    async for source in stream:
                        prepared.append(await prepare_video(source, provider))
                        if len(prepared) >= settings.result_limit:
                            break
                async def dispatch(media):
                    if settings.processing_delay:
                        await asyncio.sleep(settings.processing_delay)
                    return await _download_prepared(media, settings, license_status.allowed)
                for outcome in await bounded_map(prepared, dispatch, settings.parallel_downloads):
                    if not outcome:
                        failures += 1
                        if not args.ignore_errors:
                            break
            except Exception as error:
                failures += 1
                report_id = await report_exception(
                    error,
                    operation="scrape profile or collection",
                    location="src.cli.batch.run_batch",
                    context={"source_url": source_url},
                    enabled=settings.error_reporting,
                    include_traceback=settings.error_reporting_full_traceback,
                )
                print(f"Failed: {source_url}: {error} [error {report_id}]", file=sys.stderr)
                if not args.ignore_errors:
                    break
    finally:
        await license_service.close()
        await pool.close()
        await close_cli_tracker()
    return 1 if failures else 0


async def _download_many(
    pool: ClientPool, urls: list[str], settings: CliSettings, premium: bool,
) -> list[bool]:
    async def dispatch(url: str) -> bool:
        if settings.processing_delay:
            await asyncio.sleep(settings.processing_delay)
        return await _download_url(pool, url, settings, premium)

    return await bounded_map(urls, dispatch, download_parallelism(settings.parallel_downloads, premium))


async def _scan_model(
    pool: ClientPool, store: ModelStore, model_url: str,
    settings: CliSettings, ignore_errors: bool, premium: bool = False,
) -> int:
    urls: list[str] = []
    try:
        stream = public_collection_items(pool.media_stream(model_url, pages=5), premium)
        async with aclosing(stream):
            async for video in stream:
                url = getattr(video, "url", None)
                if url:
                    urls.append(str(url))
                if len(urls) >= settings.result_limit:
                    break
        store.update_pending(model_url, urls)
        return 0
    except Exception as error:
        report_id = await report_exception(
            error,
            operation="scan tracked model",
            location="src.cli.batch._scan_model",
            context={"model_url": model_url},
            enabled=settings.error_reporting,
            include_traceback=settings.error_reporting_full_traceback,
        )
        print(f"Failed to scan {model_url}: {error} [error {report_id}]", file=sys.stderr)
        if not ignore_errors:
            raise
        return 1


async def _metadata_actions(args, pool, settings, premium) -> int:
    import json

    from src.shared.access import require_library_export
    from src.shared.jellyfin import notify_jellyfin
    from src.shared.library_export import export_library_bundle, prepare_existing_export

    failures = 0

    async def resolve(url):
        return (await pool.resolve(url))[1]

    for index, filename in enumerate(args.export_metadata_for):
        try:
            path = Path(filename).expanduser().resolve()
            url = args.source_url[index] if args.source_url else ""
            metadata, core, options = await prepare_existing_export(path, url, settings, premium=premium, resolve_source=resolve)
            result = await export_library_bundle(path, metadata, options, premium=premium, core=core,
                                                 force=args.replace_metadata, dry_run=args.dry_run)
            if args.dry_run:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"Exported library metadata: {path}")
                for warning in result.warnings:
                    print(warning, file=sys.stderr)
                if settings.jellyfin_url:
                    try:
                        await notify_jellyfin(path, settings)
                    except Exception:
                        print("Metadata was saved; Jellyfin notification failed. Use --retry-jellyfin FILE.", file=sys.stderr)
                        failures += 1
        except Exception as error:
            print(f"Metadata export failed: {error}", file=sys.stderr)
            failures += 1
    for filename in args.retry_jellyfin:
        try:
            require_library_export(premium)
            path = Path(filename).expanduser().resolve()
            if not path.is_file():
                raise ValueError("The completed video file was not found")
            await notify_jellyfin(path, settings)
            print(f"Jellyfin notified: {path}")
        except Exception:
            print("Jellyfin notification failed. Check Premium access, server settings, API key and path mapping.", file=sys.stderr)
            failures += 1
    return 1 if failures else 0


async def _download_url(
    pool: ClientPool,
    url: str,
    settings: CliSettings,
    premium: bool,
    *,
    target_override: Path | str | None = None,
    quality_override: str | int | None = None,
    controller: DownloadController | None = None,
) -> bool:
    try:
        route, source = await pool.resolve(url)
        if route.kind == ContentKind.GALLERY:
            ctrl = controller or DownloadController(
                url=url, target=target_override or settings.output_path, kind="gallery", provider=route.provider,
            )
            try:
                result = await download_gallery(
                    source, target_override or settings.output_path, concurrency=settings.videos_concurrency,
                    controller=ctrl,
                    progress=lambda value: _print_progress(url, value),
                )
            except (KeyboardInterrupt, asyncio.CancelledError):
                ctrl.pause()
                print(f"\nPaused gallery: {url} (resume later with --resume)")
                return False

            if result.status not in {"completed", "cancelled", "paused"}:
                await report_exception(
                    RuntimeError(f"Gallery downloader returned status {result.status}"),
                    operation="download gallery",
                    location="src.cli.batch._download_url",
                    context={"source_url": url, "provider": route.provider},
                    enabled=settings.error_reporting,
                    include_traceback=settings.error_reporting_full_traceback,
                )
            await record_cli_download(
                settings,
                video=source,
                outcome=result,
                target=target_override or settings.output_path,
                origin_url=url,
            )
            return result.status == "completed"
        media = await prepare_video(source, route.provider)
        return await _download_prepared(
            media, settings, premium,
            target_override=target_override,
            quality_override=quality_override,
            controller=controller,
        )
    except Exception as error:
        report_id = await report_exception(
            error,
            operation="resolve and download URL",
            location="src.cli.batch._download_url",
            context={"video_url": url},
            enabled=settings.error_reporting,
            include_traceback=settings.error_reporting_full_traceback,
        )
        print(f"Failed: {url}: {error} [error {report_id}]", file=sys.stderr)
        return False


async def _download_prepared(
    media,
    settings: CliSettings,
    premium: bool,
    *,
    target_override: Path | str | None = None,
    quality_override: str | int | None = None,
    controller: DownloadController | None = None,
) -> bool:
    pref_quality = quality_override or settings.quality
    quality = select_allowed_quality(pref_quality, media.qualities, premium)
    if not quality:
        quality = pref_quality if premium else select_allowed_quality("720", media.qualities, False)
    if not quality:
        print(f"No permitted quality is available for {media.title}", file=sys.stderr)
        return False
    target = Path(target_override) if target_override else output_path_for(media, settings, premium=premium)

    ctrl = controller or DownloadController(
        url=getattr(media, "url", None),
        target=target,
        title=media.title,
        quality=quality,
        kind="video",
    )
    try:
        result = await download_video(
            media.source_video, target, quality, settings, has_premium=premium,
            available_qualities=media.qualities,
            controller=ctrl,
            progress=lambda value: _print_progress(media.title, value),
            metadata=media,
        )
    except (KeyboardInterrupt, asyncio.CancelledError):
        ctrl.pause()
        print(f"\nPaused: {media.title} (resume later with --resume)")
        return False

    print(f"\n{result.status}: {media.title}")
    await record_cli_download(
        settings,
        video=media,
        outcome=result,
        target=target,
        quality=quality,
        origin_url=getattr(media, "origin_iterator_url", None) or getattr(media, "url", None),
    )
    if result.status not in {"completed", "cancelled", "paused"}:
        await report_exception(
            RuntimeError(f"Downloader returned status {result.status}"),
            operation="download prepared video",
            location="src.cli.batch._download_prepared",
            context={
                "video_url": getattr(media, "url", None),
                "provider": type(getattr(media, "source_video", None)).__module__,
                "quality": quality,
            },
            enabled=settings.error_reporting,
            include_traceback=settings.error_reporting_full_traceback,
        )
    return result.status == "completed"


def _print_progress(label: str, value: int | None) -> None:
    shown = "…" if value is None else f"{value}%"
    print(f"\r{label}: {shown}", end="", flush=True)
