"""Optional, best-effort exception reports to the private error-log receiver."""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import platform
import random
import re
import time
import traceback
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from base_api.modules.errors import MediaLoadErrors
from curl_cffi.requests import AsyncSession

from .translation_markers import QT_TRANSLATE_NOOP
from .version import __version__

ERROR_REPORT_URL = "https://errors.ops.echteralsfake.me/api/1/envelope/"
PROJECT_DSN = "https://56a96032dd484cceb01c45a2b0924275@errors.ops.echteralsfake.me/1"
_pending_timings: set[asyncio.Task] = set()
MAX_BODY_BYTES = 1_048_576
ERROR_REPORT_CONSENT_VERSION = 3
_LOGGER = logging.getLogger(__name__)


def reporting_decided(*, enabled: bool, decided: bool, version: int) -> bool:
    """Keep opt-outs across disclosure changes. Opt-ins require current consent."""
    return decided is True and (
        enabled is False or (enabled is True and type(version) is int and version == ERROR_REPORT_CONSENT_VERSION)
    )


#: Full privacy disclosure in first-run setup and Settings. Preserve its meaning and first-person voice.
ERROR_REPORT_DISCLOSURE = QT_TRANSLATE_NOOP("ErrorReporting", """Error reports are optional and disabled until you explicitly enable them. If enabled, Porn Fetch automatically sends a report after an operation fails. Both reporting levels also share the duration of a random 1% of successful video metadata lookups, with app version and platform. These timings contain no video, provider, URL, account or device identifier. You can decline and still use all app features.

Your reports stay private with me. I never publish them or share them with anyone. I am not interested in what you watch or download. I use diagnostic information only to reproduce and fix application errors.

Choose how much to include
Basic reports contain the correlation ID, UTC timestamp, app/OS information, error type, operation, code location, and provider or selected quality when available. They exclude exception messages, video URLs, local file paths and Python tracebacks.

Full reports add a filtered Python traceback. I use the file names, function names, line numbers and types of chained exceptions to locate failures. I exclude source code, raw exception messages, local directories, video URLs, query strings, cookies, account credentials and authorization headers. Neither level collects browsing history, download records or Python local variables.

Reports are not anonymous. Provider names and technical details can still reveal sensitive information.

How reports are sent
Reports are sent over HTTPS to my self-hosted GlitchTip at errors.ops.echteralsfake.me. I store them securely, never share them with third parties and use them only to reproduce, diagnose and fix errors and slow operations. Reports use your app proxy if configured. Tor for all app traffic takes priority.

The server receives connection metadata while handling the request. It is configured not to log or store client IP addresses in diagnostic records. If sending a report fails, your download continues.

Storage and deletion
My GlitchTip server is configured to retain error events and performance measurements for 90 days.

Turning this off stops future reports. It does not delete reports already sent or change the lawfulness of their earlier processing. To request deletion, send the correlation ID to support@echteralsfake.me.

If you enabled reporting in an earlier version, choose again to send reports and timings to GlitchTip.

Privacy details: https://pornfetch.to/privacy_policy""")

ERROR_REPORT_EXAMPLE = """Porn Fetch error report
correlation_id=a1b2c3d4e5f6
timestamp=2026-10-14T12:00:00+00:00
version=3.9
platform=Linux-x86_64
error_type=RuntimeError
operation=prepare scraped video
location=ProcessVideos.start_processing
context={"provider":"example"}

Traceback (most recent call last):
  File "video_processor.py", line 180, in start_processing
  File "provider.py", line 42, in get_video
RuntimeError"""

