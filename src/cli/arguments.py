"""Command-line syntax and validation before opening services or changing settings."""
from __future__ import annotations

import argparse

from src.shared.post_quantum import PQ_MODES
from src.shared.version import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="Porn_Fetch_CLI.py",
        description="Porn Fetch terminal application and batch downloader. Keyword search is unavailable for legal reasons.",
    )
    parser.add_argument("--version", "-v", action="version", version=f"Porn Fetch {__version__}")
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
    parser.add_argument("--auto-process", "--auto_process", dest="auto_process", action="store_true", help="compatibility flag for --model and --playlist (already automatic)")
    parser.add_argument("--ignore-errors", "--ignore_errors", dest="ignore_errors", action="store_true", help="continue after failures and exit with status 1 if any occurred")
    parser.add_argument(
        "--error-reporting",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="save your choice for private GlitchTip errors and 1%% sampling of video lookup duration",
    )
    parser.add_argument("--error-reporting-full-traceback", action=argparse.BooleanOptionalAction, default=None,
                        help="include or exclude sanitized Python tracebacks in reports")
    parser.add_argument("--add-model-to-database", action="append", default=[], metavar="URL")
    parser.add_argument("--remove-model-from-database", action="append", default=[], metavar="URL")
    parser.add_argument("--update-pending-urls", action="store_true")
    parser.add_argument("--update-models", action="store_true")
    return parser


def validate_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    # BooleanOptionalAction can be explicitly false. Comparing with the default
    # distinguishes a supplied --no-* option from an omitted one.
    given = {key for key, value in vars(args).items() if value != parser.get_default(key)}

    def only(mode, *allowed):
        extra = given.difference(allowed)
        if extra:
            option = sorted(extra)[0].replace("_", "-")
            parser.error(f"{mode} cannot be combined with --{option}")

    if args.command:
        only("self-update", "command", "check", "yes", "channel", "pq_mode")
        return
    if args.check or args.yes or args.channel:
        parser.error("--check, --yes and --channel require self-update")
    for mode in ("info", "license", "third_party_notices"):
        if mode in given:
            only("--" + mode.replace("_", "-"), mode)
            return
    for option in ("quality", "output"):
        value = getattr(args, option)
        if value is not None and not value.strip():
            parser.error(f"--{option} cannot be blank")
    if args.interactive:
        only("--interactive", "interactive", "quality", "output", "error_reporting")
        return
    if args.test_mode:
        only("--test-mode", "test_mode", "test_downloads", "filter", "pq_mode", "batch")
        return
    if args.filter is not None or args.test_downloads:
        parser.error("--filter and --test-downloads require --test-mode")
    if args.install_pocketbase and args.pocketbase_binary:
        parser.error("Choose either --install-pocketbase or --pocketbase-binary")
    if args.stats:
        only("--stats", "stats", "batch", "pocketbase_binary", "pocketbase_data", "install_pocketbase", "pq_mode")
        return

    if args.source_url and len(args.source_url) != len(args.export_metadata_for):
        parser.error("Provide one --source-url per --export-metadata-for file, or omit URLs to use saved metadata")
    if (args.dry_run or args.replace_metadata) and not args.export_metadata_for:
        parser.error("--dry-run and --replace-metadata require --export-metadata-for")
    if args.dry_run and args.retry_jellyfin:
        parser.error("--dry-run cannot send notifications with --retry-jellyfin")
    reporting = {"error_reporting", "error_reporting_full_traceback"}
    library = {"metadata_export", "metadata_layout", "metadata_genres", "metadata_studio_fallback"}
    jellyfin = {"jellyfin_url", "jellyfin_local_root", "jellyfin_server_root"}
    if args.export_metadata_for or args.retry_jellyfin:
        only("Metadata-only operations", "export_metadata_for", "source_url", "dry_run", "replace_metadata",
             "retry_jellyfin", "batch", "pq_mode", "ignore_errors", *reporting, *jellyfin,
             *(library if args.export_metadata_for else ()))
        return

    if args.auto_process and not (args.model or args.playlist):
        parser.error("--auto-process requires --model or --playlist")
    downloads = args.url or args.model or args.playlist or args.resume or args.update_models
    if not downloads and given.intersection(library | jellyfin | {
        "quality", "output", "track_videos", "pocketbase_data", "pocketbase_binary",
    }):
        parser.error("Specify a download or export action for these options")
    if not downloads and not args.update_pending_urls:
        if args.ignore_errors:
            parser.error("--ignore-errors requires a download, scan or metadata action")
        if not (given.intersection(reporting) or args.install_pocketbase or args.add_model_to_database
                or args.remove_model_from_database or not given):
            parser.error("Specify a batch action, or run without arguments for interactive mode")
