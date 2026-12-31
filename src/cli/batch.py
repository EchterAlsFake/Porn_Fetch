"""CLI entry point, invocation settings and headless services."""
from __future__ import annotations

import argparse
import asyncio
import sys
from contextlib import AsyncExitStack
from pathlib import Path

from src.licensing.service import create_license_service, rejection_notice
from src.shared.error_reporting import redact_log_text
from src.shared.file_io import run_worker
from src.shared.legal import legal_document
from src.shared.media_errors import media_failure_kind
from src.shared.tor_transport import configure as configure_tor_transport

from .arguments import build_parser, validate_args
from .batch_downloads import BatchDownloads
from .model_store import ModelStore, ModelStoreError
from .providers import ClientPool
from .reporting import configure_reporting
from .settings import CliSettings, SettingsStore
from .settings_store import SettingsError
from .terminal import terminal_console
from .tracker import close_cli_tracker


def main(argv: list[str] | None = None) -> int:
    import logging

    from src.shared.logging_setup import protect_logs
    logging.basicConfig(level=logging.WARNING)
    protect_logs(logging.getLogger())
    raw_args = sys.argv[1:] if argv is None else argv
    if raw_args[:1] == ["--apply-update"]:
        if len(raw_args) != 4:
            return 2
        from .update_installer import apply_from_helper
        return apply_from_helper(raw_args[1], raw_args[2], raw_args[3])
    parser = build_parser()
    args = parser.parse_args(raw_args)
    validate_args(parser, args)
    try:
        return _dispatch(args, interactive=not raw_args or args.interactive, parser=parser)
    except SettingsError as error:
        terminal_console(stderr=True).print(str(error), markup=False, highlight=False)
        return 1
    except KeyboardInterrupt:
        return 130


def _dispatch(args, *, interactive: bool, parser: argparse.ArgumentParser) -> int:
    if args.command == "self-update":
        from .self_update import run_self_update
        return run_self_update(check_only=args.check, assume_yes=args.yes, channel=args.channel, pq_mode=args.pq_mode)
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
    if interactive:
        from .wizard import run_wizard
        return asyncio.run(run_wizard(args))
    return asyncio.run(run_batch(args))


async def run_stats(settings: CliSettings) -> int:
    """Display PocketBase statistics using the current invocation's settings."""
    from src.database import PocketBaseError

    from .tracker import dashboard_stats, load_cli_history, print_dashboard_stats

    try:
        tracker = await load_cli_history(settings)
        print_dashboard_stats(dashboard_stats(tracker, settings))
        return 0
    except PocketBaseError as exc:
        print("Could not read PocketBase statistics. Check the binary and data directory.", file=sys.stderr)
        if "binary was not found" in str(exc).lower():
            print("Tip: Run with --install-pocketbase to automatically install PocketBase.", file=sys.stderr)
        return 1
    finally:
        await close_cli_tracker()


async def run_batch(args: argparse.Namespace) -> int:
    try:
        return await _run_batch(args)
    except SettingsError as error:
        terminal_console(stderr=True).print(str(error), markup=False, highlight=False)
        return 1
    except ModelStoreError as error:
        print(f"Tracked models: {error}", file=sys.stderr)
        return 1
    except Exception as error:
        print(f"Batch operation failed ({media_failure_kind(error)}). Check settings and file access.", file=sys.stderr)
        return 1


