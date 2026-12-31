"""Account-session helpers used by both frontends."""
from __future__ import annotations

import re
from contextlib import aclosing
from typing import Any
from urllib.parse import unquote, urljoin

from base_api import CachePolicy, ErrorAction, ErrorMode, LoginFailed, ScrapeErrorContext, make_iterator_config
from base_api.modules.config import IteratorConfig
from base_api.modules.errors import ItemFetchError
from pornhub_api.modules.errors import LoginFailed as PornHubLoginFailed
from selectolax.lexbor import LexborHTMLParser
from xhamster_api.modules.errors import LoginFailed as XHamsterLoginFailed
from xnxx_api import BrowserListUnavailable
from youjizz_api import HistoryUnavailable

from .account_capabilities import ACCOUNT_PROVIDERS, COOKIE_ACCOUNT_PROVIDERS, account_collection
from .account_clients import clear_provider_session
from .async_utils import closing_stream
from .browser_cookies import browser_sessions
from .errors import CookiesNotFound, LoginError, provider_errors
from .media_errors import media_failure_kind, raise_page_error, stops_listing
from .provider_routing import unwrap_scrape_result
from .public_media import first_media_value, page_url_parts

XVIDEOS_TOKENS = ("session_token", "session_token_auth")


class AccountSessionError(ValueError):
    """An app-generated account failure safe to show without upstream secrets."""


class InvalidCredentials(AccountSessionError):
    """The supplied sign-in fields are invalid or incomplete."""


class SessionExpired(AccountSessionError):
    """The provider explicitly identified the session as anonymous."""


class SessionUnconfirmed(AccountSessionError):
    """The provider response did not establish the authentication state."""


def account_login_failure(error: Exception) -> str:
    """Return a presentation key without exposing provider messages."""
    if isinstance(error, CookiesNotFound):
        return "cookies"
    if isinstance(error, SessionExpired):
        return "expired"
    if isinstance(error, (LoginFailed, PornHubLoginFailed, XHamsterLoginFailed, LoginError, InvalidCredentials)):
        return "rejected" if error.__cause__ is None else "unknown"
    if isinstance(error, SessionUnconfirmed):
        return "unknown"
    if isinstance(error, AccountSessionError):
        return "unconfirmed"
    return "unknown"


def account_page_failure(failure: Exception) -> str:
    """Only a session or page failure can invalidate a connected account."""
    causes = tuple(provider_errors(failure))
    kind = media_failure_kind(failure)
    if kind == "limited":
        return "limited"
    item = any(isinstance(error, ItemFetchError) for error in causes)
    for error in causes:
        if isinstance(error, BrowserListUnavailable):
            return "browser_list_unavailable"
        if isinstance(error, HistoryUnavailable):
            return "history_unavailable"
        if not item and (getattr(error, "status_code", None) == 401 or isinstance(
                error, (SessionExpired, LoginFailed, PornHubLoginFailed, XHamsterLoginFailed))):
            return "expired"
    return "denied" if kind in {"blocked", "denied", "challenge"} else "failed"


async def account_entries(iterator, *, on_expired=None):
    """Surface yielded page failures just like raised ones. Leave item handling to the caller."""
    try:
        async with closing_stream(iterator):
            async for entry in iterator:
                raise_page_error(entry)
                yield entry
    except Exception as error:
        if on_expired is not None and account_page_failure(error) == "expired":
            await on_expired()
        raise


def valid_xhamster_playlist_url(url: str) -> bool:
    try:
        parsed = page_url_parts(url.strip())
    except ValueError:
        return False
    if (parsed.scheme != "https" or parsed.port not in (None, 443)
            or not ACCOUNT_PROVIDERS["xhamster"].accepts_cookie_domain(parsed.hostname or "")):
        return False
    match = re.fullmatch(r"/my/(?:playlists|favorites/videos)/([^/]+)/?", parsed.path)
    if not match:
        return False
    slug = unquote(match[1])
    return slug not in {".", ".."} and slug.isprintable() and "/" not in slug and "\\" not in slug


def _account_link(base: str, href: str, provider: str) -> str:
    try:
        parts = page_url_parts(urljoin(base, href))
    except ValueError:
        return ""
    if parts.scheme == "https" and ACCOUNT_PROVIDERS[provider].accepts_cookie_domain(parts.hostname or ""):
        return parts.path
    return ""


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
        flags = set(re.findall(r'"is_logged"\s*:\s*(true|false)\b', html))
        if flags == {"false"}:
            raise SessionExpired("XVideos reported a signed-out session.")
        if flags == {"true"}:
            return ""
    else:
        tree = LexborHTMLParser(html)
        links = (_account_link(sites[provider], node.attributes.get("href", ""), provider)
                 for node in tree.css("a[href]"))
        logout = any(re.search(r"/(?:logout|log_out)(?:/|$)", path) for path in links)
        if not logout and tree.css_first('form[action*="login"] input[type="password"]'):
            raise SessionExpired("The provider requested a new sign-in.")
        if logout and provider == "xhamster":
            return ""
        if logout and provider == "pornhub":
            node = tree.css_first('.profileData a.username[href*="/users/"]')
            if node is not None:
                path = _account_link(sites[provider], node.attributes.get("href", ""), provider)
                match = re.fullmatch(r"/users/([^/]+)/?", path)
                if match:
                    name = unquote(match[1])
                    if name not in {".", ".."} and re.fullmatch(r"[\w.-]+", name):
                        return name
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


