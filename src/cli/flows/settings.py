"""Interactive application settings and schema-2 licensing flows."""
from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from rich.text import Text

from src.database.installer import (
    DEFAULT_POCKETBASE_VERSION,
    check_system_path,
    install_pocketbase_async,
    resolve_platform,
    verify_pocketbase_binary,
)
from src.licensing import LicenseStatus
from src.licensing.service import GUEST_NOTICE, local_license_date, operation_error, rejection_notice
from src.shared.dns_providers import DOH_PROVIDERS
from src.shared.download_options import RESOLUTIONS
from src.shared.errors import SNILeak
from src.shared.file_io import run_worker
from src.shared.media import quality_requires_premium
from src.shared.tor_transport import ALL_TRAFFIC_NOTICE

from .. import prompts as questionary
from ..settings import CliSettings, prompt_error_reporting_consent
from ..terminal import Panel, Table
from .context import WizardContext
from .ui import WIZARD_STYLE, print_error, print_screen, print_success

SETTINGS_METADATA: dict[str, tuple[str, str]] = {
    "update_channel": ("Updates", "Stable releases only, or the newest Beta/Stable release. Switching never downgrades."),
    # Video
    "quality": ("Video", "Preferred download quality (best, 1080, 720, worst)"),
    "output_path": ("Video", "Output directory for media files"),
    "path_template": ("Video", "Naming template for media files ($title, $author, $video_id)"),
    "result_limit": ("Video", "Max profile or playlist result count"),
    "skip_existing": ("Video", "Skip downloads if file exists"),
    "write_metadata": ("Video", "Embed metadata tags in downloaded MP4 files"),
    "metadata_export": ("Video", "Premium library export: off or jellyfin"),
    "metadata_layout": ("Video", "Library layout: alongside or scene-folder"),
    "metadata_genres": ("Video", "Export source categories as Jellyfin genres"),
    "metadata_studio_fallback": ("Video", "Use credited providers/publishers/channels as studios"),
    "jellyfin_url": ("Video", "Optional Jellyfin server URL (API key: PORNFETCH_JELLYFIN_API_KEY)"),
    "jellyfin_local_root": ("Video", "Local media root for Jellyfin path mapping"),
    "jellyfin_server_root": ("Video", "Media root as seen by Jellyfin"),
    "profile_video_mode": ("Video", "Scrape mode: videos, uploads, or both"),
    "locale": ("Video", "Preferred language / locale (e.g. en-US, de-DE)"),
    "strict_language": ("Video", "Strictly enforce language headers"),
    # Performance
    "parallel_downloads": ("Performance", "Simultaneous active downloads"),
    "download_workers": ("Performance", "Concurrent chunk/segment workers"),
    "timeout": ("Performance", "Network request timeout (seconds)"),
    "request_attempts": ("Performance", "Number of request retry attempts"),
    "bandwidth_limit_mb": ("Performance", "Bandwidth speed limit in MB/s (0 = unlimited)"),
    "processing_delay": ("Performance", "Delay between dispatches (seconds)"),
    # Network / Privacy
    "proxy": ("Network", "Proxy for external requests outside Tor. HTTPS encrypts the link to the proxy."),
    "pq_mode": ("Network", "Hybrid TLS key exchange for external HTTPS and encrypted DNS. Strict blocks unsupported sites, proxies and onion services."),
    "service_transport": ("Network", "Tor routing: direct, tor (updates/licensing), tor_all (all app traffic)"),
    "http_version": ("Network", "HTTP protocol version (v1, v2, v3)"),
    "ip_preference": ("Network", "IP version preference (auto, ipv4, ipv6)"),
    "impersonation": ("Network", "TLS fingerprint impersonation (chrome, safari)"),
    "dns_over_https": ("Network", "Use DNS-over-HTTPS resolver"),
    "verify_ssl": ("Network", "Verify TLS/SSL certificates"),
    "require_protected_connection": ("Network", "Stop external traffic unless using Tor for all traffic, an explicit proxy or a bound interface with encrypted DNS."),
    # Logging
    "log_level": ("Logging", "Logging verbosity (DEBUG, INFO, WARNING, ERROR)"),
    "debug": ("Logging", "Enable detailed diagnostic logs"),
    # Database / Tracking
    "track_videos": ("Database", "Enable PocketBase download tracking & statistics"),
    "pocketbase_data_path": ("Database", "Directory for PocketBase database files"),
    "pocketbase_binary": ("Database", "Custom PocketBase executable path (leave empty for auto-detect)"),
}


