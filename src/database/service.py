"""Lifecycle management for the local PocketBase child process."""
from __future__ import annotations

import asyncio
import os
import secrets
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from src.shared.file_io import run_worker, wait_for_writer
from src.shared.paths import get_original_executable_path

from .client import PocketBaseClient
from .constants import SUPERUSER_EMAIL
from .errors import PocketBaseError
from .migrations import MIGRATIONS

_STARTUP_TIMEOUT = 15

# The bundled JS runtime already loads our migrations. Set up the local user
# during bootstrap so the password never appears in argv or generated scripts.
_BOOTSTRAP = """
onBootstrap((e) => {
    e.next()
    const users = e.app.findCollectionByNameOrId("_superusers")
    const email = "{{email}}"
    let user
    try { user = e.app.findAuthRecordByEmail(users, email) }
    catch (_) { user = new Record(users); user.setEmail(email) }
    user.setPassword($os.getenv("PORNFETCH_PB_PASSWORD"))
    e.app.save(user)
})
routerAdd("GET", "/api/pornfetch-ready", (e) => e.json(200, {instance: "{{instance}}"}))
"""


class PocketBaseService:
    """Owns the bundled PocketBase child process and its authenticated client."""

    def __init__(self, data_directory: str | Path, binary_path: str | Path | None = None):
        self.data_directory = Path(data_directory).expanduser().resolve()
        self.binary_path = Path(binary_path).expanduser().resolve() if binary_path else None
        self._lifecycle = asyncio.Lock()
        self.process: subprocess.Popen[bytes] | None = None
        self.client: PocketBaseClient | None = None

    @property
    def is_running(self):
        return self.process is not None and self.process.poll() is None

    def find_binary(self, custom_path: str | Path | None = None) -> Path:
        target_path = custom_path or self.binary_path
        if target_path:
            p = Path(target_path).expanduser()
            if p.is_file() and (sys.platform == "win32" or os.access(p, os.X_OK)):
                return p.resolve()
            raise PocketBaseError("The configured PocketBase executable was not found or is not executable.")
        name = "pocketbase.exe" if sys.platform == "win32" else "pocketbase"
        candidates: list[Path] = []
        if configured := os.environ.get("PORN_FETCH_POCKETBASE_BINARY"):
            candidates.append(Path(configured).expanduser())
        orig = get_original_executable_path()
        if orig is not None:
            candidates.append(orig.parent / "third_party" / name)
            candidates.append(orig.parent / name)
            candidates.append(orig.parent / "Contents" / "MacOS" / "third_party" / name)
            candidates.append(orig.parent / "Contents" / "MacOS" / name)
            if orig.parent.name == "MacOS" and orig.parent.parent.name == "Contents":
                candidates.append(orig.parent.parent.parent.parent / "third_party" / name)
        project_root = Path(__file__).resolve().parents[2]
        candidates.extend([
            project_root / "third_party" / name,
            project_root / name,
            project_root / "packaging" / "pocketbase" / name,
            project_root / "packaging" / "pocketbase" / sys.platform / name,
        ])
        from .installer import check_system_path, get_default_bin_dir, legacy_bin_dir
        candidates.append(get_default_bin_dir() / name)
        legacy = legacy_bin_dir() / name
        if legacy not in candidates:
            candidates.append(legacy)
        for candidate in candidates:
            if candidate.is_file() and (sys.platform == "win32" or os.access(candidate, os.X_OK)):
                return candidate.resolve()
        if installed := check_system_path():
            return installed
        searched = ", ".join(str(path) for path in candidates)
        raise PocketBaseError(
            "The PocketBase binary was not found. "
            "Place it beside the Porn Fetch executable, install it on PATH, or set "
            f"PORN_FETCH_POCKETBASE_BINARY. Searched: {searched}"
        )

    async def start(self) -> PocketBaseClient:
        async with self._lifecycle:
            return await self._start_locked()

    async def _ensure_running(self) -> None:
        # A repository can outlive a crashed process. Reconnect before sending
        # the next request, never replay a write whose outcome is unknown.
        async with self._lifecycle:
            if self.client is not None and not self.is_running:
                await self._start_locked()

    async def _start_locked(self) -> PocketBaseClient:
        if self.client is not None and self.is_running:
            return self.client
        if self.client is not None:
            self.client.token = ""
        password = secrets.token_urlsafe(32)
        try:
            # Load only the packaged migrations. Old data folders and directories
            # beside an installed executable can contain unrelated JS files.
            with tempfile.TemporaryDirectory(prefix="pornfetch-db-") as directory:
                root = Path(directory)
                await run_worker(self._prepare, root)
                session = await self._launch(root, password)
                await session.authenticate(SUPERUSER_EMAIL, password)
                if not self.is_running:
                    raise PocketBaseError("PocketBase exited during authentication.")
        except BaseException:
            await run_worker(self._shutdown)
            raise
        if self.client is None:
            self.client = session
            session.ensure_running = self._ensure_running
        else:
            self.client.adopt_session(session)
        return self.client

    def _prepare(self, root: Path) -> None:
        if self.data_directory.exists() and not self.data_directory.is_dir():
            raise PocketBaseError(f"PocketBase data path is not a directory: {self.data_directory}")
        self.data_directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        migrations = root / "migrations"
        migrations.mkdir()
        for name, source in self.migration_sources():
            (migrations / name).write_text(source, encoding="utf-8", newline="\n")

    @staticmethod
    def migration_sources() -> list[tuple[str, str]]:
        return list(MIGRATIONS)

    async def _launch(self, root: Path, password: str) -> PocketBaseClient:
        instance = secrets.token_hex(16)

        def launch() -> int:
            binary = self.find_binary()
            port = self._reserve_port()
            hooks = root / "hooks"
            hooks.mkdir()
            source = _BOOTSTRAP.replace("{{email}}", SUPERUSER_EMAIL).replace("{{instance}}", instance)
            (hooks / "startup.pb.js").write_text(source, encoding="utf-8")
            self.process = self._spawn_server(binary, port, [
                f"--dir={self.data_directory}", f"--migrationsDir={root / 'migrations'}",
                f"--hooksDir={hooks}", "--hooksWatch=false", "--publicDir=",
            ], password)
            return port

        port = await run_worker(launch)
        client = PocketBaseClient(f"http://127.0.0.1:{port}")
        await self._wait_until_healthy(client, instance)
        return client

    @staticmethod
    def _spawn_server(binary: Path, port: int, flags: list[str], password: str) -> subprocess.Popen[bytes]:
        return subprocess.Popen(
            [str(binary), "serve", f"--http=127.0.0.1:{port}", "--automigrate=false", *flags],
            cwd=str(binary.parent),
            env={**os.environ, "PORNFETCH_PB_PASSWORD": password},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )

    @staticmethod
    def _reserve_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            return int(listener.getsockname()[1])

    async def _wait_until_healthy(self, client: PocketBaseClient, instance: str) -> None:
        # The port was released before spawning. Confirm this exact child owns
        # the listener before sending any credentials.
        try:
            async with asyncio.timeout(_STARTUP_TIMEOUT):
                while self.is_running:
                    try:
                        result = await client.request("GET", "/api/pornfetch-ready", authenticated=False, timeout=.5)
                    except PocketBaseError:
                        await asyncio.sleep(.05)
                        continue
                    if result.get("instance") != instance:
                        raise PocketBaseError("Unexpected server on the PocketBase port.")
                    if self.is_running:
                        return
        except TimeoutError:
            raise PocketBaseError("PocketBase timed out during startup.") from None
        code = self.process.returncode if self.process is not None else None
        raise PocketBaseError(f"PocketBase exited during startup with code {code}")

    async def stop(self) -> None:
        await wait_for_writer(self._stop(), None)

    async def _stop(self) -> None:
        async with self._lifecycle:
            if self.client is not None:
                await self.client.close()
                self.client = None
            await run_worker(self._shutdown)

    def _shutdown(self) -> None:
        process = self.process
        if process is not None and process.poll() is None:
            try:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            except ProcessLookupError:
                process.wait(timeout=5)
        self.process = None
