"""Recognize browser-style history gestures before delivery to Qt Quick controls."""
from time import monotonic

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
from PySide6.QtGui import QEventPoint, QInputDevice, QTouchEvent


class NavigationGestures(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.history = window.findChild(QObject, "navigationHistory")
        self.starts = None
        self.touch_blocked = False
        self.claimed = False
        self.wheel_x = self.wheel_y = self.last_wheel = 0
        self.wheel_done = False
        self.wheel_claimed = False
        window.installEventFilter(self)

    def eventFilter(self, window, event):
        kind = event.type()
        if kind == QEvent.Type.Wheel:
            return self._wheel(event)
        if kind in (QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd):
            if event.pointingDevice().type() == QInputDevice.DeviceType.TouchScreen:
                return self._touch(window, event)
        if kind in (QEvent.Type.TouchCancel, QEvent.Type.WindowDeactivate):
            self.history.endSwipe()
            self.starts = None
            self.touch_blocked = True
            self.claimed = False
            self.last_wheel = 0
        return False

    def _wheel(self, event):
        phase = event.phase()
        now = monotonic()
        if phase == Qt.ScrollBegin or (phase == Qt.NoScrollPhase and now - self.last_wheel > 0.25):
            self.history.endSwipe()
            self.wheel_x = self.wheel_y = 0
            self.wheel_done = False
            self.wheel_claimed = False
        self.last_wheel = now
        if phase == Qt.ScrollEnd:
            claimed = self.wheel_claimed
            if not claimed:
                self.history.endSwipe()
            self.wheel_x = self.wheel_y = 0
            self.wheel_done = self.wheel_claimed = False
            return claimed
        if event.modifiers() or not self.history.property("gesturesEnabled"):
            self.wheel_done = True
            self.history.endSwipe()
            return False
        if self.wheel_done:
            return self.wheel_claimed
        pixels = not event.pixelDelta().isNull()
        if not pixels and event.pointingDevice().type() != QInputDevice.DeviceType.TouchPad:
            return False
        delta = event.pixelDelta() if pixels else event.angleDelta()
        self.wheel_x += delta.x() if event.inverted() else -delta.x()
        self.wheel_y += abs(delta.y())
        if abs(self.wheel_x) <= 2 * self.wheel_y or phase == Qt.ScrollMomentum:
            self.history.endSwipe()
            return False
        if not self.history.property("canGoBack" if self.wheel_x > 0 else "canGoForward"):
            self.history.endSwipe()
            return False
        direction = -1 if self.wheel_x > 0 else 1
        progress = abs(self.wheel_x) / (80 if pixels else 240)
        self.history.previewSwipe(direction, progress, event.position().y(), phase == Qt.NoScrollPhase)
        if progress >= 1:
            self.wheel_done = True
            self.wheel_claimed = True
            self.history.completeSwipe(direction)
        return True

    def _touch(self, window, event):
        points = event.points()
        if event.type() == QEvent.Type.TouchBegin:
            self.history.endSwipe()
            self.starts = None
            self.claimed = False
            self.touch_blocked = not self.history.property("gesturesEnabled")
        if len(points) > 2 or not self.history.property("gesturesEnabled"):
            self.touch_blocked = True
            self.history.endSwipe()
        if self.touch_blocked or len(points) != 2:
            return self.claimed
        if self.starts is None:
            self.starts = {p.id(): p.position() for p in points}
            return False
        if any(p.id() not in self.starts for p in points):
            self.touch_blocked = True
            self.history.endSwipe()
            return self.claimed

        a, b = [p.position() - self.starts[p.id()] for p in points]
        horizontal = (a.x() * b.x() > 0 and abs(a.x()) > 2 * abs(a.y())
                      and abs(b.x()) > 2 * abs(b.y()))
        distance = min(abs(a.x()), abs(b.x()))
        center_y = sum(p.position().y() for p in points) / 2
        released = any(p.state() == QEventPoint.State.Released for p in points)
        if horizontal and distance >= 18 and not self.claimed:
            # Release any pressed button, slider or Flickable before it can interpret
            # the fingers lifting as a click. Subsequent points belong to this gesture.
            starts = self.starts
            QCoreApplication.sendEvent(window, QTouchEvent(QEvent.Type.TouchCancel, event.pointingDevice()))
            self.touch_blocked = False
            self.claimed = True
            self.starts = starts
        direction = -1 if a.x() > 0 else 1
        if self.claimed and horizontal:
            self.history.previewSwipe(direction, distance / 72, center_y, False)
        else:
            self.history.endSwipe()
        if released:
            self.touch_blocked = True
            if self.claimed and horizontal and distance >= 72:
                self.history.completeSwipe(direction)
            else:
                self.history.endSwipe()
        return self.claimed