# Keys are unchanged. Internal consent fields remain visible but cannot be edited
# independently of the disclosure that owns them.
SETTINGS_METADATA.update({
    "request_delay": ("Performance", "Delay between requests in seconds"),
    "retry_initial_delay": ("Performance", "Initial retry delay in seconds"),
    "retry_max_delay": ("Performance", "Maximum retry delay in seconds"),
    "retry_multiplier": ("Performance", "Backoff multiplier between retries"),
    "retry_jitter": ("Performance", "Random retry delay adjustment"),
    "pages_concurrency": ("Performance", "Concurrent listing pages"),
    "videos_concurrency": ("Performance", "Concurrent video metadata requests"),
    "response_cache_mb": ("Cache", "Maximum response cache size in MB"),
    "response_cache_ttl": ("Cache", "Response cache lifetime in seconds"),
    "segment_cache_mb": ("Cache", "Maximum segment cache size in MB"),
    "segment_cache_ttl": ("Cache", "Segment cache lifetime in seconds"),
    "proxy_ca_file": ("Network", "Trusted CA file (PEM) for this HTTPS proxy only. Leave empty for default trust."),
    "proxy_auth": ("Network", "Proxy authentication credentials; hidden in lists"),
    "custom_ja3": ("Network", "Custom JA3 TLS fingerprint, empty to use impersonation"),
    "interface": ("Network", "Network interface to bind, empty for automatic"),
    "doh_endpoint": ("Network", "New profiles use Applied Privacy. For custom resolver names append #IP to the HTTPS URL."),
    "trust_environment": ("Network", "Use environment proxies and CA bundles. NO_PROXY allows direct connections."),
    "require_ech": ("Network", "Require ECH and encrypted DNS for media. Unsupported sites and custom proxies fail. All-traffic Tor takes priority."),
    "encrypted_client_hello": ("Network", "Enable encrypted TLS ClientHello when supported"),
    "error_reporting": ("Logging", "Choose Off, Basic or Full private error reports with the full disclosure"),
    "error_reporting_full_traceback": ("Logging", "Full reports include filtered tracebacks without video URLs or messages"),
    "error_reporting_decided": ("Logging", "Read only: whether an explicit reporting choice has been saved"),
    "error_reporting_consent_version": ("Logging", "Read only: disclosure version recorded with the reporting choice"),
    "legacy_database_path": ("Database", "Legacy database path retained for configuration compatibility"),
})
for _key in ("metadata_export", "metadata_layout", "metadata_genres", "metadata_studio_fallback",
             "jellyfin_url", "jellyfin_local_root", "jellyfin_server_root"):
    SETTINGS_METADATA[_key] = ("Library export", SETTINGS_METADATA[_key][1])

SETTING_NAMES = {
    "quality": "Quality", "output_path": "Output folder", "path_template": "File naming",
    "result_limit": "Result limit", "profile_video_mode": "Profile content",
    "bandwidth_limit_mb": "Speed limit (MB/s)", "service_transport": "Tor routing",
    "pq_mode": "Post-quantum key exchange",
    "doh_endpoint": "DNS over HTTPS provider",
    "require_ech": "Require ECH for media", "encrypted_client_hello": "Try Encrypted Client Hello (ECH)",
    "verify_ssl": "Verify certificates", "dns_over_https": "DNS over HTTPS",
    "pocketbase_binary": "PocketBase executable", "pocketbase_data_path": "Database folder",
    "error_reporting": "Automatic error reports", "error_reporting_full_traceback": "Detailed error reports",
}
HIDDEN_SETTINGS = {"proxy", "proxy_auth"}
READ_ONLY_SETTINGS = {"error_reporting_decided", "error_reporting_consent_version"}


def setting_name(key: str) -> str:
    return SETTING_NAMES.get(key, key.replace("_", " ").capitalize())


def setting_value(settings: CliSettings, key: str) -> str:
    value = getattr(settings, key)
    if key in HIDDEN_SETTINGS and value:
        return "Configured (hidden)"
    if isinstance(value, bool):
        return "On" if value else "Off"
    return str(value) if value != "" else "Not set"


