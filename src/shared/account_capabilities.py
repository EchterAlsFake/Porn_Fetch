"""Account controls available in Porn Fetch, independent of provider transport."""

from dataclasses import dataclass
from typing import Literal

import youporn_api

from .supported_websites import supported_websites
from .translation_markers import QT_TRANSLATE_NOOP


@dataclass(frozen=True, slots=True)
class AccountCollection:
    key: str
    label: str
    url_hint: str = ""
    choose_list: bool = False


@dataclass(frozen=True, slots=True)
class AccountProvider:
    key: str
    name: str
    login: Literal["password", "tokens", "cookie_header"] | None = None
    browser_import: Literal["cookies"] | None = None
    email_required: bool = False
    collections: tuple[AccountCollection, ...] = ()
    icon: str = ""
    creator_import: bool = False


_HISTORY = AccountCollection("history", QT_TRANSLATE_NOOP("AccountPage", "Watch history"))
_LIKED = AccountCollection("liked", QT_TRANSLATE_NOOP("AccountPage", "Liked videos"))

_EMPFLIX_TNAFLIX_COLLECTIONS = (
    AccountCollection("watch_later", QT_TRANSLATE_NOOP("AccountPage", "Watch later")),
    _HISTORY,
    _LIKED,
    AccountCollection("favorites", QT_TRANSLATE_NOOP("AccountPage", "Favorite videos")),
    AccountCollection("playlists", QT_TRANSLATE_NOOP("AccountPage", "Playlists"), choose_list=True),
    AccountCollection("subscriptions", QT_TRANSLATE_NOOP("AccountPage", "Subscriptions"), choose_list=True),
)

