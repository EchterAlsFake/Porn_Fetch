"""Application-owned Tor client. No relay or system service changes."""
from __future__ import annotations

import atexit
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .paths import shared_data_dir

# After bootstrap, an onion service still needs introduction and rendezvous
# circuits. curl counts that work towards its SOCKS connection timeout.
ONION_CONNECT_TIMEOUT = 90

TOR_LAUNCH_MESSAGE = (
    "Porn Fetch could not launch Tor. Check the executable, local application policy and data folder permissions. "
    "No direct connection was attempted."
)

TOR_BINARY_MISSING_MESSAGE = (
    "The Tor executable could not be found. Tor may be missing from this build, "
    "or PORNFETCH_TOR_BINARY may point to a missing file.\n\n"
    "Use a build that includes Tor. For source runs, install Tor and set "
    "PORNFETCH_TOR_BINARY to the full path of its executable before starting Porn Fetch.\n\n"
    "No direct connection was attempted. To use your normal connection instead, "
    "select Off under Tor routing in Privacy settings."
)


class TorUnavailable(ConnectionError):
    """Tor could not become ready; callers must not retry outside Tor."""


def checked_proxy(proxy: str) -> str:
    """Only the runtime's loopback listener may receive Tor requests."""
    match = isinstance(proxy, str) and re.fullmatch(r"socks5h://127\.0\.0\.1:([1-9]\d{0,4})", proxy, re.ASCII)
    if not match or int(match[1]) > 65535:
        raise TorUnavailable("Invalid local Tor proxy endpoint")
    return proxy


class TorLaunchError(TorUnavailable):
    """Local setup needs attention. Retrying as a network outage will not help."""


class TorBinaryMissing(TorLaunchError):
    """The configured or bundled Tor executable is absent."""

    def __init__(self):
        super().__init__(TOR_BINARY_MISSING_MESSAGE)


def bundled_binary() -> Path:
    override = os.environ.get("PORNFETCH_TOR_BINARY")
    if override and not getattr(sys, "frozen", False):
        return Path(override).expanduser().resolve()
    if hasattr(sys, "getandroidapilevel") or os.environ.get("ANDROID_ARGUMENT"):
        # Qt's Android native-library directory is supplied by the GUI adapter.
        directory = os.environ.get("PORNFETCH_ANDROID_NATIVE_LIB_DIR")
        if directory:
            return Path(directory) / "libTor.so"
        try:
            info = json.loads((Path(os.environ["ANDROID_PRIVATE"]) / "pornfetch-platform.json").read_text())
            return Path(info["nativeLibraryDir"]) / "libTor.so"
        except (OSError, KeyError, ValueError):
            raise TorUnavailable("Android Tor platform configuration is unavailable") from None
    name = "tor.exe" if sys.platform == "win32" else "tor"
    roots = [Path(__file__).with_name("tor"), Path(sys.executable).parent / "src/shared/tor"]
    if getattr(sys, "_MEIPASS", None):
        roots.insert(0, Path(sys._MEIPASS) / "src/shared/tor")
    elif not getattr(sys, "frozen", False) and sys.prefix != sys.base_prefix:
        # Source checkouts can build Android and desktop targets side by side.
        roots.insert(0, Path(sys.prefix) / "share/porn-fetch/tor")
    return next((root / name for root in roots if (root / name).is_file()), roots[0] / name)


