"""Apply the GUI's shared theme to Qt controls and native palettes."""

from PySide6.QtCore import Property, QObject, Qt, Slot
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtQuickControls2 import QQuickStyle

from src.backend.config import SettingsManager, app_settings


def _selection_ink(accent: QColor) -> QColor:
    """Choose whichever of black and white has greater contrast, as in Theme.qml."""
    def linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    luminance = 0.2126 * linear(accent.redF()) + 0.7152 * linear(accent.greenF()) + 0.0722 * linear(accent.blueF())
    return QColor("black" if (luminance + 0.05) / 0.05 >= 1.05 / (luminance + 0.05) else "white")


def _palette(dark: bool, contrast: bool, brightness: int, accent: str) -> QPalette:
    if contrast:
        background = QColor("#000000" if dark else "#ffffff")
        ink = QColor("#ffffff" if dark else "#000000")
        surface, muted, outline = background, ink, ink
    else:
        level = brightness / 100
        background = QColor("#121212") if dark else QColor.fromRgbF(level, level, level)
        surface = QColor("#1e1e24") if dark else background
        ink = QColor("#f0f2f8" if dark else "#202431")
        muted = QColor("#b9c0cf" if dark else "#566176")
        outline = QColor("#686b76" if dark else "#80838c")

    role = QPalette.ColorRole
    palette = QPalette()
    highlight = QColor(accent)
    for name in (role.Window, role.Base, role.AlternateBase, role.ToolTipBase):
        palette.setColor(name, background)
    for name in (role.WindowText, role.Text, role.ToolTipText, role.ButtonText):
        palette.setColor(name, ink)
    for name in (role.Accent, role.Highlight, role.Link, role.LinkVisited):
        palette.setColor(name, highlight)
    palette.setColor(role.Button, surface)
    palette.setColor(role.HighlightedText, _selection_ink(highlight))
    palette.setColor(role.PlaceholderText, muted)
    palette.setColor(role.Mid, outline)
    if contrast:
        palette.setColor(role.BrightText, ink)
        palette.setColor(role.Light, background)
        palette.setColor(role.Midlight, background)
        palette.setColor(role.Dark, ink)
        palette.setColor(role.Shadow, ink)
    disabled = QColor("#b3b3b3" if dark else "#555555")
    for name in (role.Text, role.ButtonText, role.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, name, disabled)
    return palette


class ThemeManager(QObject):
    def __init__(self, parent: QObject | None = None, *, settings: SettingsManager = app_settings):
        super().__init__(parent)
        self._settings = settings
        self._applied: tuple[bool, bool, int, str] | None = None
        settings.darkModeChanged.connect(self._refresh_palette)
        settings.accentColorChanged.connect(self._refresh_palette)
        settings.accessibilityChanged.connect(self._refresh_palette)
        settings.lightThemeBrightnessChanged.connect(self._refresh_palette)
        self._refresh_palette()

    @Property(str, constant=True)
    def activeStyle(self) -> str:
        """The saved preference may be waiting for a restart."""
        return QQuickStyle.name()

    @Slot()
    def _refresh_palette(self) -> None:
        app = QGuiApplication.instance()
        if not isinstance(app, QGuiApplication):
            return
        settings = self._settings
        dark, contrast = settings.dark_mode, settings.high_contrast
        # Ignore settings masked by the current mode and unrelated accessibility changes.
        brightness = 100 if dark or contrast else settings.light_theme_brightness
        accent = ("#ffff00" if dark else "#000080") if contrast else settings.accent_color
        current = dark, contrast, brightness, accent
        if current == self._applied:
            return
        if self._applied is None or self._applied[0] != dark:
            app.styleHints().setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
        app.setPalette(_palette(*current))
        self._applied = current