_LABEL = re.compile(r"[A-Za-z0-9_. -]{1,160}")
_URL_RE = re.compile(
    r"""(?:file|content)://[^\r\n"<>]+|(?:https?|socks(?:[45][ah]?)?|ftp)://[^\s<>"']+""", re.IGNORECASE
)
_EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?![\w.-])")
_IPV4_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_IPV6_RE = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])")
_HEADER_SECRET_RE = re.compile(
    r"""(?im)\b(authorization|proxy-authorization|cookie|set-cookie|x-api-key|x-auth-token)(["']?\s*[:=]\s*)[^\r\n]+"""
)
_PATH_RE = re.compile(
    r"""(?ix)(?<![a-z0-9_./])(?:[a-z]:[\\/]|/(?:home|users|data|storage|private|var|tmp|mnt|media|run|opt|root|sdcard|downloads|volumes)/|\\\\)"""
    r"""[^\r\n"]+"""
)
_BEARER = re.compile(r"(?i)\b(?:bearer|basic)\s+[a-z0-9_~./+=-]{5,}")
_SECRET_RE = re.compile(
    r"(?i)\b(authorization|cookie|set-cookie|(?:proxy[_-]?|account[_-]?)?(?:user(?:name)?|password|passwd)|proxy_auth|"
    r"api[_-]?key|license[_-]?key|secret|session(?:[_-]?(?:token(?:[_-]?auth)?|id))?|sid|jwt|auth|"
    r"(?:(?:api|access|refresh)[_-]?)?token|signature|sig|x-amz-signature|x-goog-signature)\b[\x22\x27]?"
    r"(\s*[:=]\s*)(\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;}]+)"
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def safe_url(value: str) -> str:
    """Retain only the scheme and hostname; omit all content-specific URL parts."""
    try:
        parsed = urlsplit(value.strip())
    except ValueError:
        return "[invalid URL]"
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
        return "[invalid URL]"
    host = parsed.hostname
    if _IPV4_RE.fullmatch(host) or ":" in host:
        host = "[IP redacted]"
    return urlunsplit((parsed.scheme.casefold(), host, "/", "", ""))


def strip_control_characters(value: str, replacement: str = "") -> str:
    """Keep printable text, line breaks and tabs in logs and terminal messages."""
    return _CONTROL_RE.sub(replacement, value)


def redact_log_text(value: object, *, hide_urls: bool = False) -> str:
    """Keep hostnames in logs, but remove entire URLs from public feedback."""
    text = strip_control_characters(str(value))
    if hide_urls:
        text = _URL_RE.sub("[redacted]", text)
    else:
        text = _URL_RE.sub(lambda match: safe_url(match.group(0).rstrip(".,);]")), text)
    text = _HEADER_SECRET_RE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", text,
    )
    text = _SECRET_RE.sub(lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", text)
    text = _EMAIL_RE.sub("[EMAIL REDACTED]", text)
    text = _IPV4_RE.sub("[IP REDACTED]", text)
    def ipv6(match):
        try:
            ipaddress.IPv6Address(match.group())
            return "[IP REDACTED]"
        except ValueError:
            return match.group()

    text = _IPV6_RE.sub(ipv6, text)
    text = _PATH_RE.sub("[PATH REDACTED]", text)
    text = _BEARER.sub("[REDACTED]", text)
    return text


def _format_traceback(error: BaseException) -> str:
    # Free-form messages and source lines can contain unlabelled secrets.
    # Only emit structural information from each exception and its causes.
    lines = []
    seen = set()
    pending = [error]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        cause = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
        if cause is not None:
            pending.append(cause)
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)
        lines.append("Traceback (most recent call last):")
        for frame, number in traceback.walk_tb(current.__traceback__):
            code = frame.f_code
            name = code.co_filename.replace("\\", "/").rsplit("/", 1)[-1]
            if not re.fullmatch(r"[a-zA-Z0-9_.-]+\.py", name):
                name = "[module]"
            lines.append(f'  File "{name}", line {number}, in {_report_label(code.co_name)}')
        lines.append(_report_label(type(current).__name__))
    return "\n".join(lines) + "\n"


def _report_label(value: str) -> str:
    return value if _LABEL.fullmatch(value) else "[omitted]"


def build_error_report(
    error: BaseException,
    *,
    operation: str,
    location: str,
    context: Mapping[str, Any] | None = None,
    correlation_id: str | None = None,
    version: str = __version__,
    include_traceback: bool = True,
) -> tuple[str, str]:
    """Format basic diagnostics or the explicitly selected full exception context."""
    report_id = _report_label(correlation_id) if correlation_id else uuid.uuid4().hex[:12]
    diagnostic = _format_traceback(error) if include_traceback else ""
    # The provider API keeps source tracebacks in a tuple rather than in the
    # Python exception chain, so standard traceback formatting omits them.
    current = error
    seen = set()
    while include_traceback and current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, MediaLoadErrors):
            for index, source_error in enumerate(current.errors, start=1):
                diagnostic += f"\nMedia source failure {index}:\n" + _format_traceback(source_error)
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    context = {key: str(value) for key, value in (context or {}).items()
               if key in {"provider", "quality"} and re.fullmatch(r"[A-Za-z0-9_. -]{1,100}", str(value))}
    operation = _report_label(operation)
    location = _report_label(location)
    message = "\n".join([
        "Porn Fetch error report",
        f"correlation_id={report_id}",
        f"timestamp={datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"version={_report_label(version)}",
        f"platform={platform.system()}-{platform.machine()}",
        f"error_type={_report_label(type(error).__name__)}",
        f"operation={operation}",
        f"location={location}",
        "context=" + json.dumps(dict(context or {}), ensure_ascii=False, default=str),
        "",
        diagnostic,
    ])
    return message, report_id