async def choose_setting(ctx: WizardContext, category: str | None = None, default: str | None = None) -> str | None:
    print_screen(ctx.console, "Settings", category or "Search all")
    choices = []
    if category == "Network":
        choices.append(questionary.Choice("Start a signed-out session", value="__private_session__",
                                          description="Clear active website cookies and sign out of providers."))
        choices.append(questionary.Choice("Check connection", value="__network_check__",
                                          description="Test the selected route with a live request."))
    for key, (group, description) in SETTINGS_METADATA.items():
        if category and group != category:
            continue
        value = setting_value(ctx.settings, key)
        if key == "quality" and not ctx.license_service.status.allowed and quality_requires_premium(str(ctx.settings.quality)):
            value += " (Premium required)"
        label = f"{setting_name(key)}: {value}"
        # Keep values concise; the focused description retains the full value.
        if len(label) > 64:
            label = label[:61] + "..."
        choices.append(questionary.Choice(
            label, value=key,
            description=f"{description}\n{group} / {key} | Current: {value}",
        ))
    choices.append(questionary.Choice("Back", value="__cancel__", description="Return to settings categories"))
    selected = await questionary.select(
        "Select a setting to modify:", choices=choices, searchable=True, default=default, style=WIZARD_STYLE,
    ).ask_async()
    return selected if isinstance(selected, str) else None


async def handle_pocketbase_install_flow(ctx: WizardContext) -> Path | None:
    """Check PATH or auto-download PocketBase and update settings."""
    path_binary = await run_worker(check_system_path)
    if path_binary:
        ctx.console.print(f"PocketBase detected: {path_binary}", markup=False)
        choice = await questionary.select(
            "Choose a PocketBase executable:",
            choices=[
                questionary.Choice("Use detected system PATH binary", value="use_path"),
                questionary.Choice("Download & install dedicated binary", value="download"),
                questionary.Choice("Cancel", value="cancel"),
            ],
            style=WIZARD_STYLE,
        ).ask_async()

        if choice in {None, "cancel"}:
            return None

        if choice == "use_path":
            try:
                version_info = await run_worker(verify_pocketbase_binary, path_binary)
                await ctx.edit_settings(pocketbase_binary=str(path_binary))
                print_success(
                    ctx.console,
                    "PocketBase Configured",
                    f"Configured system binary: {path_binary}\nVersion: {version_info}",
                )
                return path_binary
            except Exception as exc:
                print_error(ctx.console, "Verification Failed", f"Binary on PATH failed check: {exc}")

    try:
        os_label, arch_label, _ = resolve_platform()
    except Exception as exc:
        print_error(ctx.console, "Platform Error", str(exc))
        return None

    confirm = await questionary.confirm(
        f"Download PocketBase v{DEFAULT_POCKETBASE_VERSION} for your system ({os_label}_{arch_label})?",
        default=True,
        style=WIZARD_STYLE,
    ).ask_async()

    if not confirm:
        return None

    with ctx.console.status("[bold cyan]Downloading and installing PocketBase...[/]"):
        try:
            binary_path, _ = await install_pocketbase_async(force_download=True)
            version_info = DEFAULT_POCKETBASE_VERSION
        except Exception as exc:
            print_error(ctx.console, "Installation Failed", str(exc))
            return None

    await ctx.edit_settings(pocketbase_binary=str(binary_path))
    print_success(
        ctx.console,
        "PocketBase Installed",
        Text.assemble(
            "Successfully installed at: ", (str(binary_path), "bold cyan"),
            "\nVersion: ", (str(version_info), "bold green"),
        ),
    )
    return binary_path