def bind_xvideos_account(client, tokens):
    """Keep the original cookie scopes when the SDK creates its account handle."""
    client.get_account(cookies=tokens)
    jar = client.core.session.cookies.jar
    for cookie in list(jar):
        if not cookie.domain and cookie.name in XVIDEOS_TOKENS:
            jar.clear(cookie.domain, cookie.path, cookie.name)


async def connect_xvideos_cookies(client: Any, cookies: Any, *, browser_jar: Any = None) -> bool:
    """Scope manually supplied tokens to the site, then verify the session."""
    values = {name: cookies[name] for name in XVIDEOS_TOKENS if cookies.get(name)}
    client.account = None
    missing = [name for name in XVIDEOS_TOKENS if name not in values]
    if missing:
        raise InvalidCredentials(
            "XVideos session is incomplete. Missing cookies: " + ", ".join(missing)
            + ". Sign in again in the selected browser or supply both session tokens."
        )
    client.core.session.cookies.clear()
    if browser_jar is not None:
        client.core.session.cookies.update(browser_jar)
    else:
        host = ACCOUNT_PROVIDERS["xvideos"].cookie_host
        for name, value in values.items():
            client.core.session.cookies.set(name, value, domain="." + host, path="/")
    try:
        bind_xvideos_account(client, values)
        await verify_account_session(client, "xvideos")
    except BaseException:
        client.account = None
        raise
    return client.account is not None


def parse_cookie_header(header: str) -> dict[str, str]:
    """Accept the Cookie request header copied from a signed-in provider page."""
    value = header.strip()
    if value.lower().startswith("cookie:"):
        value = value[7:].strip()
    if not value or not header.strip().replace("\t", " ").isprintable():
        raise AccountSessionError("Enter the Cookie header from a signed-in provider request.")
    result = {}
    for pair in value.rstrip(";").split(";"):
        name, separator, content = pair.strip().partition("=")
        if not separator or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name):
            raise AccountSessionError("Expected cookie name=value pairs separated by semicolons.")
        if not content.isprintable() or (name in result and result[name] != content):
            raise AccountSessionError("Enter one unambiguous Cookie header from a signed-in request.")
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
            clear_provider_session(client.account)
        client.account = previous
        raise
    if previous is not None and previous is not client.account:
        clear_provider_session(previous)
    return True


def history_browser(client) -> str | None:
    """Return the browser linked to this existing account for local lists."""
    return getattr(getattr(client, "account", None), "browser", None)


def account_ready(client, provider: str) -> bool:
    """Check the local collection handle without creating or verifying a client."""
    if provider not in ACCOUNT_PROVIDERS or getattr(client, "account", None) is None:
        return False
    return provider != "pornhub" or bool(getattr(client, "logged", False))


async def _connect_xhamster(client, cookies) -> bool:
    client.account = None
    if client.core.session is None:
        client.core.initialize_session()
    if client.core.session is None:
        raise AccountSessionError("Could not initialize the XHamster session.")
    client.core.session.cookies.clear()
    account = await client.login(username="", password="", cookies=cookies)
    await verify_account_session(client, "xhamster")
    client.account = account
    return account is not None


async def import_account_browser(client, provider, browser_name=None, username="") -> bool:
    """Try separate sessions, stopping on success, cancellation or a transport error."""
    failure = None
    async with aclosing(browser_sessions(provider, browser_name)) as sessions:
        async for name, jar in sessions:
            try:
                if provider == "pornhub":
                    return await connect_pornhub_cookies(client, jar, username)
                if provider == "xhamster":
                    return await _connect_xhamster(client, jar)
                if provider == "xvideos":
                    tokens = {c.name: c.value for c in jar if c.name in XVIDEOS_TOKENS and c.value}
                    if len(tokens) != len(XVIDEOS_TOKENS):
                        continue
                    return await connect_xvideos_cookies(client, tokens, browser_jar=jar)
                return await connect_account_cookies(client, provider, jar, browser_name=name)
            except (SessionExpired, SessionUnconfirmed) as error:
                failure = error
    if failure is not None:
        raise failure
    raise CookiesNotFound()


