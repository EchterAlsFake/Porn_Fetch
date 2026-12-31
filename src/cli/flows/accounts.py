"""Interactive provider authentication and account collection flow."""
from __future__ import annotations

from contextlib import aclosing

from rich.text import Text

from src.shared.account_capabilities import AccountProvider, account_providers
from src.shared.download_options import is_image
from src.shared.media import VideoObject
from src.shared.media_errors import stops_listing
from src.shared.provider_accounts import (
    AccountSessionError,
    account_list_name,
    account_login_failure,
    account_page_failure,
    parse_cookie_header,
)
from src.shared.public_media import account_video_row

from .. import prompts as questionary
from ..providers import unwrap_scrape_result
from ..terminal import Panel, Table
from .context import WizardContext
from .ui import WIZARD_STYLE, print_error, print_screen, print_success


async def _authenticate(ctx: WizardContext, provider: AccountProvider, browser: bool) -> None:
    name = provider.name
    credentials = {}
    if browser:
        credentials["browser"] = True
    elif provider.login == "cookie_header":
        prompt = {
            "beeg": "Beeg cookie from auth.beeg.com (refreshToken=value):",
            "youjizz": "YouJizz cookie from www.youjizz.com (token=value)",
            "xnxx": "XNXX Cookie header including session_token and session_token_auth",
        }.get(provider.key, f"{name} Cookie header:")
        header = await questionary.password(prompt, style=WIZARD_STYLE).ask_async()
        if not header:
            return
        try:
            credentials["tokens"] = parse_cookie_header(header)
        except AccountSessionError:
            print_error(ctx.console, "Authentication failed", "Enter a single Cookie header from a signed-in page.")
            return
    elif provider.login == "tokens":
        token = await questionary.password("Enter XVideos session_token:", style=WIZARD_STYLE).ask_async()
        if not token:
            return
        auth = await questionary.password("Enter XVideos session_token_auth:", style=WIZARD_STYLE).ask_async()
        if not auth:
            return
        credentials["tokens"] = {"session_token": token.strip(), "session_token_auth": auth.strip()}
    else:
        user = await questionary.text(f"Enter {name} email address:", style=WIZARD_STYLE).ask_async()
        if not user:
            return
        secret = await questionary.password(f"Enter {name} password:", style=WIZARD_STYLE).ask_async()
        if not secret:
            return
        credentials.update(username=user, password=secret)

    try:
        with ctx.console.status(f"[bold cyan]Signing in to {name}...[/]", spinner="dots"):
            ok = await ctx.account_service.login(name, **credentials)
    except Exception as error:
        reason = account_login_failure(error)
        if reason == "unknown" and (browser or provider.login != "cookie_header"):
            await ctx.report(error, "authenticate account", "src.cli.flows.accounts", provider=name)
    else:
        if ok:
            print_success(ctx.console, "Authentication", f"Connected to {name}.")
            return
        reason = "rejected"

    message = {
        "cookies": "No matching cookies found. Sign in through your browser first.",
        "expired": "This session has expired. Sign in again.",
        "rejected": "Check your sign-in details and try again.",
        "unconfirmed": "Check your session cookies and try again.",
    }.get(reason, "Could not confirm sign-in. Check your connection and try again.")
    print_error(ctx.console, f"{name} sign-in failed", message)


async def _collection_error(ctx: WizardContext, name: str, error: Exception) -> None:
    reason = account_page_failure(error)
    message = {
        "expired": "Your session has expired. Sign in again to load this collection.",
        "limited": "The provider is limiting requests. Wait before trying again.",
        "denied": "Access was denied. Check your account permissions and try again.",
        "browser_list_unavailable": "Could not read the browser list. Paste video links or IDs instead.",
        "history_unavailable": "Could not read browser history. Paste the history IDs instead.",
    }.get(reason)
    if message is None:
        if isinstance(error, AccountSessionError):
            message = "Check your collection selection and any playlist URL, then try again."
        else:
            await ctx.report(error, "fetch account collection", "src.cli.flows.accounts", provider=name)
            message = "Could not load the collection. Check your connection and try again."
    print_error(ctx.console, f"{name} collection", message)


async def _show_collection(ctx: WizardContext, provider: AccountProvider, collection: str,
                           playlist_url: str, selection: dict) -> None:
    provider_key = provider.key
    items: list[tuple[VideoObject, str]] = []
    skipped = 0
    interrupted = False
    try:
        with ctx.console.status(f"[bold cyan]Loading items from {provider.name}...[/]", spinner="dots"):
            stream, label = ctx.account_service.collection(provider.name, collection, playlist_url, **selection)
            async with aclosing(stream):
                async for result in stream:
                    try:
                        source = unwrap_scrape_result(result)
                        kind = "Image" if is_image(source) else ("GIF" if provider_key == "redgifs" else "Video")
                        items.append((account_video_row(source, provider_key), kind))
                    except Exception as error:
                        if stops_listing(error):
                            raise
                        skipped += 1
                    if len(items) + skipped >= ctx.settings.result_limit:
                        break
    except Exception as error:
        await _collection_error(ctx, provider.name, error)
        if not items:
            return
        interrupted = True
    if skipped:
        unit = "item" if skipped == 1 else "items"
        ctx.console.print(f"Skipped {skipped} unavailable {unit}.")
    if not items:
        if not skipped:
            ctx.console.print("[yellow]No items in this collection.[/]")
        return

    unit = "item" if len(items) == 1 else "items"
    partial = ", partial results" if interrupted else ""
    col_table = Table(title=f"{label} ({len(items)} {unit}{partial})")
    col_table.add_column("Index", style="cyan", justify="right")
    col_table.add_column("Title")
    if provider_key in {"redgifs", "porntrex"}:
        col_table.add_column("Type")
    col_table.add_column("Duration", style="magenta")
    col_table.add_column("Access")
    for idx, (med, kind) in enumerate(items, 1):
        media_type = [kind] if provider_key in {"redgifs", "porntrex"} else []
        col_table.add_row(str(idx), med.title, *media_type, f"{med.length} min" if med.length else "-",
                          "Restricted" if med.provider_restricted else "Public access unchecked")
    ctx.console.print(col_table)


