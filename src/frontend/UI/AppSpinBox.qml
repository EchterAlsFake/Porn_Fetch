import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls

Controls.SpinBox {
    id: inputControl
    Layout.minimumHeight: Theme.carMode ? 64 : 0
    FontMetrics { id: metrics; font: inputControl.font }
    Layout.minimumWidth: Math.max(Theme.carMode ? 64 : 0,
        metrics.advanceWidth(textFromValue(value, locale)) + leftPadding + rightPadding + 24)
    focusPolicy: Qt.StrongFocus
    ContrastOutline { control: inputControl }
}