async def login_account(client, provider: str, *, username="", password="", tokens=None,
                        browser=False, browser_name=None) -> bool:
    """Authenticate an isolated candidate owned by the calling frontend."""
    if provider not in ACCOUNT_PROVIDERS:
        raise AccountSessionError("Unknown account provider.")
    username = username.strip()
    if browser:
        return await import_account_browser(client, provider, browser_name, username)
    if provider in COOKIE_ACCOUNT_PROVIDERS:
        return await connect_account_cookies(client, provider, dict(tokens or {}))
    if provider == "xvideos":
        return await connect_xvideos_cookies(client, tokens or {})
    if provider == "xhamster":
        if tokens:
            return await _connect_xhamster(client, dict(tokens))
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", username):
            raise InvalidCredentials("XHamster requires your email address, not your username.")
        if not password:
            return False
        client.account = await client.login(username=username, password=password)
        return client.account is not None

    if provider != "pornhub":
        raise AccountSessionError("Unsupported login method.")
    # PornHub's SDK reads credentials from the client during login only.
    client.credentials.update(email=username, password=password)
    try:
        return bool(await client.login())
    finally:
        client.credentials.update(email="", password="")


def account_list_name(item):
    name = first_media_value(item, "name", "title", "username") or type(item).__name__
    if type(item).__module__.startswith("tnaflix_api.") and type(item).__name__ == "Category":
        return f"{name} (category)"
    return name


async def account_lists(provider, account, source):
    collection = account_collection(provider, source)
    methods = {"collections": "get_collections", "playlists": "get_playlists", "subscriptions": "get_subscriptions",
               "favorite_albums": "get_favorite_albums", "subscription_albums": "get_subscription_albums"}
    name = methods.get(collection.key) if collection and collection.choose_list else None
    method = getattr(account, name, None) if name else None
    if not callable(method):
        raise AccountSessionError("This collection does not support list selection.")
    items = []
    skipped = False
    listing = method(pages="all", iterator_config=_account_video_iterator_config())
    async with aclosing(account_entries(listing)) as stream:
        async for result in stream:
            try:
                items.append(unwrap_scrape_result(result))
            except Exception as error:
                if stops_listing(error) or account_page_failure(error) == "expired":
                    raise
                skipped = True
    if skipped and not items:
        raise AccountSessionError("Could not read the account lists.")
    return items


def _account_page_error(context: ScrapeErrorContext) -> ErrorAction:
    """A missing later page ends pagination; first-page/auth failures stay visible."""
    if context.page_index > 0 and account_page_failure(context.error) == "failed":
        statuses = {code for error in provider_errors(context.error)
                    if isinstance(code := getattr(error, "status_code", None), int)}
        if statuses == {404}:
            return ErrorAction.SKIP
    return ErrorAction.YIELD


def _account_video_iterator_config(*, post: bool = False) -> IteratorConfig:
    """Keep authenticated iteration at the collection listing."""
    return make_iterator_config(load_specific_sources=(), page_request_method="POST" if post else "GET",
                                page_error_mode=ErrorMode.YIELD, item_error_mode=ErrorMode.YIELD,
                                page_error_handler=_account_page_error)


def account_videos(provider, account, source, *, pages=None, playlist_url="", container=None,
                   history_ids=None, video_ids=None):
    """Stream account listings until the caller stops or the provider is exhausted."""
    collection = account_collection(provider, source)
    if collection is None:
        raise AccountSessionError("Unknown account list.")
    source = collection.key
    definition = ACCOUNT_PROVIDERS[provider]
    options = {
        "pages": "all" if pages is None else pages,
        "iterator_config": _account_video_iterator_config(post=provider == "xvideos"),
    }
    if provider == "pornhub":
        if source == "feed":
            return account.get_feed(section="videos", **options), "PornHub subscription feed"
        if source == "history":
            return account.get_history(**options), "PornHub watch history"
        if source == "recommended":
            return account.get_recommended(**options), "PornHub recommendations"
        return account.get_favorites(**options), "PornHub favorites"
    if provider == "xhamster":
        if source == "liked":
            return account.get_liked_videos(**options), "XHamster liked videos"
        if not valid_xhamster_playlist_url(playlist_url):
            raise AccountSessionError("Please enter a valid XHamster account playlist URL.")
        return account.get_account_playlist(url=playlist_url.strip(), **options), "XHamster account playlist"
    if provider == "xvideos":
        if source == "watch_later":
            return account.get_watch_later_videos(**options), "XVideos watch later"
        if source == "history":
            # The pinned provider's method reads /history/, despite its name.
            return account.get_recommended_videos(**options), "XVideos watch history"
        return account.get_liked_videos(**options), "XVideos liked videos"
    if collection.local_input == "history_ids" and history_ids is not None:
        options["history_ids"] = history_ids
    elif collection.local_input == "video_ids" and video_ids is not None:
        options["video_ids"] = video_ids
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
    methods = {
        "favorites": "get_favorites", "feed": "get_subscription_videos",
        "liked": "get_liked_videos", "history": "get_history",
        "following": "get_following_videos", "saved": "get_saved_videos",
        "watch_later": "get_watch_later_videos" if provider == "beeg" else "get_watch_later",
    }
    method = getattr(account, methods.get(source, ""), None)
    if not callable(method):
        raise AccountSessionError("This account list is unavailable.")
    return method(**options), f"{definition.name} {collection.label}"
