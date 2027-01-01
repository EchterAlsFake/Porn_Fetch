"""Offline update presentation; opt in to the native renderer with a display."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class UpdateDialogTests(unittest.TestCase):
    def test_startup_opt_out_and_activity_review_with_long_notes(self):
        script = r'''
import sys
import traceback
from src.backend.config import app_settings, SettingsManager
from PySide6.QtCore import QSettings
assert app_settings._settings.format() == QSettings.IniFormat
app_settings.language = 1  # Assertions below check the English UI copy.
app_settings.update_checks = False
app_settings.track_videos = False
app_settings.mark_license_offer_seen()
app_settings.mark_ukraine_message_seen()
app_settings.set_error_reporting_consent(False)
mobile = '--android' in sys.argv
sys.argv = ['main.py', '--smoke-test']
if mobile:
    sys.argv.append('--android')
from src.backend import application_startup as application
gui = application.initialize_gui()
from PySide6.QtCore import QMetaObject, QObject, QTimer
from PySide6.QtGui import QFont
from PySide6.QtQuick import QQuickTextDocument
from unittest.mock import Mock, patch

errors = []
state = {}
def checked(callback):
    def run():
        try:
            callback()
        except Exception as error:
            errors.append(traceback.format_exc())
            gui.app.quit()
    return run

def offer(window):
    backend = gui.engine.rootContext().contextProperty('backend')
    verify_startup(window, backend)
    details = dict(version='999.0.0', automatic=True, install_allowed=True,
                   download_size=500_000_000,
                   changelog=('# Update notes\n\n- Added RedTube\n- **Cleanup on stop**\n\n'
                              '[development checklist](https://pornfetch.to/checklist)\n\n'
                              + 'Release notes for offline rendering checks. ' * 100),
                   changelog_format='markdown')
    state.update(window=window, backend=backend, details=details,
                 dialog=window.findChild(QObject, 'updateDialog'))
    backend._available_update = details
    backend.updateAvailable.emit(details)
    QTimer.singleShot(600, checked(suppress))

def verify_startup(window, backend):
    # Exercise the real startup function with network and services disconnected.
    startup = window.findChild(QObject, 'applicationStartup')
    assert startup is not None
    sys.argv.remove('--smoke-test')
    backend._services_started = True
    try:
        with patch.object(backend, '_request_update_check') as check:
            app_settings.update_checks = True
            QMetaObject.invokeMethod(startup, 'continueStartup')
            check.assert_not_called()  # First-use setup is still incomplete.
            app_settings._settings.setValue('Onboarding/license_accepted_sha256', 'test')
            app_settings._settings.setValue('Onboarding/setup_completed', True)
            app_settings.setupChanged.emit()
            QMetaObject.invokeMethod(startup, 'continueStartup')
            QMetaObject.invokeMethod(startup, 'continueStartup')
            check.assert_called_once()
            startup.setProperty('startupContinued', False)
            app_settings.update_checks = False
            QMetaObject.invokeMethod(startup, 'continueStartup')
            check.assert_called_once()  # The saved opt-out skips future startup checks.
    finally:
        sys.argv.append('--smoke-test')

def suppress():
    dialog = state['dialog']
    assert dialog.property('visible'), 'Startup update dialog did not open'
    size = dialog.findChild(QObject, 'updateDownloadSizeText')
    assert size.property('visible'), 'Download size must be visible before downloading'
    expected_size = '500.0 MB' if mobile else '476.8 MiB'
    assert size.property('text') == 'Download size: ' + expected_size, size.property('text')
    if mobile:
        dialog.setProperty('busy', True)
        state['backend'].updateProgress.emit(125_000_000, 500_000_000)
        state['backend'].updateCheckStarted.emit()
        state['backend'].updateAvailable.emit(dict(state['details'], version='late'))
        assert dialog.property('busy') and dialog.property('details')['version'] == '999.0.0'
        bar = dialog.findChild(QObject, 'androidUpdateProgressBar')
        assert bar.property('visible') and not bar.property('indeterminate')
        assert bar.property('value') / bar.property('to') == 0.25
        label = dialog.findChild(QObject, 'androidUpdateProgressText')
        assert label.property('visible') and label.property('text') == '125.0 / 500.0 MB'
        dialog.setProperty('busy', False)
    notes = dialog.findChild(QObject, 'updateChangelogText')
    assert len(notes.property('text')) > 2000
    assert notes.property('readOnly') and notes.property('selectByMouse')
    quick_document = notes.property('textDocument')
    document = quick_document.textDocument()
    assert document.firstBlock().blockFormat().headingLevel() == 1, 'Markdown heading was lost'
    assert document.find('Added RedTube').block().textList(), 'Markdown list was lost'
    assert document.find('Cleanup on stop').charFormat().fontWeight() >= QFont.Bold, 'Markdown bold was lost'
    link = document.find('development checklist').charFormat()
    assert link.isAnchor() and link.anchorHref() == 'https://pornfetch.to/checklist', 'Markdown link was lost'
    if not mobile:
        install = dialog.findChild(QObject, 'installUpdateButton')
        cancel = dialog.findChild(QObject, 'cancelUpdateButton')
        assert install.property('text') == 'Update now' and not cancel.property('visible')
        backend = state['backend']
        task = Mock()
        task.done.return_value = False
        backend._auto_update_task = task
        dialog.setProperty('updateInProgress', True)
        backend.updateProgress.emit(125_000_000, 500_000_000)
        assert cancel.property('visible') and cancel.property('enabled')
        assert not install.property('visible')
        cancel.clicked.emit()
        task.cancel.assert_called_once_with()
        assert not cancel.property('enabled')
        assert dialog.findChild(QObject, 'updateStatusText').property('text') == 'Cancelling…'
        backend.updateFinished.emit()
        assert install.property('enabled') and not cancel.property('visible')
        dialog.setProperty('updateInProgress', True)
        backend.updateHandoffStarted.emit()
        assert not cancel.property('visible') and not install.property('enabled')
        backend._auto_update_task = None
        backend.updateFinished.emit()
    assert not dialog.findChild(QObject, 'updateReleasesButton')
    app_settings.update_prompts = False
    restored = SettingsManager(QSettings(app_settings._settings.fileName(), QSettings.IniFormat))
    assert not restored.update_prompts, 'Opt-out did not persist'
    assert dialog.findChild(QObject, 'hideUpdatePromptsCheckBox').property('checked')
    QMetaObject.invokeMethod(dialog, 'close')
    QTimer.singleShot(500, checked(offer_again))

def offer_again():
    state['backend'].updateAvailable.emit(state['details'])
    QTimer.singleShot(500, checked(open_activity))

def open_activity():
    assert not state['dialog'].property('visible'), 'Suppressed startup dialog reopened'
    if mobile:
        state['backend'].review_update()
        QTimer.singleShot(600, checked(verify_review))
        return
    state['backend'].notifications.publish('Version 999.0.0 is available.', action='updates')
    state['window'].findChild(QObject, 'recentActivityButton').clicked.emit()
    QTimer.singleShot(500, checked(review))

def review():
    activity = state['window'].findChild(QObject, 'recentActivityDialog')
    assert activity.property('visible')
    def walk(item):
        yield item
        for child in item.childItems():
            yield from walk(child)
    content = activity.findChild(QObject, 'recentActivityList').property('contentItem')
    buttons = [item for item in walk(content)
               if item.property('text') == 'Review update' and hasattr(item, 'clicked')]
    assert len(buttons) == 1, 'Missing activity review action'
    buttons[0].clicked.emit()
    QTimer.singleShot(600, checked(verify_review))

def verify_review():
    assert state['dialog'].property('visible'), 'Manual review must ignore the startup opt-out'
    if not mobile:
        assert not state['window'].findChild(QObject, 'recentActivityDialog').property('visible')
    state['backend'].updateAvailable.emit(dict(state['details'], automatic=False, changelog_format='html',
        changelog='<h2>Legacy notes</h2><ul><li><b>Fixed updates</b></li></ul>'))
    QTimer.singleShot(600, checked(verify_html))

def verify_html():
    notes = state['dialog'].findChild(QObject, 'updateChangelogText')
    quick_document = notes.property('textDocument')
    document = quick_document.textDocument()
    assert document.firstBlock().blockFormat().headingLevel() == 2, 'HTML heading was lost'
    fixed = document.find('Fixed updates')
    assert fixed.block().textList() and fixed.charFormat().fontWeight() >= QFont.Bold
    details = dict(state['details'], automatic=False, install_allowed=False,
                   download_size=0, release_url='https://pornfetch.to/download/ios')
    del details['changelog_format']
    details['changelog'] = '\ufeff' + details['changelog']
    if mobile:
        state['window'].resize(800, 360)
    state['backend'].updateAvailable.emit(details)
    QTimer.singleShot(100, checked(verify_manual_download))

def verify_manual_download():
    notes = state['dialog'].findChild(QObject, 'updateChangelogText')
    quick_document = notes.property('textDocument')
    document = quick_document.textDocument()
    assert document.firstBlock().blockFormat().headingLevel() == 1, 'Untagged Markdown after HTML'
    assert document.find('Added RedTube').block().textList()
    if mobile:
        scroll = state['dialog'].findChild(QObject, 'androidUpdateScroll')
        assert scroll.property('availableHeight') >= 80, 'Landscape lost the release notes'
        assert scroll.property('contentHeight') > scroll.property('availableHeight')
        assert notes.property('width') <= scroll.property('availableWidth') + 1
    size = state['dialog'].findChild(QObject, 'updateDownloadSizeText')
    assert size.property('text') == 'Download size: unavailable', 'Unknown size must clear the previous offer'
    button = state['dialog'].findChild(QObject, 'installUpdateButton')
    assert button.property('text') == 'Open release page ↗', 'Manual updates need a download link'
    assert button.property('enabled'), 'Manual updates must remain actionable'
    print('Update dialog verified', flush=True)
    gui.app.quit()

def window_created(window, url):
    if url.fileName() in ("Main.qml", "AndroidMain.qml"):
        QTimer.singleShot(100, checked(lambda: offer(window)))
gui.engine.objectCreated.connect(window_created)
# This interactive test drives the offline window until the last assertion.
with patch.object(application, '_run_smoke_loop', lambda app: app.exec()):
    application.main(gui)
assert not errors, errors
'''
        root = Path(__file__).resolve().parents[3]
        for layout in ('desktop', 'mobile'):
            with self.subTest(layout=layout), tempfile.TemporaryDirectory(prefix="update-dialog-") as directory:
                self.run_dialog(script, root, directory, layout)

    def run_dialog(self, script, root, directory, layout):
        env = dict(os.environ, XDG_CONFIG_HOME=directory + "/config",
                   XDG_DATA_HOME=directory + "/data", XDG_CACHE_HOME=directory + "/cache")
        env.pop("PORN_FETCH_TEST_ENV", None)
        env["QML_DISABLE_DISK_CACHE"] = "1"
        if os.environ.get("PORNFETCH_NATIVE_UPDATE_TEST") == "1":
            env.pop("QT_QPA_PLATFORM", None)
            env.pop("QT_QUICK_BACKEND", None)
        else:
            env.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
        # Config chooses its settings store at import time. XDG paths alone do not
        # isolate native preferences on macOS.
        command = [sys.executable, "-X", "faulthandler", "-c", script, "--smoke-test"]
        if layout == 'mobile':
            command.append('--android')
        result = subprocess.run(command,
                                cwd=root, env=env, capture_output=True, text=True, timeout=25)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Update dialog verified", result.stdout)
        self.assertNotIn("TypeError:", result.stderr)
        self.assertNotIn("ReferenceError:", result.stderr)
