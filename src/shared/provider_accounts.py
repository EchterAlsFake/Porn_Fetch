"""Account-session helpers used by both frontends."""
from __future__ import annotations

import asyncio
import re
from contextlib import aclosing
from typing import Any
from urllib.parse import unquote, urlsplit

from base_api import CachePolicy, LoginFailed
from selectolax.lexbor import LexborHTMLParser

from .account_capabilities import ACCOUNT_PROVIDERS, COOKIE_ACCOUNT_PROVIDERS


class AccountSessionError(ValueError):
    """An app-generated account failure safe to show without upstream secrets."""


class SessionExpired(AccountSessionError):
    """The provider explicitly identified the session as anonymous."""


class SessionUnconfirmed(AccountSessionError):
    """The provider response did not establish the authentication state."""


def valid_xhamster_playlist_url(url: str) -> bool:
    parsed = urlsplit(url.strip())
    host = (parsed.hostname or "").casefold()
    return (parsed.scheme == "https" and (host == "xhamster.com" or host.endswith(".xhamster.com"))
            and re.fullmatch(r"/my/(?:playlists|favorites/videos)/[^/]+/?", parsed.path) is not None)


async def verify_account_session(client: Any, provider: str) -> str:
    """Check the server's authenticated UI, bypassing cached/anonymous pages.

    Cookie presence and provider Account constructors do not establish login.
    Only return the PornHub username from its authenticated account menu.
    """
    if provider in COOKIE_ACCOUNT_PROVIDERS:
        if client.account is None:
            raise SessionExpired("No active account session.")
        try:
            await client.account.verify_session()
        except LoginFailed as error:
            raise SessionExpired("The provider requested a new sign-in.") from error
        return ""
    sites = {"pornhub": "https://www.pornhub.com/", "xhamster": "https://xhamster.com/",
             "xvideos": "https://www.xvideos.com/"}
    try:
        html = await client.core.fetch_text(sites[provider], cache_policy=CachePolicy.BYPASS)
    except Exception as error:
        if getattr(error, "status_code", None) == 401:
            raise SessionExpired("The provider rejected the session.") from error
        raise
    if provider == "xvideos":
        if re.search(r'"is_logged"\s*:\s*true\b', html):
            return ""
    else:
        tree = LexborHTMLParser(html)
        logout = any(re.search(r"/(?:logout|log_out)(?:/|$)", urlsplit(node.attributes.get("href", "")).path)
                     for node in tree.css("a[href]"))
        if not logout and tree.css_first('form[action*="login"] input[type="password"]'):
            raise SessionExpired("The provider requested a new sign-in.")
        if logout and provider == "xhamster":
            return ""
        if logout and provider == "pornhub":
            node = tree.css_first('.profileData a.username[href*="/users/"]')
            if node is not None:
                path = urlsplit(node.attributes.get("href", "")).path
                match = re.fullmatch(r"/users/([^/]+)/?", path)
                if match:
                    return unquote(match[1])
    if provider == "xvideos" and re.search(r'"is_logged"\s*:\s*false\b', html):
        raise SessionExpired("XVideos reported a signed-out session.")
    raise SessionUnconfirmed(
        f"{provider.title()} did not confirm an authenticated browser session. "
        "Sign in again in the selected browser or refresh the session tokens."
    )


async def connect_pornhub_cookies(client: Any, cookies: Any, username: str = "") -> bool:
    """Attach imported cookies and the username required by account collections.

    Discover the username from the authenticated account menu. When a username
    is supplied, require it to match the browser account before enabling feeds.
    """
    name = username.strip()
    client.logged = False
    if not cookies:
        raise AccountSessionError("PornHub browser cookies were not found")
    if name and not re.fullmatch(r"[\w.-]+", name):
        raise AccountSessionError("Enter the PornHub username for the imported browser session (not your email).")
    client.core.session.cookies.clear()
    client.core.session.cookies.update(cookies)
    actual_name = await verify_account_session(client, "pornhub")
    if name and name.casefold() != actual_name.casefold():
        raise AccountSessionError("The PornHub username does not match the imported browser session")
    name = actual_name
    client.account.name = name
    client.account.user = await client.get_user(f"https://www.pornhub.com/users/{name}", load_html=False)
    client.logged = True
    return True


async def connect_xvideos_cookies(client: Any, cookies: Any, *, browser_jar: Any = None) -> bool:
    """Scope manually supplied tokens to the site, then verify the session."""
    values = dict(cookies)
    client.account = None
    missing = [name for name in ("session_token", "session_token_auth") if not values.get(name)]
    if missing:
        raise AccountSessionError(
            "XVideos session is incomplete. Missing cookies: " + ", ".join(missing)
            + ". Sign in again in the selected browser or supply both session tokens."
        )
    client.core.session.cookies.clear()
    if browser_jar is not None:
        client.core.session.cookies.update(browser_jar)
    for name, value in values.items():
        client.core.session.cookies.set(name, value, domain=".xvideos.com", path="/")
    try:
        client.get_account(cookies=values)
        await verify_account_session(client, "xvideos")
    except Exception:
        client.account = None
        raise
    return client.account is not None

