"""Minimal asynchronous client for the PocketBase REST API."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from src.shared.async_utils import wait_for_completion
from src.shared.network_policy import is_loopback

from .errors import PocketBaseError


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


# The bundled database is local. Never forward its credentials or queries to
# a system proxy, or follow a redirect to a different service.
urlopen = build_opener(ProxyHandler({}), _NoRedirect()).open


class PocketBaseClient:
    """Small async client for the PocketBase endpoints used by this application."""

    def __init__(self, base_url: str, timeout: float = 10.0):
        try:
            parts = urlsplit(base_url)
            host = parts.hostname
            if (parts.scheme not in {"http", "https"} or not host or not is_loopback(host)
                    or parts.username is not None or parts.port == 0 or parts.path not in ("", "/")
                    or parts.query or parts.fragment or any(c.isspace() for c in base_url)):
                raise ValueError
        except ValueError:
            raise PocketBaseError("PocketBase requires a local loopback endpoint.") from None
        # Rebuild the authority from the validated host, never from raw input.
        address = f"[{host}]" if ":" in host else host
        self._base_url = f"{parts.scheme}://{address}" + (f":{parts.port}" if parts.port else "")
        self.timeout = timeout
        self.token = ""
        self.batch_settings_lock = asyncio.Lock()
        self.ensure_running: Callable[[], Awaitable[None]] | None = None
        self._closed = False
        self._writers: set[asyncio.Task] = set()

    @property
    def base_url(self) -> str:
        return self._base_url

    async def close(self) -> None:
        self._closed = True
        self.ensure_running = None
        if self._writers:
            await asyncio.wait(self._writers)
        self.token = ""

    def adopt_session(self, session: PocketBaseClient) -> None:
        """Keep existing repository references and locks across a child restart."""
        self._base_url, self.token = session.base_url, session.token

    async def authenticate(self, email: str, password: str) -> None:
        self.token = ""
        response = await self.request(
            "POST",
            "/api/collections/_superusers/auth-with-password",
            {"identity": email, "password": password},
            authenticated=False,
        )
        token = response.get("token") if isinstance(response, dict) else None
        if not isinstance(token, str) or not token or not token.isascii() or not token.isprintable() or " " in token:
            raise PocketBaseError("PocketBase returned an invalid authentication token.")
        if self._closed:
            raise PocketBaseError("PocketBase has been stopped.")
        self.token = token

    async def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        query: dict[str, Any] | None = None,
        authenticated: bool = True,
        timeout: float | None = None,
    ) -> Any:
        if not path.startswith("/api/") or any(c in path for c in "\r\n?#"):
            raise PocketBaseError("Invalid PocketBase API path.")
        if self.ensure_running is not None:
            await self.ensure_running()
        if self._closed:
            raise PocketBaseError("PocketBase has been stopped.")
        # A cancelled writer must finish before the caller releases library locks
        # or restores temporary batch settings. Reads have no such side effects.
        operation = asyncio.to_thread(self._request_sync, method, path, body, query, authenticated,
                                      self.timeout if timeout is None else timeout)
        if method == "GET":
            return await operation
        writer = asyncio.create_task(operation)
        self._writers.add(writer)
        try:
            return await wait_for_completion(writer)
        finally:
            self._writers.discard(writer)

    def _request_sync(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None,
        query: dict[str, Any] | None,
        authenticated: bool,
        timeout: float,
    ) -> Any:
        if self._closed and method == "GET":
            raise PocketBaseError("PocketBase has been stopped.")
        url = f"{self.base_url}{path}"
        token = self.token
        if query:
            url = f"{url}?{urlencode(query)}"
        encoded_body = None
        headers = {"Accept": "application/json"}
        if body is not None:
            try:
                encoded_body = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            except (TypeError, ValueError):
                raise PocketBaseError("Invalid PocketBase request data.") from None
            headers["Content-Type"] = "application/json"
        if authenticated and token:
            headers["Authorization"] = token

        request = Request(url, data=encoded_body, headers=headers, method=method)
        try:
            with urlopen(request, timeout=timeout) as response:
                if response.status == 204 and (method == "DELETE" or path == "/api/backups"):
                    return {}
                payload = response.read()
        except HTTPError as error:
            # Server diagnostics and request URLs may contain private history.
            error.close()
            raise PocketBaseError(f"PocketBase returned HTTP {error.code} for {method} {path}") from None
        except (OSError, HTTPException, ValueError) as error:
            raise PocketBaseError(f"PocketBase {method} {path} failed ({type(error).__name__})") from None
        try:
            result = json.loads(payload)
        except (ValueError, RecursionError):
            raise PocketBaseError(f"PocketBase returned invalid JSON for {method} {path}") from None
        if path == "/api/batch":
            # File relocation deletes originals only after a confirmed commit.
            if (not isinstance(result, list) or not body or not isinstance(body.get("requests"), list)
                    or len(result) != len(body["requests"])
                    or not all(isinstance(item, dict) and isinstance(item.get("status"), int)
                               and 200 <= item["status"] < 300 for item in result)):
                raise PocketBaseError("PocketBase did not confirm every batch operation.")
            return result
        if isinstance(result, dict) or (path == "/api/backups" and isinstance(result, list)):
            return result
        raise PocketBaseError(f"Unexpected PocketBase response for {method} {path}")

    @staticmethod
    def _items(response: dict) -> list[dict[str, Any]]:
        items = response.get("items")
        if not isinstance(items, list) or not all(isinstance(row, dict) for row in items):
            raise PocketBaseError("Invalid PocketBase record list.")
        return items

    async def list_records(
        self, collection: str, *, filter_expression: str = "", sort: str = ""
    ) -> list[dict[str, Any]]:
        page = 1
        records: list[dict[str, Any]] = []
        while True:
            query: dict[str, Any] = {"page": page, "perPage": 500, "sort": sort or "id"}
            if filter_expression:
                query["filter"] = filter_expression
            response = await self.request(
                "GET", f"/api/collections/{collection}/records", query=query
            )
            items = self._items(response)
            pages = response.get("totalPages")
            if (response.get("page") != page or type(pages) is not int or pages < 0
                    or (not items and page < pages)):
                raise PocketBaseError("Invalid PocketBase pagination.")
            records.extend(items)
            if page >= pages:
                return records
            page += 1

    async def find_by_url(self, collection: str, url: str) -> dict[str, Any] | None:
        quoted_url = json.dumps(url, ensure_ascii=False)
        response = await self.request("GET", f"/api/collections/{collection}/records", query={
            "filter": f"url = {quoted_url}", "perPage": 1, "skipTotal": 1,
        })
        records = self._items(response)
        return records[0] if records else None

    async def create_record(self, collection: str, data: dict[str, Any]) -> dict[str, Any]:
        return await self.request("POST", f"/api/collections/{collection}/records", data)

    async def update_record(
        self, collection: str, record_id: str, data: dict[str, Any]
    ) -> dict[str, Any]:
        return await self.request(
            "PATCH", f"/api/collections/{collection}/records/{record_id}", data
        )
