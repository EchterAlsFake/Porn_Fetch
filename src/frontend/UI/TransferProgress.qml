import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material

ProgressBar {
    required property string phase
    from: 0
    to: 100
    indeterminate: phase === "waiting" || phase === "queued" || phase === "finishing" || (phase === "remuxing" && !value)
    Material.accent: phase === "remuxing" && !Theme.highContrast
                     ? (Theme.dark ? "#36D7AD" : "#00866D") : Theme.accent
}