async def _run_batch(args: argparse.Namespace) -> int:
    store = SettingsStore()
    persisted = await run_worker(store.load)
    pq_mode = getattr(args, "pq_mode", None)
    # The installer runs before the pool opens. Apply the invocation override
    # here too, without saving it with consent or the installed binary path.
    configure_tor_transport(persisted.overridden(pq_mode=pq_mode))
    persisted = await configure_reporting(persisted, store, args)

    if getattr(args, "install_pocketbase", False):
        from src.database.installer import install_pocketbase_async
        try:
            print("Checking and installing PocketBase...")
            binary_path, source = await install_pocketbase_async()
            print(f"PocketBase ready ({source}): {binary_path}")
            persisted = await run_worker(store.edit, persisted, pocketbase_binary=str(binary_path))
        except SettingsError:
            raise
        except Exception:
            print("Could not install or verify PocketBase. Check the network and installation directory.", file=sys.stderr)
            return 1

    overrides = {
        "quality": getattr(args, "quality", None),
        "pq_mode": pq_mode,
        "output_path": getattr(args, "output", None),
        "pocketbase_data_path": getattr(args, "pocketbase_data", None),
        "pocketbase_binary": getattr(args, "pocketbase_binary", None),
    }
    for name in ("track_videos", "metadata_export", "metadata_layout", "metadata_genres", "metadata_studio_fallback",
                 "jellyfin_url", "jellyfin_local_root", "jellyfin_server_root"):
        overrides[name] = getattr(args, name, None)
    settings = persisted.overridden(**overrides)
    if getattr(args, "stats", False):
        return await run_stats(settings)

    models = ModelStore()
    for url in getattr(args, "add_model_to_database", []):
        await run_worker(models.add, url, mode=settings.profile_video_mode)
    for url in getattr(args, "remove_model_from_database", []):
        await run_worker(models.remove, url)

    if not any(getattr(args, name, None) for name in (
        "url", "model", "playlist", "resume", "update_pending_urls", "update_models",
        "export_metadata_for", "retry_jellyfin",
    )):
        return 0

    configure_tor_transport(settings)
    cleanup_failed = False

    async def close_service(close):
        # One failed close must neither mask cancellation nor skip the other services.
        nonlocal cleanup_failed
        try:
            await close()
        except Exception:
            cleanup_failed = True
            print("Could not close a batch service cleanly.", file=sys.stderr)

    async with AsyncExitStack() as stack:
        stack.push_async_callback(close_service, close_cli_tracker)
        pool = ClientPool(settings.to_runtime_config(), reporting_enabled=lambda: settings.reporting_enabled)
        stack.push_async_callback(close_service, pool.close)
        license_service = create_license_service(settings)
        stack.push_async_callback(close_service, license_service.close)
        status = await license_service.check(force=True)
        if status.server_rejected:
            print(f"License rejected: {rejection_notice(status.state)}", file=sys.stderr)
        if args.export_metadata_for or args.retry_jellyfin:
            result = await _metadata_actions(args, pool, settings, status.allowed)
        else:
            result = await BatchDownloads(pool, settings, status.allowed, args.ignore_errors).run(args, models)
    return 1 if cleanup_failed else result


async def _metadata_actions(args, pool, settings, premium) -> int:
    import json

    from src.shared.access import require_library_export
    from src.shared.library_export import export_library_bundle, notify_library_export, prepare_existing_export

    try:
        require_library_export(premium)
    except PermissionError:
        print("Media library export requires an active Premium license.", file=sys.stderr)
        return 1
    if args.dry_run and args.retry_jellyfin:
        print("Dry runs cannot send Jellyfin notifications.", file=sys.stderr)
        return 1
    failures = 0

    async def resolve(url):
        return (await pool.resolve(url))[1]

    for index, filename in enumerate(args.export_metadata_for):
        try:
            path = Path(filename).expanduser().resolve()
            url = args.source_url[index] if args.source_url else ""
            metadata, core, options = await prepare_existing_export(path, url, settings, premium=premium, resolve_source=resolve)
            result = await export_library_bundle(path, metadata, options, premium=premium, core=core,
                                                 force=args.replace_metadata, dry_run=args.dry_run,
                                                 notify_settings=settings)
            if args.dry_run:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"Exported library metadata: {path}")
                for warning in result.warnings:
                    print(redact_log_text(warning, hide_urls=True), file=sys.stderr)
                if result.notification_error:
                    print("Metadata was saved. Jellyfin notification failed. Use --retry-jellyfin FILE.", file=sys.stderr)
                    failures += 1
        except Exception as error:
            print(f"Metadata export {index + 1} failed ({media_failure_kind(error)}). Check the file and source.", file=sys.stderr)
            failures += 1
        if failures and not args.ignore_errors:
            return 1
    for filename in args.retry_jellyfin:
        try:
            path = Path(filename).expanduser().resolve()
            await notify_library_export(path, settings, premium=premium)
            print(f"Jellyfin notified: {path}")
        except Exception:
            print("Jellyfin notification failed. Check Premium access, server settings, API key and path mapping.", file=sys.stderr)
            failures += 1
            if not args.ignore_errors:
                return 1
    return 1 if failures else 0
