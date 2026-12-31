import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AppComboBox {
    id: combo
    objectName: "downloadQualityCombo"
    required property var job
    Accessible.name: qsTranslate("DownloadsPage", "Video quality")
    visible: !job.preparation
    model: job.availableQualities
    function selectedIndex() {
        return model.findIndex(value => String(value) === job.selectedQuality)
    }
    function locked(value) {
        return !bridge.isPremium && backend.downloads.quality_requires_premium(String(value))
    }
    currentIndex: selectedIndex()
    displayText: currentIndex >= 0 ? currentText : count ? qsTranslate("DownloadsPage", "License required") : "—"

    delegate: ItemDelegate {
        id: option
        required property var modelData
        width: combo.width
        enabled: !combo.locked(modelData)
        Accessible.name: String(modelData)
        contentItem: RowLayout {
            spacing: 5
            Label {
                Layout.fillWidth: true
                text: String(option.modelData)
                textFormat: Text.PlainText
                color: option.enabled ? Theme.ink : Theme.disabledInk
                elide: Text.ElideRight
                verticalAlignment: Text.AlignVCenter
            }
            Image {
                source: "qrc:/images/graphics/lock.png"
                visible: !option.enabled
                Layout.preferredWidth: 16
                Layout.preferredHeight: 16
                fillMode: Image.PreserveAspectFit
            }
        }
    }
    onActivated: index => {
        if (enabled && index >= 0 && index < count && !locked(model[index]))
            backend.update_video_quality(job.jobId, String(model[index]))
        // Keyboard navigation can activate a disabled option. Reflect only the model's accepted choice.
        currentIndex = Qt.binding(selectedIndex)
    }
}