# Each entry describes existing application support, including any input the
# account flow needs. Sites outside this mapping use the same unavailable state.
ACCOUNT_PROVIDERS = {
    "pornhub": AccountProvider(
        "pornhub", "PornHub", "password", "cookies", creator_import=True,
        collections=(
            _HISTORY,
            AccountCollection("recommended", QT_TRANSLATE_NOOP("AccountPage", "Recommendations")),
            AccountCollection("feed", QT_TRANSLATE_NOOP("AccountPage", "Subscription feed")),
            AccountCollection("favorites", QT_TRANSLATE_NOOP("AccountPage", "Favorites")),
        ),
    ),
    "beeg": AccountProvider(
        "beeg", "Beeg", "cookie_header", "cookies", creator_import=True,
        collections=(
            AccountCollection("following", QT_TRANSLATE_NOOP("AccountPage", "Following feed")),
            AccountCollection("subscriptions", QT_TRANSLATE_NOOP("AccountPage", "Followed creators"), choose_list=True),
            AccountCollection("saved", QT_TRANSLATE_NOOP("AccountPage", "Saved videos")),
            AccountCollection("collections", QT_TRANSLATE_NOOP("AccountPage", "Saved collections"), choose_list=True),
            _LIKED,
            AccountCollection("watch_later", QT_TRANSLATE_NOOP("AccountPage", "Watch later")),
        ),
    ),
    "empflix": AccountProvider(
        "empflix", "EMPFlix", "cookie_header", "cookies", creator_import=True,
        collections=_EMPFLIX_TNAFLIX_COLLECTIONS,
    ),
    "tnaflix": AccountProvider(
        "tnaflix", "TNAFlix", "cookie_header", "cookies", creator_import=True,
        collections=_EMPFLIX_TNAFLIX_COLLECTIONS,
    ),
    "eporner": AccountProvider(
        "eporner", "EPorner", "cookie_header", "cookies", creator_import=True,
        collections=(
            AccountCollection("subscriptions", QT_TRANSLATE_NOOP("AccountPage", "Subscriptions"), choose_list=True),
            AccountCollection("watch_later", QT_TRANSLATE_NOOP("AccountPage", "Watch later")),
            AccountCollection("favorites", QT_TRANSLATE_NOOP("AccountPage", "Favorite videos")),
            _HISTORY,
            AccountCollection("playlists", QT_TRANSLATE_NOOP("AccountPage", "Playlists"), choose_list=True),
        ),
    ),
    "porntrex": AccountProvider(
        "porntrex", "PornTrex", "cookie_header", "cookies", creator_import=True,
        collections=(
            AccountCollection("playlists", QT_TRANSLATE_NOOP("AccountPage", "Playlists"), choose_list=True),
            AccountCollection("favorites", QT_TRANSLATE_NOOP("AccountPage", "Favorite videos")),
            AccountCollection("favorite_albums", QT_TRANSLATE_NOOP("AccountPage", "Favorite albums"), choose_list=True),
            AccountCollection("subscriptions", QT_TRANSLATE_NOOP("AccountPage", "Subscribed members"), choose_list=True),
            AccountCollection("feed", QT_TRANSLATE_NOOP("AccountPage", "Subscription videos")),
            AccountCollection("subscription_albums", QT_TRANSLATE_NOOP("AccountPage", "Subscription albums"), choose_list=True),
        ),
    ),
    "redgifs": AccountProvider(
        "redgifs", "RedGIFs", "cookie_header", "cookies", creator_import=True,
        collections=(
            AccountCollection("liked_gifs", QT_TRANSLATE_NOOP("AccountPage", "Liked GIFs")),
            AccountCollection("liked_images", QT_TRANSLATE_NOOP("AccountPage", "Liked images")),
            AccountCollection("collections", QT_TRANSLATE_NOOP("AccountPage", "Collections"), choose_list=True),
            AccountCollection("subscriptions", QT_TRANSLATE_NOOP("AccountPage", "Following"), choose_list=True),
        ),
    ),
    "redtube": AccountProvider(
        "redtube", "RedTube", "cookie_header", "cookies", creator_import=True,
        collections=(
            _HISTORY, _LIKED,
            AccountCollection("favorites", QT_TRANSLATE_NOOP("AccountPage", "Favorites")),
            AccountCollection("playlists", QT_TRANSLATE_NOOP("AccountPage", "Playlists"), choose_list=True),
            AccountCollection("subscriptions", QT_TRANSLATE_NOOP("AccountPage", "Subscriptions"), choose_list=True),
        ),
    ),
    "tube8": AccountProvider(
        "tube8", "Tube8", "cookie_header", "cookies", creator_import=True,
        collections=(
            AccountCollection("favorites", QT_TRANSLATE_NOOP("AccountPage", "Favorites")),
            AccountCollection("subscriptions", QT_TRANSLATE_NOOP("AccountPage", "Subscriptions"), choose_list=True),
            _HISTORY,
        ),
    ),
    "xnxx": AccountProvider(
        "xnxx", "XNXX", "cookie_header", "cookies", collections=(_LIKED, _HISTORY),
    ),
    "youjizz": AccountProvider(
        "youjizz", "YouJizz", "cookie_header", "cookies",
        collections=(_HISTORY, AccountCollection("favorites", QT_TRANSLATE_NOOP("AccountPage", "Favorites"))),
    ),
    "xhamster": AccountProvider(
        "xhamster", "XHamster", "password", "cookies", email_required=True,
        collections=(
            _LIKED,
            AccountCollection(
                "playlist", QT_TRANSLATE_NOOP("AccountPage", "Account playlist"),
                "https://xhamster.com/my/playlists/...",
            ),
        ),
    ),
    "xvideos": AccountProvider(
        "xvideos", "XVideos", "tokens", "cookies",
        collections=(
            AccountCollection("watch_later", QT_TRANSLATE_NOOP("AccountPage", "Watch later")),
            _HISTORY,
            _LIKED,
        ),
    ),
}


# Older public YouPorn wheels still support anonymous browsing.
if hasattr(youporn_api.Client, "get_account") and hasattr(getattr(youporn_api, "Account", None), "copy_session_cookies"):
    ACCOUNT_PROVIDERS["youporn"] = AccountProvider(
        "youporn", "YouPorn", "cookie_header", "cookies", creator_import=True,
        collections=(
            AccountCollection("collections", QT_TRANSLATE_NOOP("AccountPage", "Collections"), choose_list=True),
            AccountCollection("favorites", QT_TRANSLATE_NOOP("AccountPage", "Favorites")),
            AccountCollection("subscriptions", QT_TRANSLATE_NOOP("AccountPage", "Subscriptions"), choose_list=True),
            _HISTORY,
        ),
    )


COOKIE_ACCOUNT_PROVIDERS = frozenset(
    key for key, provider in ACCOUNT_PROVIDERS.items() if provider.login == "cookie_header"
)


def account_provider_key(value: str) -> str:
    """Resolve account display names and provider IDs to the same ID."""
    key = value.strip().casefold()
    return next((provider.key for provider in ACCOUNT_PROVIDERS.values()
                 if provider.name.casefold() == key), key)


def account_providers() -> tuple[AccountProvider, ...]:
    return (
        *ACCOUNT_PROVIDERS.values(),
        *(AccountProvider(site["id"], site["name"]) for site in supported_websites()
          if site["id"] not in ACCOUNT_PROVIDERS),
    )