class TorRuntime:
    def __init__(self, *, binary=None, directory=None, bootstrap_timeout=180, progress=None):
        self.binary = binary
        self.directory = directory
        self.bootstrap_timeout = bootstrap_timeout
        self.progress = progress or (lambda _state, _percent: None)
        self.process = None
        self.proxy = None
        self.state = "stopped"
        self.percent = 0
        self._lock = threading.RLock()
        self._stopped = threading.Event()
        self._process_generation = None
        self._control_dir = None

    def _report(self, state, percent=0):
        self.state, self.percent = state, percent
        try:
            self.progress(state, percent)
        except RuntimeError:
            # Qt may already have destroyed the presentation adapter at exit.
            pass

    def _control(self, directory):
        line = (directory / "control-port").read_text().strip()
        match = re.fullmatch(r"PORT=127\.0\.0\.1:(\d+)", line)
        if not match or not 1 <= int(match[1]) <= 65535:
            raise TorUnavailable("Invalid local Tor control endpoint")
        cookie = (directory / "control_auth_cookie").read_bytes()
        if len(cookie) != 32:
            raise TorUnavailable("Invalid Tor control cookie")
        with socket.create_connection(("127.0.0.1", int(match[1])), timeout=2) as connection:
            connection.sendall(b"AUTHENTICATE " + cookie.hex().encode() + b"\r\nGETINFO status/bootstrap-phase net/listeners/socks\r\nQUIT\r\n")
            data = b""
            while len(data) < 65536:
                chunk = connection.recv(4096)
                if not chunk:
                    break
                data += chunk
        if not data.startswith(b"250 OK") or b"250-status/bootstrap-phase=" not in data:
            raise TorUnavailable("Tor control authentication failed")
        return data.decode("ascii", errors="replace")

    def ensure_ready(self):
        from .media_routing import has_ip_route

        # A queued worker must not restart Tor after the user switched it off.
        stopped = self._stopped
        with self._lock:
            if stopped.is_set():
                raise TorUnavailable("Tor startup was cancelled")
            if (self._process_generation is stopped and self.process is not None
                    and self.process.poll() is None and self.proxy):
                return self.proxy
            self._terminate()
            binary = Path(self.binary or bundled_binary())
            if not binary.is_file():
                self._report("missing")
                raise TorBinaryMissing()
            private = Path(os.environ["ANDROID_PRIVATE"]) if "ANDROID_PRIVATE" in os.environ else shared_data_dir()
            directory = Path(self.directory or private / "tor-client")
            self._process_generation = stopped
            self._report("connecting")
            try:
                directory.mkdir(parents=True, exist_ok=True, mode=0o700)
                if os.name != "nt":
                    directory.chmod(0o700)
                # Never consume a stale listener or remove another instance's control files.
                self._control_dir = tempfile.TemporaryDirectory(dir=directory, prefix="control-")
                control = Path(self._control_dir.name)
                (control / "torrc").write_text("# Managed by Porn Fetch.\n", encoding="ascii")
                environment = os.environ.copy()
                if hasattr(sys, "getandroidapilevel") or "ANDROID_ARGUMENT" in os.environ:
                    environment["LD_LIBRARY_PATH"] = str(binary.parent)
                elif sys.platform.startswith("linux"):
                    # glibc expands this *after* splitting the search path.
                    # A colon in an installation path must not add another directory.
                    environment["LD_LIBRARY_PATH"] = "$ORIGIN"
                elif sys.platform == "darwin":
                    environment["DYLD_LIBRARY_PATH"] = str(binary.parent)
                # Tor defaults to preferring IPv4 for its first connection.
                # This setting concerns access to the guard, never exit-side DNS.
                network = []
                if not has_ip_route(socket.AF_INET) and has_ip_route(socket.AF_INET6):
                    network = ["--ClientUseIPv4", "0", "--ClientUseIPv6", "1"]
                self.process = subprocess.Popen(
                    [str(binary), "-f", str(control / "torrc"), "--DataDirectory", str(directory), "--SocksPort", "127.0.0.1:auto",
                     "--ControlPort", "127.0.0.1:auto", "--ControlPortWriteToFile", str(control / "control-port"),
                     "--CookieAuthFile", str(control / "control_auth_cookie"),
                     "--CookieAuthentication", "1", "--ClientOnly", "1", "--AvoidDiskWrites", "1",
                     "--SafeSocks", "1", "--SafeLogging", "1", "--Log", "err stderr",
                     "--__OwningControllerProcess", str(os.getpid()), *network],
                    cwd=str(binary.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    env=environment,
                )
                deadline = time.monotonic() + self.bootstrap_timeout
                while not stopped.is_set() and time.monotonic() < deadline:
                    if self.process is None or self.process.poll() is not None:
                        raise TorUnavailable("Tor stopped before connecting")
                    try:
                        reply = self._control(control)
                        percentage = re.search(r"\bPROGRESS=(\d+)", reply)
                        self._report("connecting", int(percentage[1]) if percentage else 0)
                        endpoint = re.search(r'net/listeners/socks="127\.0\.0\.1:(\d+)"', reply)
                        if self.percent == 100 and endpoint and 0 < int(endpoint[1]) <= 65535:
                            if stopped.is_set() or self.process is None or self.process.poll() is not None:
                                break
                            self.proxy = f"socks5h://127.0.0.1:{endpoint[1]}"
                            self._report("ready", 100)
                            return self.proxy
                    except (OSError, TorUnavailable):
                        pass
                    stopped.wait(0.25)
                raise TorUnavailable("Tor did not connect; no direct connection was attempted")
            except BaseException as error:
                self._terminate()
                if stopped.is_set():
                    self._report("stopped")
                else:
                    self._report("error")
                if isinstance(error, OSError) and not isinstance(error, TorUnavailable):
                    raise TorLaunchError(TOR_LAUNCH_MESSAGE) from error
                raise

    def network_changed(self):
        """Invalidate the old SOCKS listener immediately, without blocking the GUI."""
        previous = self._stopped
        previous.set()
        self._stopped = threading.Event()
        if self._process_generation is previous:
            threading.Thread(target=self._retire, args=(previous,), name="pf-tor-retire", daemon=True).start()

    def _retire(self, previous):
        # A request on the new network can win the lock and start a replacement
        # before this worker runs. Never terminate that replacement.
        with self._lock:
            if self._process_generation is previous:
                self._terminate()
                self._report("stopped")

    def stop(self):
        self._stopped.set()
        with self._lock:
            self._terminate()
            self._stopped = threading.Event()
            self._report("stopped")

    def _terminate(self):
        process, self.process = self.process, None
        self._process_generation = None
        self.proxy = None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        if self._control_dir is not None:
            self._control_dir.cleanup()
            self._control_dir = None


class IOSTorRuntime(TorRuntime):
    """Keep a single C Tor worker. DisableNetwork retires circuits and listeners."""

    _channel = None

    def _open(self):
        try:
            import _ios_tor
        except ImportError as error:
            self._report("missing")
            raise TorBinaryMissing() from error

        # Documents is exported to Files. Keep persistent guard state private.
        folder = Path(self.directory or Path.home() / "Library/Application Support/PornFetch/tor-client")
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        folder.chmod(0o700)
        (folder / "torrc").write_text("# Managed by Porn Fetch.\n", encoding="ascii")
        try:
            fd = _ios_tor.start(str(folder))
        except RuntimeError as error:
            raise TorLaunchError("Embedded Tor is unavailable. Reopen Porn Fetch to reconnect.") from error
        # The socket pair is authenticated by construction. Closing this end
        # terminates Tor. No cookie, TCP control port or subprocess is needed.
        with socket.socket(fileno=fd) as sock:
            sock.settimeout(5)
            self._channel = sock.makefile("rwb")

    def _command(self, request):
        channel = self._channel
        if channel is None:
            raise TorUnavailable("Embedded Tor disconnected. Reopen Porn Fetch to reconnect.")
        try:
            channel.write(request + b"\r\n")
            channel.flush()
            lines = []
            for _ in range(12):
                line = channel.readline(4096)
                if line == b"250 OK\r\n":
                    return b"".join(lines)
                if not line.startswith(b"250-") or not line.endswith(b"\r\n"):
                    break
                lines.append(line)
            raise TorUnavailable("Unexpected response from embedded Tor")
        except OSError:
            self._channel = None
            channel.close()
            raise

    def _terminate(self):
        self.proxy = None
        self._process_generation = None
        if self._channel is not None:
            try:
                self._command(b"SETCONF DisableNetwork=1 SocksPort=0")
            except OSError:
                # A failed command has already closed the owning socket.
                pass

    def ensure_ready(self):
        from .media_routing import has_ip_route

        stopped = self._stopped
        with self._lock:
            if stopped.is_set():
                raise TorUnavailable("Tor startup was cancelled")
            try:
                if self._process_generation is not stopped:
                    self._terminate()
                    self._report("connecting")
                    if self._channel is None:
                        self._open()
                    if stopped.is_set():
                        raise TorUnavailable("Tor startup was cancelled")
                    ipv6_only = not has_ip_route(socket.AF_INET) and has_ip_route(socket.AF_INET6)
                    network = b"ClientUseIPv4=0 ClientUseIPv6=1" if ipv6_only else b"ClientUseIPv4=1 ClientUseIPv6=1"
                    self._process_generation = stopped
                    self._command(b"SETCONF DisableNetwork=0 SocksPort=127.0.0.1:auto " + network)

                deadline = time.monotonic() + self.bootstrap_timeout
                while not stopped.is_set() and time.monotonic() < deadline:
                    status = self._command(b"GETINFO status/bootstrap-phase net/listeners/socks status/circuit-established")
                    progress = re.search(rb"\bPROGRESS=(\d+)\b", status)
                    percent = int(progress[1]) if progress else 0
                    endpoint = re.search(rb'250-net/listeners/socks="127\.0\.0\.1:(\d+)"\r\n', status)
                    if stopped.is_set():
                        break
                    if percent == 100 and endpoint and b"250-status/circuit-established=1\r\n" in status:
                        self.proxy = checked_proxy(f"socks5h://127.0.0.1:{int(endpoint[1])}")
                        if self.state != "ready":
                            self._report("ready", 100)
                        return self.proxy
                    self._report("connecting", percent)
                    stopped.wait(0.25)
                raise TorUnavailable("Tor did not connect. No direct connection was attempted.")
            except BaseException as error:
                self._terminate()
                if not isinstance(error, TorBinaryMissing):
                    self._report("stopped" if stopped.is_set() else "error")
                if isinstance(error, OSError) and not isinstance(error, TorUnavailable):
                    raise TorUnavailable("Embedded Tor disconnected. Reopen Porn Fetch to reconnect.") from error
                raise


runtime = IOSTorRuntime() if sys.platform == "ios" else TorRuntime()
atexit.register(runtime.stop)
