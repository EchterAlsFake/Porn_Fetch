"""Lazily own independent public and account clients for the GUI."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from copy import copy
from typing import Any

from base_api import Cache

from src.shared.account_capabilities import ACCOUNT_PROVIDERS
from src.shared.account_clients import clear_account_session
from src.shared.provider_clients import ProviderCleanup, apply_locale, create_provider_client, provider_configuration
from src.shared.provider_routing import provider_client_class
from src.shared.route_guard import RouteGuard
from src.shared.tor_transport import MediaCore

logger = logging.getLogger(__name__)


class ClientRegistry:
    def __init__(self, config: Any, settings: Any) -> None:
        self.config = config
        self.settings = settings
        self.core = MediaCore(configuration=config, settings=settings)
        self._public: dict[str, Any] = {}
        self._accounts: dict[str, Any] = {}
        self._cleanup = ProviderCleanup(logger)

    def cores(self) -> Iterator[MediaCore]:
        yield self.core
        for clients in (self._public, self._accounts):
            for client in clients.values():
                yield client.core

    def _account_config(self):
        return provider_configuration(self.config, account=True)

    def _create(self, provider: str, core: MediaCore) -> Any:
        try:
            return create_provider_client(provider_client_class(provider), core)
        except BaseException:
            self._cleanup.add(core)
            self.schedule_cleanup()
            raise

    def public_client(self, provider: str) -> Any:
        if provider not in self._public:
            core = MediaCore(configuration=self.config, settings=self.settings)
            self._public[provider] = self._create(provider, core)
        return self._public[provider]

    def existing_account(self, provider: str) -> Any | None:
        return self._accounts.get(provider)

    def account_client(self, provider: str) -> Any:
        if provider not in ACCOUNT_PROVIDERS:
            raise KeyError(provider)
        if provider not in self._accounts:
            core = MediaCore(configuration=self._account_config(), settings=self.settings, account_only=True)
            self._accounts[provider] = self._create(provider, core)
        return self._accounts[provider]

    def new_account_client(self, provider: str) -> Any:
        """A login attempt owns a separate session until authentication succeeds."""
        original = self.account_client(provider).core
        core = original.clone_for_retry(self._account_config())
        core.default_headers.update(original.default_headers)
        return self._create(provider, core)

    def replace_account_client(self, provider: str, client: Any) -> Any:
        previous = self.account_client(provider)
        if not client.core.account_only or client.core is previous.core:
            raise ValueError("Account replacement requires an isolated account session")
        self._accounts[provider] = client
        return previous

    def _detach(self, core: MediaCore) -> None:
        if core.session is not None:
            self._cleanup.add(core.session)
            core.session = None
        fallback = core.detach_dns_fallback()
        if fallback is not None:
            self._cleanup.add(fallback)

    def _rotate_anonymous_client(self) -> MediaCore | None:
        # RedGIFs keeps an anonymous token and session ID on its API object.
        # Old media may retain that same object, so retire the entire client.
        previous = self._public.pop("redgifs", None)
        if previous is None:
            return
        old = previous.core
        self._detach(old)
        old.reset_identity()
        old.configuration = copy(self.config)
        old.configuration.route_guard = RouteGuard()
        old.configuration.route_guard.revoke()
        fresh = MediaCore(configuration=self.config, settings=self.settings)
        fresh._cooldowns = old._cooldowns
        self._public["redgifs"] = self._create("redgifs", fresh)
        return fresh

    def refresh(self, *, new_identity: bool) -> None:
        """Keep live client handles stable. A failed batch must not leave a mixed route."""
        try:
            rotated = self._rotate_anonymous_client() if new_identity else None
            for core in self.cores():
                if core is rotated:
                    continue
                previous = core.session
                self._detach(core)
                # A login candidate may have inherited the original route for retries.
                core._source_preferences = None
                if new_identity:
                    core.reset_identity()
                if core.account_only:
                    core.configuration = self._account_config()
                core.cache = Cache(core.configuration)
                core.default_headers["Accept-Language"] = self.config.locale
                core.initialize_session()
                session = core.session
                if session is None:
                    raise RuntimeError("Provider session was not initialized")
                if not new_identity and previous is not None:
                    session.cookies.update(previous.cookies)
                    session.headers.update(previous.headers)
                apply_locale(core)
        except Exception:
            self.settings.route_guard.revoke()
            for core in self.cores():
                self._detach(core)
                core.reset_identity()
                core.configuration = self._account_config() if core.account_only else self.config
            raise
        finally:
            self.schedule_cleanup()

    def update_caches(self) -> None:
        for core in self.cores():
            if core.account_only:
                core.configuration = self._account_config()
            core.cache = Cache(core.configuration)

    async def close_retired(self) -> None:
        await self._cleanup.drain()

    def schedule_cleanup(self) -> asyncio.Task[None] | None:
        return self._cleanup.schedule()

    async def close_all(self) -> None:
        for provider, client in self._accounts.items():
            clear_account_session(provider, client)
        for core in self.cores():
            self._cleanup.add(core)
        self._accounts.clear()
        self._public.clear()
        await self._cleanup.drain()
