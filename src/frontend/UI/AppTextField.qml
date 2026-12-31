import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Material
import QtQuick.Controls as Controls

Controls.TextField {
    id: inputControl
    Layout.minimumHeight: Theme.carMode ? 64 : 0
    Material.containerStyle: Theme.highContrast ? Material.Filled : Material.Outlined
    placeholderTextColor: Theme.muted
    selectionColor: Theme.accent
    selectedTextColor: Theme.selectionInk
    ContrastOutline { control: inputControl }
    Binding {
        target: inputControl
        property: "placeholderTextColor"
        when: Theme.highContrast
        value: Theme.disabledInk
        restoreMode: Binding.RestoreBindingOrValue
    }
}
