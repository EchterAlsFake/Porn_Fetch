import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material

ProgressBar {
    required property string phase
    from: 0
    to: 100
    readonly property string percentText: value > 0 && value < 1 ? "<1" : String(value)
    indeterminate: phase === "waiting" || phase === "queued" || phase === "finishing"
                   || ((phase === "downloading" || phase === "remuxing") && !value)
    Material.accent: phase === "remuxing" && !Theme.highContrast
                     ? (Theme.dark ? "#36D7AD" : "#00866D") : Theme.accent
}
