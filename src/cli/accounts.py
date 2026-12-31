"""Memory-only account login and collection routing."""
from __future__ import annotations

from collections.abc import AsyncGenerator, Mapping
from typing import Any

from src.shared.account_capabilities import account_provider_key
from src.shared.account_clients import close_account_client
from src.shared.provider_accounts import (
    AccountSessionError,
    account_entries,
    account_lists,
    account_page_failure,
    account_ready,
    account_videos,
    history_browser,
    login_account,
)

from .providers import ClientPool


class AccountService:
    def __init__(self, pool: ClientPool) -> None:
        self.pool = pool

    def history_browser(self, provider: str = "youjizz") -> str | None:
        return history_browser(self.pool.existing_account_client(account_provider_key(provider)))

    def logged_in(self, provider: str) -> bool:
        key = account_provider_key(provider)
        return account_ready(self.pool.existing_account_client(key), key)

    async def login(
        self,
        provider: str,
        *,
        username: str = "",
        password: str = "",
        tokens: Mapping[str, str] | None = None,
        browser: bool = False,
        browser_name: str | None = None,
    ) -> bool:
        key = account_provider_key(provider)
        candidate = self.pool.new_account_client(key)
        # Keep the working account untouched until the replacement is verified.
        disposable = candidate
        try:
            if not await login_account(candidate, key, username=username, password=password, tokens=tokens,
                                       browser=browser, browser_name=browser_name):
                return False
            disposable = self.pool.replace_account_client(key, candidate)
            return True
        finally:
            if disposable is not None:
                await close_account_client(key, disposable)

    def _connected(self, key: str):
        client = self.pool.existing_account_client(key)
        if client is None or not account_ready(client, key):
            raise AccountSessionError("A connected account is required.")
        return client

    async def lists(self, provider: str, source: str):
        key = account_provider_key(provider)
        client = self._connected(key)
        try:
            return await account_lists(key, client.account, source)
        except Exception as error:
            if account_page_failure(error) == "expired":
                await self.pool.expire_account(key, client)
            raise

    def collection(
        self, provider: str, collection: str, playlist_url: str = "", *, pages: int | None = None,
        container=None, history_ids: str | None = None, video_ids: str | None = None,
    ) -> tuple[AsyncGenerator[Any, None], str]:
        key = account_provider_key(provider)
        client = self._connected(key)
        stream, label = account_videos(key, client.account, collection, playlist_url=playlist_url, pages=pages,
                                       container=container, history_ids=history_ids, video_ids=video_ids)
        return account_entries(stream, on_expired=lambda: self.pool.expire_account(key, client)), label
