"""Translate GUI account inputs and state into shared provider operations."""
from collections.abc import AsyncIterator

from src.backend import clients
from src.shared.account_capabilities import COOKIE_ACCOUNT_PROVIDERS, account_provider_key
from src.shared.errors import LoginError
from src.shared.provider_accounts import (
    AccountSessionError,
    account_ready,
    account_videos,
    login_account,
    parse_cookie_header,
)


async def authenticate_account(client, provider: str, identity: str, secret: str, browser: bool) -> bool:
    if browser:
        return await login_account(client, provider, browser=True)
    if provider in COOKIE_ACCOUNT_PROVIDERS:
        return await login_account(client, provider, tokens=parse_cookie_header(secret))
    if provider == "xvideos":
        tokens = {"session_token": identity.strip(), "session_token_auth": secret.strip()}
        return await login_account(client, provider, tokens=tokens)
    return await login_account(client, provider, username=identity, password=secret)


def provider_is_logged_in(provider: str) -> bool:
    key = account_provider_key(provider)
    return account_ready(clients.existing_account_client(key), key)


def get_account_video_iterator(
    provider: str, collection: str, playlist_url: str = "", *, container=None,
) -> tuple[AsyncIterator, str]:
    key = account_provider_key(provider)
    client = clients.existing_account_client(key)
    if client is None or not account_ready(client, key):
        raise LoginError(f"Please log in to {provider} before fetching account videos.")
    # The GUI reuses the optional playlist field for pasted local history IDs.
    value = playlist_url.strip()
    try:
        return account_videos(
            key, client.account, collection, container=container, playlist_url=value,
            history_ids=value or None, video_ids=value or None,
        )
    except AccountSessionError as error:
        raise LoginError(str(error)) from error
