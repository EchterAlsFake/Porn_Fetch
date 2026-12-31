"""Optional, batched Jellyfin change notifications through the app's async core."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit

from .file_io import atomic_write
from .network_policy import Connection, is_loopback, require_https, require_network_choice
from .paths import shared_data_dir
from .post_quantum import mode_for
from .route_guard import guard_for

_batches: dict[tuple, tuple[list[str], asyncio.Task]] = {}


def _valid_token(token: str) -> bool:
    return token.isascii() and token.isprintable() and not any(c in token for c in '"\\')


def save_api_key(token: str) -> None:
    path = shared_data_dir() / "jellyfin-api-key"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not token.strip():
        path.unlink(missing_ok=True)
        return
    if not _valid_token(token):
        raise ValueError("Invalid Jellyfin API key")
    atomic_write(path, token.strip().encode())
    if os.name != "nt":
        path.chmod(0o600)


def api_key() -> str:
    token = os.environ.get("PORNFETCH_JELLYFIN_API_KEY", "").strip()
    path = shared_data_dir() / "jellyfin-api-key"
    if not token and path.is_file():
        token = path.read_text().strip()
    if not token or not _valid_token(token):
        raise ValueError("Configure a Jellyfin API key")
    return token


def server_path(path: Path, local_root: str, remote_root: str) -> str:
    if not local_root.strip() or not remote_root.strip():
        raise ValueError("Configure both Jellyfin path roots")
    relative = path.resolve().relative_to(Path(local_root).expanduser().resolve())
    root = PureWindowsPath(remote_root) if "\\" in remote_root or ":" in remote_root else PurePosixPath(remote_root)
    if not root.is_absolute():
        raise ValueError("Jellyfin's server path must be absolute")
    if isinstance(root, PureWindowsPath) and any("\\" in part or ":" in part for part in relative.parts):
        raise ValueError("This filename cannot be mapped to a Windows Jellyfin path")
    return str(root.joinpath(*relative.parts))


def _route(settings, local):
    require_network_choice(settings)
    if local:
        return "direct", Connection(pq_mode="auto")
    routing = getattr(settings, "service_transport", "direct")
    if routing == "tor_all":
        return routing, Connection(guard=guard_for(settings), pq_mode=mode_for(settings))
    return routing, Connection.from_settings(settings)


async def notify_jellyfin(path: Path, settings) -> None:
    url = settings.jellyfin_url.strip().rstrip("/")
    parsed = urlsplit(url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
            or parsed.query or parsed.fragment or any(c.isspace() for c in parsed.netloc)):
        raise ValueError("Enter a Jellyfin HTTP(S) server URL without credentials or query parameters")
    mapped = server_path(path, settings.jellyfin_local_root, settings.jellyfin_server_root)
    token = api_key()
    host = parsed.hostname or ""
    local = is_loopback(host)
    if parsed.scheme == "http" and not local:
        raise ValueError("Use HTTPS to protect the Jellyfin API key outside this device.")
    require_https(url, local=local)
    routing, connection = _route(settings, local)
    key = (asyncio.get_running_loop(), url, token, routing, connection)
    if key not in _batches:
        pending = []

        async def flush():
            try:
                await asyncio.sleep(0.25)
                if _route(settings, local) != (routing, connection):
                    raise ConnectionError("Jellyfin connection settings changed. Retry the notification.")
                paths = list(dict.fromkeys(pending))
                _batches.pop(key, None)
                from base_api.modules.config import RuntimeConfig

                from .tor_transport import MediaCore
                configuration = RuntimeConfig()
                configuration.route_guard = connection.guard
                configuration.pq_mode = connection.pq_mode
                configuration.local_http = local
                configuration.timeout = 15
                configuration.request_attempts = 1
                # Keep the local API key away from proxies and isolate Jellyfin
                # credentials from provider sessions. Remote servers use the app route.
                configuration.service_transport = routing
                configuration.proxy = connection.proxy
                configuration.proxy_ca_file = connection.proxy_ca_file
                if connection.auth:
                    configuration.proxy_auth = ":".join(connection.auth)
                configuration.trust_env = connection.trust_env
                configuration.dns_over_https = connection.resolver
                configuration.interface = connection.interface
                async with MediaCore(configuration=configuration) as core:
                    response = await core.request(url + "/Library/Media/Updated", method="POST", allow_redirects=False,
                                       headers={"Authorization": f'MediaBrowser Token="{token}"'},
                                       json_data={"Updates": [{"Path": item, "UpdateType": "Created"}
                                                              for item in paths]})
                    if not 200 <= response.status_code < 300:
                        raise RuntimeError("Jellyfin did not accept the change notification")
            finally:
                if key in _batches and _batches[key][1] is asyncio.current_task():
                    _batches.pop(key, None)

        task = asyncio.create_task(flush())
        _batches[key] = pending, task
    pending, task = _batches[key]
    pending.append(mapped)
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        if key in _batches and _batches[key][1] is task:
            pending.remove(mapped)
            if not pending:
                _batches.pop(key)
                task.cancel()
        raise