async def confirm_tls_exception(ctx: WizardContext) -> bool:
    from src.shared.proxy_consent import ProxyConsent
    from src.shared.proxy_probe import ProxyProbeError, probe_proxy, proxy_error_message, validate_proxy_route

    # A route change during confirmation or testing requires a new warning.
    settings = replace(ctx.settings)
    proxy = settings.proxy.strip()
    if not proxy:
        print_error(ctx.console, "Proxy required", "Configure an explicit proxy first.")
        return False
    try:
        validate_proxy_route(settings, proxy)
    except ProxyProbeError as error:
        print_error(ctx.console, "Proxy unavailable", str(error))
        return False
    ctx.console.print(Panel(
        "An unverified proxy or website can impersonate a provider, read your activity, steal cookies "
        "or change downloads. Anyone controlling the connection could do this. Choose a trusted proxy "
        "instead. This exception is saved for public media on this proxy until you turn verification "
        "back on or change the proxy. Account and app services keep verification enabled. "
        "After confirmation Porn Fetch will test this proxy against Cloudflare before saving.",
        title=Text("Warning • Certificate checks will be disabled", style="bold red"),
    ))
    gate = ProxyConsent()
    gate.begin(proxy)
    with ctx.console.status("Waiting for confirmation") as status:
        while seconds := gate.remaining(proxy):
            status.update(f"Read the warning. Confirmation available in {seconds} s")
            await asyncio.sleep(min(1, seconds))
    accepted = await questionary.confirm("I accept the risk. Test and disable certificate checks for this proxy?",
                                          default=False, style=WIZARD_STYLE).ask_async()
    if accepted is not True or ctx.settings != settings:
        return False
    try:
        await probe_proxy(settings, proxy, settings.timeout, verify_ssl=False, use_saved_auth=True)
    except Exception as error:
        print_error(ctx.console, "Proxy test failed", f"{proxy_error_message(error)} Certificate verification remains enabled.")
        return False
    gate.tested(proxy)
    return ctx.settings == settings and gate.consume(proxy)


async def _edit_hidden_setting(key: str, configured: bool) -> str | None:
    name = setting_name(key)
    if configured:
        action = await questionary.select(
            f"{name} is configured. What would you like to do?",
            choices=[
                questionary.Choice("Keep saved value", value="keep"),
                questionary.Choice("Replace saved value", value="replace"),
                questionary.Choice("Clear saved value", value="clear"),
            ],
            default="keep", style=WIZARD_STYLE,
        ).ask_async()
        if action == "clear":
            return ""
        if action != "replace":
            return None
    raw = await questionary.password(
        f"Enter {name} (hidden, leave blank to cancel):", style=WIZARD_STYLE,
    ).ask_async()
    return raw.strip() if raw and raw.strip() else None


