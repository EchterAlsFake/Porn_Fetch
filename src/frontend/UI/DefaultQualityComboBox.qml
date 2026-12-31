import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AppComboBox {
    id: combo
    objectName: "defaultQualityCombo"
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    Accessible.name: qsTranslate("SettingsPage", "Quality")
    Accessible.description: AppStrings.videoQualityHelp
    readonly property var options: appSettings.quality_options
    model: options.map(option => {
        switch (option.quality) {
        case "best": return qsTranslate("SettingsPage", "Best available")
        case "half": return qsTranslate("SettingsPage", "Middle quality")
        case "worst": return qsTranslate("SettingsPage", "Lowest quality")
        default: return option.quality + "p"
        }
    })
    currentIndex: appSettings.quality

    function allowed(index) {
        return index >= 0 && index < options.length && (!options[index].premium || bridge.isPremium)
    }

    onActivated: index => {
        // Keyboard navigation can activate a disabled delegate.
        if (allowed(index)) backend.set_default_quality(index)
        if (currentIndex !== appSettings.quality)
            currentIndex = Qt.binding(() => appSettings.quality)
    }
    delegate: ItemDelegate {
        id: choice
        required property int index
        required property string modelData
        width: combo.width
        enabled: combo.allowed(index)
        highlighted: combo.highlightedIndex === index
        Accessible.name: modelData
        contentItem: RowLayout {
            Label {
                Layout.fillWidth: true
                text: choice.modelData
                color: choice.enabled ? Theme.ink : Theme.disabledInk
                wrapMode: Text.Wrap
            }
            Image {
                source: "qrc:/images/graphics/lock.png"
                visible: !choice.enabled
                Layout.preferredWidth: 16
                Layout.preferredHeight: 16
                fillMode: Image.PreserveAspectFit
            }
        }
    }
}
