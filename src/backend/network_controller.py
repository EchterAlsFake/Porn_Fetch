"""Route transitions and asynchronous privacy and proxy checks for the GUI."""

import asyncio

from curl_cffi.requests.exceptions import CertificateVerifyError
from PySide6.QtCore import QCoreApplication, QFile, QIODevice

from src.backend import clients
from src.backend.proxy_tester import test_proxy as run_proxy_test
from src.shared.account_capabilities import ACCOUNT_PROVIDERS
from src.shared.paths import shared_data_dir
from src.shared.proxy_probe import ProxyProbeError, proxy_error_message, validate_proxy_route


def change_route(backend, settings, *, new_identity=False):
    if backend._is_shutting_down:
        return
    backend.cancelPrivacyCheck()
    if preparation := getattr(backend, "_preparation", None):
        preparation.cancel_all()
    backend._client_refresh_pending = False
    leaving_strict = getattr(clients.config, "pq_mode", "") == "strict" and settings.pq_mode != "strict"
    previous_lock = getattr(clients.config, "require_protected_connection", False)
    for job, stop in tuple(backend._download_stop_events.items()):
        if backend._downloads_model.get_status(job) in {"remuxing", "finishing", "completed"}:
            continue
        # A second edit can arrive while a restart is pending. Never let
        # that restart run on a downgraded route or undo a manual stop.
        if leaving_strict or (not settings.require_protected_connection and
                (previous_lock or not (settings.proxy or settings.service_transport == "tor_all"
                                       or settings.interface))):
            backend._route_restarts.discard(job)
        elif not stop.is_set():
            backend._route_restarts.add(job)
        stop.route_change = True
        stop.set()
    changed = clients.refresh_clients(new_identity=new_identity, invalidate=True)
    if changed:
        for key in ACCOUNT_PROVIDERS:
            if key in backend._account_tasks or backend._connection(key)["phase"] not in {"locked", "disconnected"}:
                backend._drop_account_client(key)
    for job in backend._downloads_model.job_ids():
        if job not in backend._download_tasks and (video := backend._downloads_model.get_video(job)) is not None:
            video.source_video = None
    for _, row in getattr(backend, "_removed_rows", ()):
        row["_video"].source_video = None
    backend.accountStateChanged.emit()


async def check_privacy(backend, settings):
    from src.shared.network_check import check_network
    try:
        messages = await check_network(clients.config, settings)
        if backend._privacy_task is asyncio.current_task():
            backend._privacy_result = "\n".join(QCoreApplication.translate("NetworkCheck", line) for line in messages)
    finally:
        if backend._privacy_task is asyncio.current_task():
            backend._privacy_task = None
            backend.privacyCheckChanged.emit()


async def test_proxy(backend, settings, proxy_url: str, verify_ssl: bool) -> None:
    task = asyncio.current_task()
    try:
        result = await run_proxy_test(
            settings, proxy_url, timeout=float(settings.timeout),
            verify_ssl=verify_ssl, ca_file=backend._proxy_ca(proxy_url),
        )
    except asyncio.CancelledError:
        raise
    except Exception as error:
        if backend._proxy_test_task is not task or backend._is_shutting_down:
            return
        if verify_ssl and isinstance(error, CertificateVerifyError):
            backend.proxySslError.emit(proxy_url, QCoreApplication.translate(
                "Backend", "Certificate verification failed. Check the proxy address and trusted certificate. "
                "Continuing without verification can expose your traffic and credentials to interception."))
            return
        # Network exceptions may contain credentials. Only show fixed messages.
        backend.logger.warning("Proxy test failed with %s", type(error).__name__)
        backend.proxyTestFailed.emit(proxy_url, QCoreApplication.translate("ProxyProbe", proxy_error_message(error)))
    else:
        if backend._proxy_test_task is not task or backend._is_shutting_down:
            return
        if not verify_ssl:
            backend._proxy_consent.tested(proxy_url)
        backend.proxyTestSucceeded.emit(proxy_url, result.as_qml_map())
    finally:
        if backend._proxy_test_task is task:
            backend._proxy_test_task = None


def select_certificate(backend, proxy, source):
    """Keep only public certificates. Never copy a bundled private key."""
    import hashlib

    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    from src.shared.library_export import _atomic_write
    backend.cancelProxyTest()
    backend.cancelProxyWarning()
    if not proxy.lower().startswith("https://"):
        return False
    if source.isEmpty():
        backend._proxy_candidate = (proxy, "")
        return True
    file = QFile(source.toLocalFile() if source.isLocalFile() else source.toString())
    if not file.open(QIODevice.ReadOnly):
        return False
    try:
        data = bytes(file.read(256 * 1024 + 1))
        if len(data) > 256 * 1024:
            return False
        certs = x509.load_pem_x509_certificates(data)
        pem = b"".join(cert.public_bytes(serialization.Encoding.PEM) for cert in certs)
        folder = shared_data_dir() / "proxy-certificates"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (hashlib.sha256(pem).hexdigest() + ".pem")
        _atomic_write(path, pem)
        backend._proxy_candidate = (proxy, str(path))
        return True
    except (ValueError, OSError):
        return False
    finally:
        file.close()


def apply_proxy(backend, settings, proxy_url: str, verify_ssl: bool) -> None:
    """Persist the tested proxy and rebuild all curl-cffi sessions."""
    if proxy_url:
        try:
            proxy_url = validate_proxy_route(settings, proxy_url)
        except ProxyProbeError as error:
            backend.cancelProxyWarning()
            backend.proxyTestFailed.emit(proxy_url, QCoreApplication.translate("ProxyProbe", proxy_error_message(error)))
            return

    # Disabling a proxy always restores the secure default.
    verify_ssl = bool(verify_ssl) if proxy_url else True
    if not verify_ssl and not backend._proxy_consent.consume(proxy_url):
        backend.proxyTestFailed.emit(proxy_url, QCoreApplication.translate("Backend", "Review the certificate warning and test this proxy again."))
        return
    backend.cancelProxyWarning()
    if not settings.apply_proxy_settings(proxy_url, verify_ssl, backend._proxy_ca(proxy_url)):
        backend.proxyTestFailed.emit(proxy_url, QCoreApplication.translate(
            "SettingsManager", "Could not save your connection. Check that the settings folder is writable."))
        return
    backend.proxyApplied.emit(bool(proxy_url))
