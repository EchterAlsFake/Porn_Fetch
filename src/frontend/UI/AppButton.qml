import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as Controls

Controls.Button {
    id: control
    Layout.minimumHeight: Theme.carMode ? 64 : 0
    Layout.minimumWidth: Theme.carMode ? 64 : 0

    // Keep native style bindings for flat buttons and custom surfaces. Material
    // otherwise uses white text even on a bright orange filled button.
    Binding {
        target: control.contentItem
        property: "color"
        when: !!control.contentItem && (Theme.highContrast
              || (control.enabled && control.highlighted && !control.flat
                  && control.background && control.background.color !== undefined
                  && Qt.colorEqual(control.background.color, Theme.accent)))
        value: !control.enabled ? Theme.disabledInk : control.highlighted ? Theme.selectionInk : Theme.ink
        restoreMode: Binding.RestoreBindingOrValue
    }

    Binding {
        target: control.background ? control.background.layer : null
        property: "enabled"
        // Qt's software renderer loses the button surface with the Material shadow effect.
        when: (Theme.highContrast || control.GraphicsInfo.api === GraphicsInfo.Software) && control.background
        value: false
        restoreMode: Binding.RestoreBindingOrValue
    }

    Rectangle {
        objectName: "contrastButtonBackground"
        parent: control.background
        anchors.fill: parent
        visible: Theme.highContrast
        color: control.enabled && control.highlighted ? Theme.accent : Theme.background
        radius: 6
        border.width: control.visualFocus || (control.enabled && control.hovered) ? 3 : 2
        border.color: !control.enabled ? Theme.disabledInk : control.visualFocus ? Theme.accent : Theme.ink
    }
}