def _envelope(kind: str, event: dict) -> bytes:
    event_id = uuid.uuid4().hex
    event = {"event_id": event_id, "platform": "python", "release": __version__, **event}
    parts = ({"event_id": event_id, "dsn": PROJECT_DSN}, {"type": kind}, event)
    return b"".join(json.dumps(part, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
                    for part in parts)


async def report_public_error(message: str, *, error_type: str = "ApplicationError",
                              operation: str = "Application error", location: str = "application",
                              correlation_id: str = "", version: str = __version__) -> bool:
    """Scrub direct callers too, before encoding the outbound envelope."""
    if not message.strip():
        return False
    event = {
        "level": "error",
        "exception": {"values": [{"type": _report_label(error_type), "value": _report_label(operation)}]},
        "fingerprint": [_report_label(error_type), _report_label(location)],
        "tags": {"correlation_id": _report_label(correlation_id), "platform": platform.system()},
        "extra": {"diagnostic": redact_log_text(message, hide_urls=True)},
        "release": _report_label(version),
    }
    return await _deliver(_envelope("event", event))


@contextmanager
def measure_video_lookup(enabled: Callable[[], bool]) -> Iterator[None]:
    if enabled() is not True or _pending_timings or random.random() >= 0.01:
        yield
        return
    start = time.monotonic()
    yield
    elapsed = time.monotonic() - start

    async def submit():
        if enabled() is True:
            end = time.time()
            event = {
                "type": "transaction", "transaction": "video.metadata", "timestamp": end,
                "start_timestamp": end - elapsed, "spans": [],
                "contexts": {"trace": {"trace_id": uuid.uuid4().hex, "span_id": uuid.uuid4().hex[:16],
                                       "op": "video.metadata", "status": "ok"}},
                "tags": {"platform": platform.system()},
            }
            await _deliver(_envelope("transaction", event))

    if not _pending_timings:
        task = asyncio.create_task(submit())
        _pending_timings.add(task)
        task.add_done_callback(_pending_timings.discard)


async def _deliver(body: bytes) -> bool:
    if len(body) > MAX_BODY_BYTES:
        _LOGGER.warning("Error report exceeds the receiver's request limit; report was not sent")
        return False
    try:
        from src.shared.tor_transport import auxiliary_connection
        connection = await asyncio.to_thread(auxiliary_connection)
        session = AsyncSession(
            headers={"Content-Type": "application/x-sentry-envelope"},
            cookies={},
            discard_cookies=True,
            default_headers=False,
            **connection.session_options(),
        )
    except Exception:
        _LOGGER.debug("Could not create error-report session", exc_info=True)
        return False
    try:
        with connection.resolve(ERROR_REPORT_URL, session) as resolver:
            response = await session.post(ERROR_REPORT_URL, content=body, timeout=5,
                                          proxy=connection.request_proxy, verify=True,
                                          allow_redirects=False, **resolver)
        if 200 <= response.status_code < 300:
            return True
        if response.status_code != 429:
            _LOGGER.warning("Error report was rejected with HTTP %s", response.status_code)
    except Exception:
        _LOGGER.debug("Error report delivery failed", exc_info=True)
    finally:
        try:
            await session.close()
        except Exception:
            _LOGGER.debug("Could not close error-report session", exc_info=True)
    return False


async def report_exception(
    error: BaseException,
    *,
    operation: str,
    location: str,
    context: Mapping[str, Any] | None = None,
    enabled: bool,
    version: str = __version__,
    include_traceback: bool = True,
) -> str:
    """Report an exception when opted in and always return a local correlation ID."""
    report_id = uuid.uuid4().hex[:12]
    try:
        if enabled is True:
            message, report_id = build_error_report(
                error,
                operation=operation,
                location=location,
                context=context,
                correlation_id=report_id,
                version=version,
                include_traceback=include_traceback is True,
            )
            await report_public_error(
                message, error_type=type(error).__name__, operation=_report_label(operation),
                location=_report_label(location), correlation_id=report_id, version=version,
            )
    except Exception:
        _LOGGER.debug("Could not build error report", exc_info=True)
    return report_id