async def handle_account_auth(ctx: WizardContext) -> None:
    """Handle site logins, browser cookie discovery, and account collection browsing."""
    print_screen(ctx.console, "Accounts")
    providers = {provider.name: provider for provider in account_providers()}
    manual_login = [name for name, provider in providers.items() if provider.login]
    browser_login = [name for name, provider in providers.items() if provider.browser_import]
    focused = None
    while True:
        action = await questionary.select(
            "Account & Authentication:",
            choices=[
                questionary.Choice("Enter Credentials (Username / Password / Tokens)", value="credentials"),
                questionary.Choice("Load Browser Cookies (Chrome, Firefox, Brave, etc.)", value="cookies"),
                questionary.Choice("View Account Login Status", value="status"),
                questionary.Choice("Fetch Account Collection (Favorites, Liked, etc.)", value="collections"),
                questionary.Choice("Back to Main Menu", value="back"),
            ],
            default=focused, style=WIZARD_STYLE,
        ).ask_async()
        focused = action

        if not action or action == "back":
            break

        if action == "status":
            table = Table(title="Account Login Status")
            table.add_column("Provider", style="bold cyan")
            table.add_column("Status", justify="center")
            for name, provider in providers.items():
                if not (provider.login or provider.browser_import):
                    status = Text("Account access unavailable", style="dim")
                elif ctx.account_service.logged_in(name):
                    status = Text("Logged In", style="bold cyan")
                else:
                    status = Text("Not Logged In", style="dim")
                table.add_row(name, status)
            ctx.console.print(table)

        elif action in {"credentials", "cookies"}:
            browser = action == "cookies"
            provider = await questionary.select(
                "Select provider to import browser cookies:" if browser else "Select provider to authenticate:",
                choices=[*(browser_login if browser else manual_login), "Cancel"],
                style=WIZARD_STYLE,
            ).ask_async()
            if provider and provider != "Cancel":
                await _authenticate(ctx, providers[provider], browser)

        elif action == "collections":
            logged_providers = [
                name for name, provider in providers.items()
                if provider.collections and ctx.account_service.logged_in(name)
            ]
            if not logged_providers:
                ctx.console.print(Panel(Text("Please log in to an account first.", style="yellow")))
                continue
            prov = await questionary.select("Select account provider:", choices=logged_providers, style=WIZARD_STYLE).ask_async()
            if not prov:
                continue

            collections = {collection.key: collection for collection in providers[prov].collections}
            selected_col = await questionary.select(
                f"Select {prov} collection:",
                choices=[questionary.Choice(collection.label, value=collection.key)
                         for collection in collections.values()],
                style=WIZARD_STYLE,
            ).ask_async()
            if not selected_col:
                continue

            collection = collections[selected_col]
            playlist_url = ""
            if collection.url_hint:
                playlist_url = await questionary.text(
                    f"Enter {prov} account playlist URL:", style=WIZARD_STYLE,
                ).ask_async() or ""

            selection = {}
            if collection.local_input:
                browser = ctx.account_service.history_browser(prov)
                if collection.local_input == "history_ids":
                    prompt = "Paste yjHistory from YouJizz Session Storage"
                    if browser:
                        prompt += f" or press Enter to use the latest YouJizz tab in {browser.title()}"
                else:
                    prompt = "Paste XNXX video links or IDs separated by spaces"
                    if browser:
                        prompt += f" or press Enter to load from {browser.title()}"
                    elif not collection.requires_local_input:
                        prompt += " or press Enter for server history only"
                ids = await questionary.password(prompt, style=WIZARD_STYLE).ask_async()
                if ids is None or (collection.requires_local_input and not browser and not ids.strip()):
                    continue
                if ids.strip():
                    selection[collection.local_input] = ids.strip()
            if collection.choose_list:
                try:
                    lists = await ctx.account_service.lists(prov, selected_col)
                except Exception as error:
                    await _collection_error(ctx, prov, error)
                    continue
                if not lists:
                    ctx.console.print("This account list is empty.")
                    continue
                choice = await questionary.select(collection.label, choices=[
                    questionary.Choice(account_list_name(item), value=i) for i, item in enumerate(lists)
                ], style=WIZARD_STYLE).ask_async()
                if choice is None:
                    continue
                selection["container"] = lists[choice]
            await _show_collection(ctx, providers[prov], selected_col, playlist_url, selection)