async def handle_settings(ctx: WizardContext) -> None:
    """Browse categories and edit through the existing validation/save path."""
    category = None
    focused = None
    selected_keys = {}
    while True:
        if category is None:
            print_screen(ctx.console, "Settings")
        categories = list(dict.fromkeys(group for group, _ in SETTINGS_METADATA.values()))
        choices = [questionary.Choice("Search all settings", value="edit")]
        choices.extend(questionary.Choice(group, value=group) for group in categories)
        choices.extend([
            questionary.Separator("Administration"),
            questionary.Choice("Install or detect PocketBase", value="install_pb"),
            questionary.Choice("Reset settings to defaults", value="reset"),
            questionary.Choice("Back", value="back"),
        ])
        if category is None:
            action = await questionary.select(
                "Settings & Configuration:", choices=choices, default=focused, style=WIZARD_STYLE,
            ).ask_async()
            if not action or action == "back":
                break
            focused = action
        else:
            action = category

        if action == "install_pb":
            await handle_pocketbase_install_flow(ctx)
            continue
        if action == "reset":
            confirm = await questionary.confirm("Reset all settings to defaults?", default=False, style=WIZARD_STYLE).ask_async()
            if confirm:
                ctx.settings = await run_worker(ctx.settings_store.reset)
                await ctx.refresh_pool()
                print_success(ctx.console, "Reset Settings", "Settings restored to defaults.")
            continue

        if action == "edit" or action in categories:
            category = action if action in categories else None
            target_setting = await choose_setting(ctx, category, selected_keys.get(category))
            if not target_setting or target_setting == "__cancel__":
                category = None
                continue
            selected_keys[category] = target_setting
            if target_setting == "__private_session__":
                from src.shared.download_recovery import new_checkpoint_session
                from src.shared.paths import data_dir
                await asyncio.to_thread(new_checkpoint_session, data_dir() / "resume" / "states")
                await ctx.refresh_pool()
                ctx.console.print("Website sessions cleared. Saved logins are unchanged.")
                continue
            if target_setting == "__network_check__":
                from src.shared.network_check import check_network

                destination = {"direct": "Cloudflare", "tor": "Cloudflare and the Porn Fetch onion service",
                               "tor_all": "the Tor Project through Tor"}[ctx.settings.service_transport]
                if await questionary.confirm(f"Check this connection by contacting {destination}?",
                                              default=False, style=WIZARD_STYLE).ask_async():
                    with ctx.console.status("Checking connection…"):
                        messages = await check_network(ctx.settings.to_runtime_config())
                    ctx.console.print("\n".join(messages), markup=False)
                continue
            if target_setting in READ_ONLY_SETTINGS:
                ctx.console.print("[dim]This value is managed by the reporting consent choice.[/]")
                continue
            if target_setting in {"error_reporting", "error_reporting_full_traceback"}:
                previous = ctx.settings
                updated = await prompt_error_reporting_consent(
                    ctx.settings.overridden(error_reporting_decided=False), ctx.settings_store, console=ctx.console,
                )
                if updated.error_reporting_decided:
                    ctx.settings = updated
                    await ctx.refresh_pool()
                else:
                    ctx.settings = previous
                continue
            print_screen(ctx.console, "Settings", category or "Search all", setting_name(target_setting))
            ctx.console.print(SETTINGS_METADATA[target_setting][1], markup=False)
            current_val = getattr(ctx.settings, target_setting)
            new_val: Any = None

            if target_setting == "update_channel":
                new_val = await questionary.select(
                    "Update channel:", choices=[questionary.Choice("Stable", value="stable"),
                                               questionary.Choice("Beta", value="beta")],
                    default=current_val, style=WIZARD_STYLE,
                ).ask_async()
            elif target_setting == "doh_endpoint":
                new_val = await questionary.select(
                    "Choose a provider you trust with your lookups",
                    choices=[questionary.Choice(name, value=url) for name, url in DOH_PROVIDERS.items()]
                            + [questionary.Choice("Custom", value="custom")],
                    default=current_val if current_val in DOH_PROVIDERS.values() else "custom", style=WIZARD_STYLE,
                ).ask_async()
                if new_val == "custom":
                    from src.shared.encrypted_dns import resolver_endpoint
                    new_val = await questionary.text(
                        "HTTPS resolver URL", default=current_val, style=WIZARD_STYLE,
                    ).ask_async()
                    if new_val is not None:
                        new_val = new_val.strip()
                        try:
                            resolver_endpoint(new_val)
                        except SNILeak as error:
                            print_error(ctx.console, "Invalid DNS provider", str(error))
                            continue
            elif target_setting == "pq_mode":
                new_val = await questionary.select(
                    "Post-quantum key exchange",
                    choices=[questionary.Choice("Automatic (use the TLS library defaults)", value="auto"),
                             questionary.Choice("Prefer (allow traditional key exchange)", value="prefer"),
                             questionary.Choice("Strict (require TLS 1.3 and X25519MLKEM768)", value="strict")],
                    default=current_val, style=WIZARD_STYLE,
                ).ask_async()
                if new_val == "strict":
                    ctx.console.print("Strict requires verified HTTPS and encrypted DNS for local lookups. "
                                      "A site, CDN or resolver without hybrid TLS will stop the request. "
                                      "Tor can still carry media HTTPS. Onion updates and licensing are blocked.")
            elif target_setting == "service_transport":
                new_val = await questionary.select(
                    "Tor routing:",
                    choices=[questionary.Choice("Off", value="direct"),
                             questionary.Choice("Updates + licensing only", value="tor"),
                             questionary.Choice("All app traffic (including downloads)", value="tor_all")],
                    default=current_val, style=WIZARD_STYLE,
                ).ask_async()
                if new_val == "tor_all" and current_val != "tor_all":
                    ctx.console.print(Panel(ALL_TRAFFIC_NOTICE, title="Using Tor for video downloads"))
                    if not await questionary.confirm("Enable Tor for all app traffic?", default=False, style=WIZARD_STYLE).ask_async():
                        continue
            elif target_setting == "metadata_export":
                new_val = await questionary.select(
                    "Automatic library export:",
                    choices=[questionary.Choice("Off", value="off"),
                             questionary.Choice("Jellyfin (Premium)", value="jellyfin",
                                                disabled=None if ctx.license_service.status.allowed else "Requires Premium")],
                    default=current_val if ctx.license_service.status.allowed else "off", style=WIZARD_STYLE,
                ).ask_async()
            elif target_setting == "metadata_layout":
                new_val = await questionary.select("Library layout:", choices=["alongside", "scene-folder"],
                                                   default=current_val, style=WIZARD_STYLE).ask_async()
            elif isinstance(current_val, bool):
                new_val = await questionary.confirm(f"Enable {target_setting}?", default=current_val, style=WIZARD_STYLE).ask_async()
            elif target_setting == "quality":
                has_premium = ctx.license_service.status.allowed
                qualities_list = ["best", *map(str, RESOLUTIONS), "worst"]
                quality_choices = []
                for q in qualities_list:
                    req_prem = quality_requires_premium(q)
                    is_locked = req_prem and not has_premium
                    disabled_msg = "Locked: Requires License" if is_locked else None
                    title = f"{q}p" if q.isdigit() else q
                    quality_choices.append(questionary.Choice(
                        title=title,
                        value=q,
                        disabled=disabled_msg,
                    ))

                default_val = str(current_val)
                if not has_premium and quality_requires_premium(default_val):
                    default_val = "720"

                new_val = await questionary.select(
                    "Select preferred quality:",
                    choices=quality_choices,
                    default=default_val,
                    style=WIZARD_STYLE,
                ).ask_async()

                if new_val and not has_premium and quality_requires_premium(new_val):
                    print_error(
                        ctx.console,
                        "License Required",
                        f"Quality '{new_val}' is locked. Qualities above 720p require an active license.",
                    )
                    new_val = None
            elif target_setting == "profile_video_mode":
                new_val = await questionary.select("Select profile mode:", choices=["videos", "uploads", "both"], default=current_val, style=WIZARD_STYLE).ask_async()
            elif target_setting == "http_version":
                new_val = await questionary.select("Select HTTP version:", choices=["v1", "v2", "v3"], default=current_val, style=WIZARD_STYLE).ask_async()
            elif target_setting == "ip_preference":
                new_val = await questionary.select("Select IP preference:", choices=["auto", "ipv4", "ipv6"], default=current_val, style=WIZARD_STYLE).ask_async()
            elif target_setting == "log_level":
                new_val = await questionary.select("Select log level:", choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"], default=current_val, style=WIZARD_STYLE).ask_async()
            elif isinstance(current_val, int):
                raw = await questionary.text(
                    f"Enter new integer value for {target_setting}:",
                    default=str(current_val),
                    validate=lambda val: True if val.strip().isdigit() else "Please enter a valid positive integer",
                    style=WIZARD_STYLE,
                ).ask_async()
                if raw is not None:
                    new_val = int(raw.strip())
            elif isinstance(current_val, float):
                raw = await questionary.text(
                    f"Enter new float value for {target_setting}:",
                    default=str(current_val),
                    validate=lambda val: True if re.match(r"^\d+(\.\d+)?$", val.strip()) else "Please enter a valid number",
                    style=WIZARD_STYLE,
                ).ask_async()
                if raw is not None:
                    new_val = float(raw.strip())
            elif target_setting == "pocketbase_binary":
                pb_action = await questionary.select(
                    "PocketBase binary configuration:",
                    choices=[
                        questionary.Choice("Auto-detect or Auto-install", value="auto"),
                        questionary.Choice("Enter custom path manually", value="manual"),
                        questionary.Choice("Clear (use auto-detect)", value="clear"),
                        questionary.Choice("Cancel", value="cancel"),
                    ],
                    style=WIZARD_STYLE,
                ).ask_async()
                if pb_action == "auto":
                    await handle_pocketbase_install_flow(ctx)
                    continue
                elif pb_action == "clear":
                    new_val = ""
                elif pb_action == "manual":
                    raw = await questionary.text(
                        "Enter path to PocketBase executable:",
                        default=str(current_val),
                        style=WIZARD_STYLE,
                    ).ask_async()
                    if raw is not None:
                        new_val = raw.strip()
                else:
                    continue
            elif target_setting in HIDDEN_SETTINGS:
                new_val = await _edit_hidden_setting(target_setting, bool(current_val))
            else:
                raw = await questionary.text(
                    f"Enter new value for {setting_name(target_setting)}:",
                    default=str(current_val),
                    style=WIZARD_STYLE,
                ).ask_async()
                if raw is not None:
                    new_val = raw.strip()

            if new_val is not None:
                if target_setting == "quality" and not ctx.license_service.status.allowed and quality_requires_premium(str(new_val)):
                    print_error(
                        ctx.console,
                        "License Required",
                        f"Quality '{new_val}' is locked. Qualities above 720p require an active license.",
                    )
                    continue
                try:
                    if target_setting == "parallel_downloads" and int(new_val) > 1 and not ctx.license_service.status.allowed:
                        raise ValueError("Parallel downloads require an active premium license. Free use allows one download at a time.")
                    if target_setting == "proxy" and new_val:
                        from src.shared.proxy_probe import validate_proxy_url
                        new_val = validate_proxy_url(str(new_val))
                    if target_setting == "proxy_ca_file" and new_val:
                        from cryptography import x509
                        if not ctx.settings.proxy.lower().startswith("https://"):
                            raise ValueError("Configure an HTTPS proxy before choosing its certificate.")
                        source = Path(str(new_val)).expanduser().resolve()
                        if not source.is_file() or source.stat().st_size > 256 * 1024:
                            raise ValueError("Select a PEM certificate file up to 256 KiB.")
                        x509.load_pem_x509_certificates(source.read_bytes())
                        new_val = str(source)
                    if target_setting == "verify_ssl" and current_val and not new_val:
                        if not await confirm_tls_exception(ctx):
                            continue
                    await ctx.edit_settings(**{target_setting: new_val})
                except (ValueError, OSError) as error:
                    if target_setting in HIDDEN_SETTINGS:
                        from src.shared.proxy_probe import proxy_error_message
                        print_error(ctx.console, "Proxy settings", proxy_error_message(error))
                    elif isinstance(error, OSError):
                        print_error(ctx.console, "Settings", "Check the selected file and its permissions.")
                    else:
                        print_error(ctx.console, "Validation Error", str(error))
                    continue
                await ctx.refresh_pool()
                print_success(ctx.console, "Setting Updated", f"{setting_name(target_setting)}: {setting_value(ctx.settings, target_setting)}")
                if target_setting == "update_channel":
                    from ..self_update import run_self_update_async
                    await run_self_update_async(check_only=True, assume_yes=False)


# ---------------------------------------------------------------------------
# Sub-Flow 6: License Management
# ---------------------------------------------------------------------------

async def prompt_guest_check(ctx: WizardContext) -> LicenseStatus | None:
    """Require fresh consent for both the outage prompt and the manual action."""
    ctx.console.print(Panel(GUEST_NOTICE, title="One-time guest check"))
    consent = await questionary.confirm(
        "Connect directly and verify once?", default=False, style=WIZARD_STYLE,
    ).ask_async()
    if consent is not True:
        return None
    with ctx.console.status("[bold cyan]Checking Premium directly...[/]", spinner="dots"):
        try:
            status = await ctx.license_service.check_as_guest(consent=True)
        except Exception:
            status = None
    if status is None:
        print_error(ctx.console, "Guest check failed", "No new signed permit. Try again later.")
    return status


async def handle_license_management(ctx: WizardContext) -> None:
    """Check license validity, import schema-2 keys/files, and deactivate."""
    print_screen(ctx.console, "License")
    ctx.console.print(
        "[cyan]Lifetime Premium:[/] Buy once, use forever. EUR 29.99 at https://pornfetch.to/porn_fetch. "
        "Import the license file here.\n"
        "[dim]Use Premium on up to 10 active installations. Every future Porn Fetch update and feature I release is included. "
        "Future development has no guaranteed duration. Activation and periodic online validation are required, "
        "with up to 7 days offline after a successful check. If I permanently close the licensing service, "
        "I will provide an offline unlock before closure so existing buyers can continue using Premium.[/dim]"
    )
    focused = None
    while True:
        choices = [questionary.Choice("Check / Refresh License Status", value="check")]
        if getattr(ctx.license_service.status, "can_check_as_guest", False) is True:
            choices.append(questionary.Choice("Try a one-time guest check…", value="guest"))
        choices.extend([
            questionary.Choice("Import License Key / File", value="import"),
            questionary.Choice("Deactivate Current License (frees 1 of 10 machine seats)", value="deactivate"),
            questionary.Choice("Back to Main Menu", value="back"),
        ])
        action = await questionary.select(
            "License Management:", choices=choices,
            default=focused, style=WIZARD_STYLE,
        ).ask_async()
        focused = None if action == "guest" else action

        if not action or action == "back":
            break

        if action in ("check", "guest"):
            if action == "guest":
                status = await prompt_guest_check(ctx)
                if status is None:
                    continue
            else:
                with ctx.console.status("[bold cyan]Checking license status with server...[/]", spinner="dots"):
                    status = await ctx.check_license(force=True)

            lic_exp = getattr(status, "license_expires_at", None)
            license_expiry_str = ("Lifetime / Never" if status.allowed and lic_exp is None
                                  else local_license_date(lic_exp) or "-")
            permit_expiry = getattr(status, "expires_at", None)
            check_time = getattr(status, "next_check_at", None)
            next_check_str = local_license_date(permit_expiry if check_time is None else check_time) or "-"
            permit_expiry_str = local_license_date(permit_expiry) or "-"

            table = Table(show_header=False, box=None, padding=(0, 1))
            state = Text(status.state, style="bold green" if status.allowed else "bold yellow")
            table.add_row(Text("State:", style="bold cyan"), state)
            table.add_row(Text("Description:", style="bold cyan"), ctx.license_service.reason)
            features = (
                Text("Premium unlocked (>720p, bulk and parallel downloads)", style="bold green")
                if status.allowed else Text("Standard free tier (<=720p)", style="dim")
            )
            table.add_row(Text("Features:", style="bold cyan"), features)
            expiry_display = (
                Text.assemble(license_expiry_str, (" (all future updates and features included)", "dim"))
                if license_expiry_str == "Lifetime / Never"
                else license_expiry_str
            )
            table.add_row(Text("Premium license expires:", style="bold cyan"), expiry_display)
            table.add_row(Text("Machine Limit:", style="bold cyan"), "10 machines (use Deactivate to unlink seats)")
            table.add_row(Text("Offline Permit Expires:", style="bold cyan"), permit_expiry_str)
            table.add_row(Text("Next Online Check:", style="bold cyan"), next_check_str)

            ctx.console.print(Panel(table, title="License Information"))

        elif action == "import":
            path_or_key = await questionary.password(
                "License file path, signed key or JSON (hidden):",
                style=WIZARD_STYLE,
            ).ask_async()
            if not path_or_key or not path_or_key.strip():
                continue
            selected = path_or_key.strip()

            with ctx.console.status("[bold cyan]Importing and verifying license...[/]", spinner="dots"):
                try:
                    if selected.startswith(("key/", "{")):
                        status = await ctx.license_service.import_license(path_or_key)
                    else:
                        status = await ctx.license_service.import_file(Path(selected).expanduser())
                    if status.server_rejected:
                        print_error(ctx.console, "License Rejected", rejection_notice(status.state))
                    elif not status.allowed:
                        print_error(ctx.console, "Activation incomplete", ctx.license_service.reason)
                    else:
                        print_success(
                            ctx.console,
                            "License Imported",
                            Text.assemble("Status: ", (status.state, "bold white"), f"\n{ctx.license_service.reason}"),
                        )
                except Exception as error:
                    print_error(ctx.console, "License Import Failed", operation_error(error, importing=True))

        elif action == "deactivate":
            confirm = await questionary.confirm(
                "Are you sure you want to deactivate the license on this device? (This unlinks the machine to free up 1 of your 10 machine seats)",
                default=False,
                style=WIZARD_STYLE,
            ).ask_async()
            if not confirm:
                continue

            with ctx.console.status("[bold cyan]Deactivating license...[/]", spinner="dots"):
                try:
                    status = await ctx.license_service.deactivate()
                    if status.state == "deactivated":
                        print_success(ctx.console, "License Deactivated", ctx.license_service.reason)
                    else:
                        print_error(ctx.console, "Deactivation incomplete", ctx.license_service.reason)
                except Exception as error:
                    print_error(ctx.console, "Deactivation Error", operation_error(error))
