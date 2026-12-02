"""Optional, best-effort exception reports to the private error-log receiver."""
from __future__ import annotations

import asyncio
import json
import logging
import platform
import random
import re
import sys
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

#: Full privacy disclosure in first-run setup and Settings. Preserve its meaning and first-person voice.
ERROR_REPORT_DISCLOSURE = QT_TRANSLATE_NOOP("ErrorReporting", """Error reports are optional and disabled until you explicitly enable them. If enabled, Porn Fetch automatically sends a report after an operation fails. Both reporting levels also share the duration of a random 1% of successful video metadata lookups, with app version and platform. These timings contain no video, provider, URL, account or device identifier. You can decline and still use all app features.

Your reports stay private with me. I never publish them or share them with anyone. I am not interested in what you watch or download. I do not go through reported video URLs to see what you watched; I use diagnostic information only to reproduce and fix application errors.

Choose how much to include
Basic reports contain the correlation ID, timestamp, app/OS information, error type, operation, code location, and provider or selected quality when available. They exclude exception messages, video URLs, local file paths and Python tracebacks.

Full error reports make a significant difference: they often give me the details I need to identify an issue immediately and fix it much faster. Each fix benefits everyone using Porn Fetch.

Only if you separately choose full tracebacks do reports include the following additional details.

What a report contains
- A random correlation ID to identify that error.
- The UTC timestamp, app version, operating system and CPU architecture.
- The full Python traceback, including chained exceptions, error messages, source-code lines, filenames and line numbers.
- The video URL that caused the failure, including its path and query string, when available. Related playlist, model or source URLs may also be included.
- The operation, code location and diagnostic context, such as the provider and selected quality.

These details can reveal which adult content you accessed. URLs, error messages and file paths can contain sensitive or personal information, such as account details, URL tokens or your local username. Reports are not anonymous. Python local-variable dumps, browsing history and download records are not collected. The app does not attach account credentials, cookies or authorization headers, but sensitive values may appear in the traceback or URLs.

How reports are sent
Reports are sent over HTTPS directly to my self-hosted GlitchTip at errors.ops.echteralsfake.me. I store them securely, never share them with third parties and use them only to reproduce, diagnose and fix errors and slow operations. Media-provider proxy settings do not control this connection; the app's All app traffic Tor setting applies separately.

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
context={"video_url":"https://example.com/watch?v=42","provider":"example"}

Traceback (most recent call last):
  File "video_processor.py", line 180, in start_processing
    video = await get_video(video_url)
  File "provider.py", line 42, in get_video
    raise RuntimeError("Could not load video sources")
RuntimeError: Could not load video sources"""

_LABEL = re.compile(r"[A-Za-z0-9_. -]{1,160}")
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?![\w.-])")
_IPV4_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_IPV6_RE = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])")
_HEADER_SECRET_RE = re.compile(
    r"(?im)\b(authorization|proxy-authorization|cookie|set-cookie)(\s*[:=]\s*)[^\r\n]+"
)
_HOME_PATH_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_.:/])(?:[A-Z]:\\Users\\|/(?:home|Users)/)[^/\\\s]+"
)
_SECRET_RE = re.compile(
    r"(?i)\b(authorization|cookie|set-cookie|password|passwd|proxy_auth|"
    r"api[_-]?key|license[_-]?key|secret|session[_-]?token|token)\b"
    r"(\s*[:=]\s*)(\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;}]+)"
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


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


def redact_log_text(value: object) -> str:
    """Hide sensitive details in local notification text, separate from reports."""
    text = _CONTROL_RE.sub("", str(value))
    text = _URL_RE.sub(lambda match: safe_url(match.group(0).rstrip(".,);]")), text)
    text = _HEADER_SECRET_RE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", text,
    )
    text = _SECRET_RE.sub(lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", text)
    text = _EMAIL_RE.sub("[EMAIL REDACTED]", text)
    text = _IPV4_RE.sub("[IP REDACTED]", text)
    text = _IPV6_RE.sub("[IP REDACTED]", text)
    text = _HOME_PATH_RE.sub("[USER HOME]", text)
    return text


def _format_traceback(error: BaseException) -> str:
    diagnostic = traceback.TracebackException.from_exception(
        error, capture_locals=False,
        max_group_width=sys.maxsize, max_group_depth=sys.maxsize,
    )
    return "".join(diagnostic.format(chain=True))


def _report_label(value: str, full: bool) -> str:
    return value if full or _LABEL.fullmatch(value) else "[omitted]"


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
    report_id = correlation_id or uuid.uuid4().hex[:12]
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
    if not include_traceback:
        context = {key: value for key, value in (context or {}).items()
                   if key in {"provider", "quality"} and re.fullmatch(r"[A-Za-z0-9_. -]{1,100}", str(value))}
        operation = _report_label(operation, False)
        location = _report_label(location, False)
    message = "\n".join([
        "Porn Fetch error report",
        f"correlation_id={report_id}",
        f"timestamp={datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"version={version}",
        f"platform={platform.system()}-{platform.machine()}",
        f"error_type={type(error).__name__}",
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
    """Group by error and location while keeping the consented diagnostic intact."""
    if not message.strip():
        return False
    event = {
        "level": "error",
        "exception": {"values": [{"type": error_type, "value": operation}]},
        "fingerprint": [error_type, location],
        "tags": {"correlation_id": correlation_id, "platform": platform.system()},
        "extra": {"diagnostic": message},
        "release": version,
    }
    return await _deliver(_envelope("event", event))


@contextmanager
def measure_video_lookup(enabled: Callable[[], bool]) -> Iterator[None]:
    if not enabled() or _pending_timings or random.random() >= 0.01:
        yield
        return
    start = time.monotonic()
    yield
    elapsed = time.monotonic() - start

    async def submit():
        if enabled():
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
        from src.shared.tor_transport import all_traffic_enabled, runtime, tor_options
        options = {}
        if all_traffic_enabled():
            options = tor_options(await asyncio.to_thread(runtime.ensure_ready))
        session = AsyncSession(
            headers={"Content-Type": "application/x-sentry-envelope"},
            cookies={},
            discard_cookies=True,
            default_headers=False,
            **(options or {"trust_env": False}),
        )
    except Exception:
        _LOGGER.debug("Could not create error-report session", exc_info=True)
        return False
    try:
        response = await session.post(
            ERROR_REPORT_URL,
            content=body,
            timeout=5,
            allow_redirects=False,
        )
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
        if enabled:
            message, report_id = build_error_report(
                error,
                operation=operation,
                location=location,
                context=context,
                correlation_id=report_id,
                version=version,
                include_traceback=include_traceback,
            )
            await report_public_error(
                message, error_type=type(error).__name__, operation=_report_label(operation, include_traceback),
                location=_report_label(location, include_traceback), correlation_id=report_id, version=version,
            )
    except Exception:
        _LOGGER.debug("Could not build error report", exc_info=True)
    return report_id