def parse_cookie_header(header: str) -> dict[str, str]:
    """Accept the Cookie request header copied from a signed-in provider page."""
    value = header.strip()
    if value.lower().startswith("cookie:"):
        value = value[7:].strip()
    if not value or "\n" in value or "\r" in value:
        raise AccountSessionError("Enter the Cookie header from a signed-in provider request.")
    result = {}
    for pair in value.rstrip(";").split(";"):
        name, separator, content = pair.strip().partition("=")
        if not separator or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name):
            raise AccountSessionError("Expected cookie name=value pairs separated by semicolons.")
        result[name] = content
    return result


async def connect_account_cookies(client, provider, cookies, *, browser_name=None):
    if not cookies:
        raise AccountSessionError("No session cookies were found for this provider.")
    previous = client.account
    try:
        try:
            if provider in {"youjizz", "xnxx"} and browser_name in {"brave", "chrome", "edge", "opera", "vivaldi"}:
                # Browser-local lists need the same signed-in Chromium profile.
                client.get_account(cookies, browser=browser_name)
            else:
                client.get_account(cookies)
        except LoginFailed as error:
            raise SessionExpired("The provider requested a new sign-in.") from error
        await verify_account_session(client, provider)
    except BaseException:
        if client.account is not None and client.account is not previous:
            client.account.clear_session()
        client.account = previous
        raise
    if previous is not None:
        previous.clear_session()
    return True


async def import_account_browser(client, provider, reader, browser_name=None):
    """Verify one browser session at a time so identities cannot be combined."""
    browsers = (browser_name,) if browser_name else (
        "chrome", "firefox", "edge", "brave", "opera", "vivaldi", "safari", "librewolf",
    )
    expired = None
    for name in browsers:
        jar = await asyncio.to_thread(reader, browser_name=name)
        if jar:
            try:
                return await connect_account_cookies(client, provider, jar, browser_name=name)
            except SessionExpired as error:
                expired = error
    if expired is not None:
        raise expired
    from src.shared.errors import CookiesNotFound
    raise CookiesNotFound()


def account_list_name(item):
    name = getattr(item, "name", None) or item.title
    if type(item).__module__.startswith("tnaflix_api.") and type(item).__name__ == "Category":
        return f"{name} (category)"
    return name


async def account_lists(account, source):
    methods = {"collections": "get_collections", "playlists": "get_playlists", "subscriptions": "get_subscriptions",
               "favorite_albums": "get_favorite_albums", "subscription_albums": "get_subscription_albums"}
    async with aclosing(getattr(account, methods[source])(pages="all")) as stream:
        return [result.unwrap() async for result in stream]


def account_videos(provider, account, source, options, container=None):
    if provider in {"eporner", "beeg", "porntrex", "empflix", "tnaflix", "tube8", "youjizz", "xnxx"}:
        # Keep streaming up to the app's result limit, even when it exceeds one provider page.
        options = {"pages": "all", **options}
    if provider == "porntrex" and source in {"favorite_albums", "subscription_albums"}:
        if container is None:
            raise AccountSessionError("Choose an album first.")
        return container.images(**options), account_list_name(container)
    if provider == "redgifs":
        if source in {"liked_gifs", "liked_images"}:
            kind = "gif" if source == "liked_gifs" else "image"
            return account.get_favorites(media_type=kind, **options), f"RedGIFs liked {kind}s"
        if source in {"collections", "subscriptions"} and container is not None:
            return container.items(**options), account_list_name(container)
        raise AccountSessionError("Choose a RedGIFs collection or followed creator.")
    if source in {"collections", "playlists", "subscriptions"}:
        if container is None:
            raise AccountSessionError("Choose a collection or subscription first.")
        method = container.get_videos if provider in {"redtube", "tube8"} else container.videos
        return method(**options), account_list_name(container)
    if provider == "porntrex":
        methods = {"favorites": account.get_favorites, "feed": account.get_subscription_videos}
    elif provider == "xnxx":
        methods = {"liked": account.get_liked_videos, "history": account.get_history}
    elif provider == "beeg":
        methods = {
            "following": account.get_following_videos,
            "saved": account.get_saved_videos,
            "liked": account.get_liked_videos,
            "watch_later": account.get_watch_later_videos,
        }
    else:
        methods = {"favorites": account.get_favorites, "history": account.get_history}
        if provider in {"redtube", "empflix", "tnaflix"}:
            methods["liked"] = account.get_liked_videos
        if provider in {"eporner", "empflix", "tnaflix"}:
            methods["watch_later"] = account.get_watch_later
    if source not in methods:
        raise AccountSessionError("Unknown account list.")
    definition = ACCOUNT_PROVIDERS[provider]
    label = next(entry.label for entry in definition.collections if entry.key == source)
    return methods[source](**options), f"{definition.name} {label}"
