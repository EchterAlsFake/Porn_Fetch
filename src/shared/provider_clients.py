"""Qt-free provider construction, locale preferences and resource cleanup."""
from __future__ import annotations

import asyncio
import inspect
import logging
import re
from copy import copy
from typing import Any, Callable

from .async_utils import wait_for_completion


def locale_headers_and_cookies(locale: str) -> tuple[dict[str, str], dict[str, str]]:
    normalized = (locale or "en-US").strip().replace("_", "-")
    # Only a language tag may supply cookie values, never extra header fields.
    if not re.fullmatch(r"[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{1,8})*", normalized):
        normalized = "en-US"
    parts = normalized.split("-", 1)
    language = parts[0].casefold()
    canonical = language if len(parts) == 1 else f"{language}-{parts[1].upper()}"
    accept = f"{canonical},{language};q=0.9,en-US;q=0.8,en;q=0.7"
    if language == "en":
        accept = f"{canonical},en;q=0.9"
    return {"Accept-Language": accept}, {
        "lang": language, "language": language, "locale": canonical,
    }


def provider_configuration(runtime: Any, *, account: bool) -> Any:
    """Never seed an anonymous session from a caller's cookie jar."""
    config = copy(runtime)
    if hasattr(config, "cookies"):
        if account:
            config.cookies = dict(runtime.cookies or {})
        else:
            locale = getattr(runtime, "locale", None)
            config.cookies = locale_headers_and_cookies(locale.split(",")[0])[1] if locale else None
    return config


def apply_locale(core: Any) -> None:
    # Providers may overwrite the header in their constructor. A refreshed
    # session may also contain old language cookies scoped to specific hosts.
    session = core.session
    if session is None:
        raise RuntimeError("Provider session was not initialized")
    locale = core.configuration.locale
    if not isinstance(locale, str) or not locale:
        return
    session.headers["Accept-Language"] = locale
    cookies = locale_headers_and_cookies(locale.split(",")[0])[1]
    for name in cookies:
        session.cookies.delete(name)
    session.cookies.update(cookies)


def create_provider_client(factory: Callable[..., Any], core: Any) -> Any:
    """Invoke each constructor exactly once. The caller owns the core on failure."""
    client = factory(core=core)
    if hasattr(core, "initialize_session"):
        if core.session is None:
            core.initialize_session()
        apply_locale(core)
    return client


class ProviderCleanup:
    """Retire sessions from synchronous constructors and join them at shutdown."""

    def __init__(self, logger: logging.Logger) -> None:
        self._logger = logger
        self._pending: dict[int, Any] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self.failed = False

    def add(self, resource: Any) -> None:
        self._pending[id(resource)] = resource

    def schedule(self) -> asyncio.Task[None] | None:
        if not self._pending:
            return None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None  # The next async drain will close these resources.
        resources = list(self._pending.values())
        self._pending.clear()
        task = loop.create_task(self._close_all(resources), name="close-provider-sessions")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _close_all(self, resources: list[Any]) -> None:
        async def close(resource):
            result = resource.close()
            if inspect.isawaitable(result):
                await result

        results = await asyncio.gather(*(close(r) for r in resources), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException):
                self.failed = True
                self._logger.error("Could not close provider session (%s)", type(result).__name__)

    async def drain(self) -> None:
        self.schedule()
        if self._tasks:
            await wait_for_completion(asyncio.gather(*self._tasks))
