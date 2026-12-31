"""Keep Qt diagnostics while silencing one redundant Wayland focus warning."""

import os
import re
import sys
import warnings
from collections.abc import Callable

from PySide6.QtCore import QMessageLogContext, QtMsgType, qFormatLogMessage, qInstallMessageHandler

_Handler = Callable[[QtMsgType, QMessageLogContext, str], object]
_unfocused_disable = re.compile(
    r"virtual void QtWaylandClient::QWaylandTextInputv3::disableSurface\(wl_surface ?\*\) "
    r"Trying to disable 0x0*[1-9a-fA-F][0-9a-fA-F]* but 0x0 is focused"
)


def _format_message(message_type, context, message):
    if message_type != QtMsgType.QtCriticalMsg:
        return qFormatLogMessage(message_type, context, message)
    # PySide6 6.12 warns about the deprecated QtSystemMsg alias when formatting
    # critical messages. Changing Python warning filters invalidates deduplication,
    # so keep this workaround off the ordinary logging path.
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message=r"Enum value 'QtMsgType\.QtSystemMsg' is marked as deprecated,.*",
            category=DeprecationWarning,
        )
        return qFormatLogMessage(message_type, context, message)


def _write_diagnostic(text: str) -> None:
    line = text + "\n"
    current = getattr(sys, "stderr", None)
    original = getattr(sys, "__stderr__", None)
    for stream in (current, original if original is not current else None):
        if stream is None:
            continue
        try:
            stream.write(line)
            stream.flush()
            return
        except Exception:
            # Redirected streams may be closed or supplied by another application.
            pass
    try:
        os.write(2, line.encode("utf-8", "backslashreplace"))
    except OSError:
        pass  # Detached launches may have no standard error descriptor either.


class _WaylandFilter:
    def __init__(self):
        self.previous: _Handler | None = None
        self.active = True

    def __call__(self, message_type, context, message):
        if (
            self.active
            and message_type == QtMsgType.QtWarningMsg
            and context.category == "qt.qpa.wayland.textinput"
            and _unfocused_disable.fullmatch(message)
        ):
            return

        if self.previous is not None:
            try:
                self.previous(message_type, context, message)
                return
            except Exception:
                # A failing callback must not turn a Qt diagnostic into an exception.
                pass
        try:
            formatted = _format_message(message_type, context, message)
        except Exception:
            formatted = message
        if formatted:
            _write_diagnostic(formatted)

    def restore(self) -> None:
        if not self.active:
            return
        self.active = False
        # Qt exposes a swap operation only. Leave a newer handler in place.
        current = qInstallMessageHandler(self.previous)
        if current is not self:
            qInstallMessageHandler(current)


def install_wayland_message_filter(platform_name: str) -> Callable[[], None] | None:
    """Install on the GUI thread after Qt has selected its platform plugin."""
    if sys.platform != "linux" or platform_name.partition("-")[0] != "wayland":
        return None

    handler = _WaylandFilter()
    previous = qInstallMessageHandler(handler)
    if isinstance(previous, _WaylandFilter):
        if previous.active:
            qInstallMessageHandler(previous)
            return None
        # A third party may have restored a handler from a closed GUI.
        previous = previous.previous
    handler.previous = previous
    return handler.restore
