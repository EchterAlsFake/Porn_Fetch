import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    required property string iso
    required property string fieldLabel
    required property string feedback
    signal edited(string value)
    function focusInput() { dateInput.forceActiveFocus() }
    function parts(value) {
        const match = /^(\d{4})-(\d\d)-(\d\d)$/.exec(value)
        const result = new Date()
        result.setHours(12, 0, 0, 0)
        if (match) result.setFullYear(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
        return result
    }
    function pad(value, size) { return String(value).padStart(size, "0") }
    Label { text: root.fieldLabel; color: Theme.muted }
    RowLayout {
        Layout.fillWidth: true
        AppTextField {
            id: dateInput
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: root.iso
            placeholderText: "YYYY-MM-DD"
            Accessible.name: root.fieldLabel + " (YYYY-MM-DD)"
            Accessible.description: root.feedback
            onTextEdited: root.edited(text)
        }
        AppButton {
            text: qsTr("Calendar")
            Accessible.name: root.fieldLabel + " · " + text
            onClicked: {
                const d = root.parts(root.iso)
                year.value = d.getFullYear()
                month.currentIndex = d.getMonth()
                calendar.open()
            }
        }
    }
    Label {
        visible: root.iso !== "" && !root.feedback
        text: visible ? root.parts(root.iso).toLocaleDateString(Qt.locale(), Locale.LongFormat) : ""
        wrapMode: Text.Wrap
        Layout.fillWidth: true
    }
    Dialog {
        id: calendar
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(380, parent.width - 16)
        title: root.fieldLabel
        modal: true
        background: Rectangle { radius: 12; color: Theme.surface; border.color: Theme.outline }
        footer: DialogButtonBox {
            AppButton { text: qsTr("Close"); DialogButtonBox.buttonRole: DialogButtonBox.RejectRole }
        }
        contentItem: ColumnLayout {
            RowLayout {
                AppComboBox {
                    id: month
                    Layout.fillWidth: true
                    model: Array.from({length: 12}, (_, i) => Qt.locale().standaloneMonthName(i))
                }
                AppSpinBox {
                    id: year
                    from: 1; to: 9999; editable: true
                    textFromValue: value => String(value)
                    Accessible.name: qsTr("Year")
                }
            }
            DayOfWeekRow { locale: Qt.locale(); Layout.fillWidth: true }
            MonthGrid {
                id: grid
                locale: Qt.locale()
                Layout.fillWidth: true
                Layout.preferredHeight: 230
                month: Math.max(0, month.currentIndex)
                year: year.value
                delegate: Button {
                    required property var model
                    text: String(model.day)
                    flat: true
                    padding: 0
                    enabled: model.month === grid.month
                    Accessible.name: model.date.toLocaleDateString(Qt.locale(), Locale.LongFormat)
                    onClicked: { root.edited(root.pad(model.year, 4) + "-" + root.pad(model.month + 1, 2) + "-" + root.pad(model.day, 2)); calendar.close() }
                }
            }
        }
    }
}
