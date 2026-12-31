"""Own the terminal application's provider sessions."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncIterator, Callable, Mapping

from src.shared.account_capabilities import ACCOUNT_PROVIDERS
from src.shared.account_clients import clear_account_session, close_account_client
from src.shared.async_utils import wait_for_completion
from src.shared.error_reporting import measure_video_lookup
from src.shared.provider_clients import ProviderCleanup, create_provider_client, provider_configuration
from src.shared.provider_routing import (
    PROVIDER_MODULES,
    ContentKind,
    Route,
    classify_container,
    container_stream,
    listing_config,
    provider_client_class,
    resolve_container,
    resolve_gallery,
    resolve_video,
    route_url,
    unwrap_scrape_result,
)
from src.shared.public_media import (
    PublicMediaUnavailableError,
    RestrictedMediaError,
    check_public_host,
    rejected_public_media,
)

__all__ = ["PROVIDER_MODULES", "ClientPool", "ContentKind", "ProviderCleanupError", "Route", "route_url", "unwrap_scrape_result"]

logger = logging.getLogger(__name__)


class ProviderCleanupError(RuntimeError):
    """At least one provider failed to close after every cleanup was attempted."""


class ClientPool:
    """Own one isolated BaseCore and API client for each supported provider."""

    def __init__(
        self,
        runtime_config: Any,
        *,
        client_factories: Mapping[str, Callable[..., Any]] | None = None,
        core_factory: Callable[..., Any] | None = None,
        reporting_enabled: Callable[[], bool] = lambda: False,
    ) -> None:
        self.reporting_enabled = reporting_enabled
        self.runtime_config = runtime_config
        self._factories = dict(client_factories or {})
        self._core_factory = core_factory
        self.clients: dict[str, Any] = {}
        self.cores: dict[str, Any] = {}
        self._accounts: dict[str, Any] = {}
        self._account_cores: dict[str, Any] = {}
        self._cleanup = ProviderCleanup(logger)
        self._close_task: asyncio.Task[None] | None = None

    def _make_core(self, account: bool) -> Any:
        configuration = provider_configuration(self.runtime_config, account=account)
        if self._core_factory:
            core = self._core_factory(configuration)
            core.account_only = account
            return core
        from src.shared.tor_transport import MediaCore
        return MediaCore(configuration=configuration, account_only=account)

    def client(self, provider: str) -> Any:
        return self._client(provider, self.clients, self.cores, account=False)

    @property
    def eporner_account(self):
        return getattr(self._accounts.get("eporner"), "account", None)

    def account_client(self, provider: str) -> Any:
        if provider not in ACCOUNT_PROVIDERS:
            raise ValueError(f"accounts are not supported for {provider}")
        return self._client(provider, self._accounts, self._account_cores, account=True)

    def existing_account_client(self, provider: str) -> Any | None:
        return self._accounts.get(provider)

    def new_account_client(self, provider: str) -> Any:
        if provider not in ACCOUNT_PROVIDERS:
            raise ValueError(f"accounts are not supported for {provider}")
        return self._create(provider, account=True)[0]

    def replace_account_client(self, provider: str, candidate: Any) -> Any | None:
        if self._close_task is not None:
            raise RuntimeError("client pool is closed")
        if provider not in ACCOUNT_PROVIDERS:
            raise ValueError(f"accounts are not supported for {provider}")
        previous = self._accounts.get(provider)
        if not candidate.core.account_only or (previous is not None and candidate.core is previous.core):
            raise ValueError("Account replacement requires an isolated account session")
        self._accounts[provider] = candidate
        self._account_cores[provider] = candidate.core
        return previous

    async def expire_account(self, provider: str, client: Any) -> None:
        # A late response from an old collection must not sign out its replacement.
        if self._accounts.get(provider) is client:
            del self._accounts[provider]
            del self._account_cores[provider]
            await close_account_client(provider, client)

    def _client(self, provider: str, clients: dict, cores: dict, *, account: bool) -> Any:
        if provider not in clients:
            clients[provider], cores[provider] = self._create(provider, account=account)
        return clients[provider]

    def _create(self, provider: str, *, account: bool) -> tuple[Any, Any]:
        if self._close_task is not None:
            raise RuntimeError("client pool is closed")
        if provider not in PROVIDER_MODULES:
            raise ValueError(f"unsupported provider: {provider}")
        factory = self._factories.get(provider)
        if factory is None:
            factory = provider_client_class(provider)
        core = self._make_core(account)
        try:
            return create_provider_client(factory, core), core
        except BaseException:
            self._cleanup.add(core)
            self._cleanup.schedule()
            raise

    async def close(self) -> None:
        if self._close_task is None:
            for provider, client in self._accounts.items():
                clear_account_session(provider, client)
            for core in (*self.cores.values(), *self._account_cores.values()):
                self._cleanup.add(core)
            self.clients.clear()
            self.cores.clear()
            self._accounts.clear()
            self._account_cores.clear()
            self._close_task = asyncio.create_task(self._cleanup.drain())
        await wait_for_completion(self._close_task)
        if self._cleanup.failed:
            raise ProviderCleanupError("Could not close all provider sessions")

    async def __aenter__(self) -> "ClientPool":
        return self

    async def __aexit__(self, exc_type, *_: object) -> None:
        try:
            await self.close()
        except ProviderCleanupError:
            # A logged cleanup failure must not mask the original exception.
            if exc_type is None:
                raise

    async def resolve(self, url: str, *, pages: int | str = 5, iterator_config=None) -> tuple[Route, Any]:
        check_public_host(url)
        route = route_url(url)
        client = self.client(route.provider)
        if route.kind == ContentKind.VIDEO:
            try:
                with measure_video_lookup(self.reporting_enabled):
                    return route, await resolve_video(client, route)
            except RestrictedMediaError:
                raise
            except Exception as error:
                if rejected_public_media(error):
                    raise PublicMediaUnavailableError() from error
                raise
        if route.kind == ContentKind.GALLERY:
            return route, await resolve_gallery(client, route)
        target = await resolve_container(
            client, route, pages=pages, iterator_config=iterator_config, listing_only=iterator_config is not None,
        )
        return classify_container(route, target), target

    async def media_stream(
        self, url: str, *, pages: int | str = 5, raw_results: bool = False, profile_mode: str | None = None,
    ) -> AsyncIterator[Any]:
        # Let the caller handle listing failures at the item boundary.
        config = listing_config(yield_errors=True) if raw_results else None
        route, source = await self.resolve(url, pages=pages, iterator_config=config)
        if route.kind in {ContentKind.VIDEO, ContentKind.GALLERY}:
            yield source
            return
        stream = container_stream(
            source, pages=pages, provider=route.provider, iterator_config=config,
            profile_mode=route.profile_mode or profile_mode or getattr(self.runtime_config, "profile_video_mode", "videos"),
        )
        try:
            async for item in stream:
                yield item if raw_results else unwrap_scrape_result(item)
        finally:
            close = getattr(stream, "aclose", None)
            if close:
                await close()
