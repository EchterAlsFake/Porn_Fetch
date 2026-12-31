"""Render the real desktop UI while switching contrast and color schemes."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class ContrastThemeTests(unittest.TestCase):
    def test_live_contrast_schemes_buttons_fields_and_flag_images(self):
        script = r'''
import sys
from PySide6.QtCore import QSettings
style = sys.argv[1]
sys.argv = ['main.py', '--smoke-test']
from src.backend.config import app_settings
assert app_settings._settings.format() == QSettings.IniFormat
app_settings.core_style = style
app_settings.update_checks = False
app_settings.track_videos = False
app_settings.mark_license_offer_seen()
app_settings.mark_ukraine_message_seen()
app_settings.set_error_reporting_consent(False)
from src.backend import application_startup as application
gui = application.initialize_gui()
from PySide6.QtCore import QMetaObject, QObject, QTimer
from PySide6.QtGui import QImage, QPalette
from PySide6.QtQml import QQmlExpression, QQmlProperty
from unittest.mock import patch

errors = []
cases = iter(((True, True), (False, True), (False, False), (True, False)))
state = {}
def checked(callback):
    def run():
        try:
            callback()
        except Exception as error:
            errors.append(repr(error))
            gui.app.quit()
    return run

def next_case():
    try:
        dark, contrast = next(cases)
    except StopIteration:
        verify_brightness()
        return
    state.update(dark=dark, contrast=contrast)
    app_settings.dark_mode = dark
    app_settings.high_contrast = contrast
    QTimer.singleShot(350, checked(verify_case))

def verify_case():
    window = gui.engine.rootObjects()[-1]
    dark, contrast = state['dark'], state['contrast']
    window.findChild(QObject, 'videoUrlInput').setProperty('text', 'https://example.invalid/video')
    button = window.findChild(QObject, 'getVideoButton')
    background = button.findChild(QObject, 'contrastButtonBackground')
    assert background.property('visible') == contrast
    if contrast:
        base, ink, accent, selected = ('#000000', '#ffffff', '#ffff00', '#000000') if dark else (
            '#ffffff', '#000000', '#000080', '#ffffff')
        assert window.property('background').property('color').name() == base
        assert background.property('color').name() == accent
        assert button.property('contentItem').property('color').name() == selected
        ordinary = window.findChild(QObject, 'downloadAdvancedButton')
        assert ordinary.property('contentItem').property('color').name() == ink
        field = window.findChild(QObject, 'videoUrlInput')
        outline = field.findChild(QObject, 'contrastControlOutline')
        assert outline.property('visible') and QQmlProperty.read(outline, 'border.width') >= 2
        stats = window.findChild(QObject, 'statisticsPage')
        assert stats.property('cardColor').name() == base
        assert stats.property('foregroundColor').name() == ink
        assert gui.app.palette().color(QPalette.Window).name() == base
        assert gui.app.palette().color(QPalette.HighlightedText).name() == selected
    else:
        verify_accents(window, button, dark)
    QTimer.singleShot(30, checked(next_case))

def verify_accents(window, button, dark):
    palette = gui.app.palette()
    assert palette.window().color() == window.property('background').property('color')
    assert palette.button().color().name() == ('#1e1e24' if dark else '#ffffff')
    assert palette.text().color().name() == ('#f0f2f8' if dark else '#202431')
    assert palette.placeholderText().color().name() == ('#b9c0cf' if dark else '#566176')
    assert palette.color(QPalette.Disabled, QPalette.Text).name() == ('#b3b3b3' if dark else '#555555')
    for accent in ('#6366f1', '#f44336', '#4caf50', '#ff9800', '#9c27b0'):
        selected = '#ffffff' if accent == '#9c27b0' else '#000000'
        app_settings.accent_color = accent
        palette = gui.app.palette()
        assert palette.color(QPalette.Accent).name() == accent
        assert palette.highlight().color().name() == accent
        assert palette.highlightedText().color().name() == selected
        for name in ('videoUrlInput', 'downloadTitlePattern'):
            field = window.findChild(QObject, name)
            assert field.property('selectionColor').name() == accent, name
            assert field.property('selectedTextColor').name() == selected, name
        if style == 'Material':
            assert button.property('contentItem').property('color').name() == selected, accent

def verify_brightness():
    window = gui.engine.rootObjects()[-1]
    manager = gui.engine.rootContext().contextProperty('themeManager')
    app_settings.core_style = 'Fusion' if style == 'Material' else 'Material'
    assert manager.activeStyle == style
    for name in ('downloadsPage', 'statisticsPage'):
        assert window.findChild(QObject, name).property('materialStyle') == (style == 'Material'), name
    app_settings.core_style = style
    with patch.object(gui.app, 'setPalette', wraps=gui.app.setPalette) as apply:
        app_settings.light_theme_brightness = 77
        app_settings.reduced_motion = True
        app_settings.car_controls = True
        apply.assert_not_called()
        app_settings.high_contrast = True
        app_settings.accent_color = '#ff9800'
        app_settings.light_theme_brightness = 85
        apply.assert_called_once()
    app_settings.reduced_motion = False
    app_settings.car_controls = False
    app_settings.dark_mode = False
    app_settings.high_contrast = False
    assert gui.app.palette().highlight().color().name() == '#ff9800'
    app_settings.light_theme_brightness = 80
    QTimer.singleShot(100, checked(verify_dimmed))

def verify_dimmed():
    window = gui.engine.rootObjects()[-1]
    assert window.property('background').property('color').name() == '#cccccc'
    assert gui.app.palette().color(QPalette.Window).name() == '#cccccc'
    assert gui.app.palette().color(QPalette.Base).name() == '#cccccc'
    assert window.findChild(QObject, 'statisticsPage').property('cardColor').name() == '#cccccc'
    slider = window.findChild(QObject, 'lightThemeBrightnessSlider')
    assert slider.property('value') == 80
    assert slider.property('enabled')
    app_settings.high_contrast = True
    assert not slider.property('enabled')
    assert window.property('background').property('color').name() == '#ffffff'
    app_settings.light_theme_brightness = 100
    verify_flags()

def verify_flags():
    window = gui.engine.rootObjects()[-1]
    app_settings.dark_mode = False
    app_settings.high_contrast = True
    combo = window.findChild(QObject, 'contentLanguageComboBox')
    assert combo.property('count') == 14
    assert combo.property('currentText') == 'English'
    assert combo.property('currentValue') == 'en-US'
    image = combo.findChild(QObject, 'selectedContentLanguageFlag')
    assert image.property('source').toString().endswith('/flags/us.svg')
    for code in ('cz', 'de', 'us', 'es', 'ph', 'fr', 'it', 'nl', 'jp', 'pl', 'pt', 'ru', 'ua', 'cn'):
        assert not QImage(':/images/graphics/flags/' + code + '.svg').isNull(), code
    window.findChild(QObject, 'mainNavigation').setProperty('currentIndex', 4)
    expression = QQmlExpression(gui.engine.rootContext(), combo, 'popup.open()')
    expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    QTimer.singleShot(350, checked(finish))

def finish():
    window = gui.engine.rootObjects()[-1]
    combo = window.findChild(QObject, 'contentLanguageComboBox')
    surface = combo.findChild(QObject, 'contrastPopupSurface')
    assert surface.property('visible') and surface.property('color').name() == '#ffffff'
    QQmlExpression(gui.engine.rootContext(), combo, 'popup.close()').evaluate()
    window.resize(605, 500)
    app_settings.font_size = 72
    QTimer.singleShot(350, checked(verify_large_text))

def verify_large_text():
    window = gui.engine.rootObjects()[-1]
    for name in ('cleanupButton', 'resetTextSizeButton', 'openOutputFolderButton'):
        action = window.findChild(QObject, name)
        assert action.isVisible() and action.width() + 1 >= action.implicitWidth(), name
    assert app_settings.font_size == 72
    window.findChild(QObject, 'resetTextSizeButton').clicked.emit()
    assert app_settings.font_size == 12
    print('Contrast schemes and flag images verified', flush=True)
    gui.app.quit()

def window_created(window, url):
    if url.fileName() == "Main.qml":
        QTimer.singleShot(150, checked(next_case))
gui.engine.objectCreated.connect(window_created)
# This interactive test drives the offline window until the last assertion.
with patch.object(application, '_run_smoke_loop', lambda app: app.exec()):
    application.main(gui)
assert not errors, errors
'''
        root = Path(__file__).resolve().parents[3]
        for style in ("Material", "Fusion"):
            with self.subTest(style=style), tempfile.TemporaryDirectory(prefix="contrast-theme-") as directory:
                env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                           QML_DISABLE_DISK_CACHE="1", XDG_CONFIG_HOME=directory + "/config",
                           XDG_DATA_HOME=directory + "/data", XDG_CACHE_HOME=directory + "/cache")
                env.pop("PORN_FETCH_TEST_ENV", None)
                result = subprocess.run([sys.executable, "-c", script, style], cwd=root, env=env,
                                        capture_output=True, text=True, timeout=25)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("Contrast schemes and flag images verified", result.stdout)
                self.assertNotIn("TypeError:", result.stderr)
                self.assertNotIn("ReferenceError:", result.stderr)
