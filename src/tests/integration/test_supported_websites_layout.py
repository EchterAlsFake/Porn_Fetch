"""Exercise the actual catalog controls across native Qt Quick styles."""
import os
import subprocess
import sys
import unittest
from pathlib import Path


class SupportedWebsitesLayoutTests(unittest.TestCase):
    def test_responsive_page_has_stable_size_hint_across_desktop_styles(self):
        script = r'''
import sys
from pathlib import Path
from PySide6.QtCore import QObject, QPointF, Qt, QUrl, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from src.backend.qml_lifecycle import destroy_qml_engine
from src.backend.application import Backend

class Catalog(QObject):
    @Slot(str, result="QVariantList")
    def matchingWebsites(self, query):
        return Backend.matchingWebsites(self, query)

QQuickStyle.setStyle(sys.argv[1])
app = QGuiApplication([])
engine = QQmlApplicationEngine()
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
backend = Catalog()
engine.rootContext().setContextProperty('backend', backend)
ui = Path('src/frontend/UI').resolve()
engine.loadData(b"""import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
ApplicationWindow {
    visible: true; width: 1280; height: 800
    property QtObject appSettings: QtObject {
        property int font_size: 12
        signal anonymousModeChanged(bool anonymous)
    }
    StackLayout {
        anchors.fill: parent
        currentIndex: 0
        Item {}
        SupportedWebsitesPage {}
    }
}""", QUrl.fromLocalFile(str(ui / 'SupportedWebsitesLayoutTest.qml')))
assert engine.rootObjects(), warnings
window = engine.rootObjects()[0]
page = window.findChild(QQuickItem, 'supportedWebsitesPage')
settings = window.property('appSettings')
hint = page.implicitWidth()
def visual_items(item):
    yield item
    for child in item.childItems():
        yield from visual_items(child)
try:
    for font_size in (12, 20):
        settings.setProperty('font_size', font_size)
        for width in (320, 599, 600, 1280):
            window.resize(width, 800)
            page.parentItem().setProperty('currentIndex', 1)
            QTest.qWait(30)
            assert page.width() == width, (page.width(), width)
            assert page.implicitWidth() == hint, (hint, page.implicitWidth(), width)
            assert any(item.objectName() == 'websiteCard-pornhub' for item in visual_items(page))
            page.parentItem().setProperty('currentIndex', 0)
    page.parentItem().setProperty('currentIndex', 1)
    page.setProperty('showBackButton', False)
    page.setProperty('showHeading', False)
    window.requestActivate()
    view = page.findChild(QQuickItem, 'websitesScroller').property('contentItem')
    search = page.findChild(QQuickItem, 'websiteSearch')
    for width, height in ((320, 420), (540, 230)):
        window.resize(width, height)
        QTest.qWait(60)
        assert view.height() >= height - 48, (view.height(), height)
        assert view.width() >= width - 80, (view.width(), width)
        assert view.property('contentHeight') > view.height()
        search.forceActiveFocus()
        QTest.keyClick(window, Qt.Key_Return)
        QTest.qWait(60)
        first = window.activeFocusItem()
        assert first.objectName() == 'websiteCard-beeg', first
        assert 0 <= first.mapToItem(view, QPointF()).y() < view.height()
        assert first.width() >= 230, first.width()
        QTest.keyClick(window, Qt.Key_Return)
        assert first.property('checked')
        QTest.keyClick(window, Qt.Key_Return)
        assert not first.property('checked')
        QTest.keyClick(window, Qt.Key_Up)
        assert window.activeFocusItem().objectName() == 'websiteTypeFilter'
        QTest.keyClick(window, Qt.Key_Up)
        assert search.hasActiveFocus()
        QTest.qWait(50)
        assert view.property('atYBeginning')
    search.setProperty('text', 'youjizz')
    QTest.qWait(50)
    QTest.keyClick(window, Qt.Key_Return)
    QTest.keyClick(window, Qt.Key_Return)
    QTest.qWait(60)
    card = window.activeFocusItem()
    assert card.objectName() == 'websiteCard-youjizz' and card.height() > view.height()
    top = view.property('contentY')
    QTest.keyClick(window, Qt.Key_Down)
    assert card.hasActiveFocus() and view.property('contentY') > top
    QTest.keyClick(window, Qt.Key_Up)
    assert card.hasActiveFocus() and view.property('contentY') <= top + 12
    for query in ('pornhub', 'pornhub.com', 'www.pornhub.com', 'https://www.pornhub.com/channels/example'):
        search.setProperty('text', query)
        QTest.qWait(20)
        assert any(item.objectName() == 'websiteCard-pornhub' for item in visual_items(page)), query
    for query, site in [('https://de.xvideos.com/example', 'xvideos'), ('pornhat.one', 'pornhat'),
                        ('TUBE8.FR', 'tube8'), ('media.redgifs.com', 'redgifs')]:
        search.setProperty('text', query)
        QTest.qWait(20)
        assert any(item.objectName() == 'websiteCard-' + site for item in visual_items(page)), query
    search.setProperty('text', 'https://de.porn.com/scene/123')
    QTest.qWait(50)
    card = next(item for item in visual_items(page) if item.objectName() == 'websiteCard-porn')
    site, = backend.matchingWebsites('porn.com')
    assert site['notice'] and not card.property('checked')
    for expanded in (False, True):
        card.setProperty('checked', expanded)
        QTest.qWait(30)
        visible = [item.property('text') for item in visual_items(card) if item.isVisible()]
        assert site['notice'] in visible
        assert (site['details'] in visible) == expanded
    window.findChild(QQuickItem, 'websiteTypeFilter').setProperty('currentIndex', 2)
    search.setProperty('text', 'tnaflix')
    QTest.qWait(20)
    assert any(item.objectName() == 'websiteCard-tnaflix' for item in visual_items(page))
    search.setProperty('text', 'tube8.fr')
    QTest.qWait(20)
    assert not any(item.objectName().startswith('websiteCard-') for item in visual_items(page))
    settings.anonymousModeChanged.emit(True)
    assert search.property('text') == ''
    assert page.findChild(QQuickItem, 'websiteTypeFilter').property('currentIndex') == 0
    assert not warnings, warnings
finally:
    window.close()
    destroy_qml_engine(engine)
'''
        root = Path(__file__).resolve().parents[3]
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                   QML_DISABLE_DISK_CACHE="1")
        for style in ("Material", "Fusion", "Universal"):
            with self.subTest(style=style):
                result = subprocess.run([sys.executable, "-c", script, style], cwd=root, env=env,
                                        capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
