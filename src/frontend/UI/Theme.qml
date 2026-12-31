pragma Singleton
import QtQuick

QtObject {
    readonly property bool carMode: typeof androidDisplay !== "undefined" && androidDisplay.carMode === true
    // Standalone previews without the application controller use Material.
    readonly property bool materialStyle: typeof themeManager === "undefined" || !themeManager
                                          || themeManager.activeStyle === "Material"
    property real globalPointSize: 14
    readonly property bool highContrast: typeof appSettings !== "undefined" && appSettings && appSettings.high_contrast === true
    readonly property bool dark: typeof appSettings === "undefined" || !appSettings || appSettings.dark_mode !== false
    readonly property real lightBrightness: typeof appSettings !== "undefined" && appSettings
                                           && typeof appSettings.light_theme_brightness === "number"
                                           ? appSettings.light_theme_brightness / 100 : 1
    function lightShade(value) {
        const color = Qt.color(value)
        return Qt.rgba(color.r * lightBrightness, color.g * lightBrightness,
                       color.b * lightBrightness, color.a)
    }
    readonly property color background: highContrast ? (dark ? "#000000" : "#ffffff")
                                                    : (dark ? "#121212" : lightShade("#ffffff"))
    readonly property color surface: highContrast ? background : (dark ? "#1e1e24" : lightShade("#ffffff"))
    readonly property color settingsCanvas: highContrast ? background : dark ? "#161619" : lightShade("#f5f5f8")
    readonly property color settingsDivider: highContrast ? ink : Qt.alpha(ink, dark ? 0.14 : 0.13)
    readonly property color ink: highContrast ? (dark ? "#ffffff" : "#000000")
                                             : (dark ? "#f0f2f8" : "#202431")
    readonly property color muted: highContrast ? ink : (dark ? "#b9c0cf" : "#566176")
    readonly property color disabledInk: dark ? "#b3b3b3" : "#555555"
    readonly property color outline: highContrast ? ink : (dark ? "#686b76" : "#80838c")
    readonly property color accent: highContrast ? (dark ? "#ffff00" : "#000080")
                                                : (typeof appSettings !== "undefined" && appSettings && appSettings.accent_color
                                                   ? appSettings.accent_color : "#6366f1")
    function luminance(color) {
        function linear(c) { return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4) }
        return 0.2126 * linear(color.r) + 0.7152 * linear(color.g) + 0.0722 * linear(color.b)
    }
    function readableInk(color) {
        const level = luminance(color) + 0.05
        return level / 0.05 >= 1.05 / level ? "#000000" : "#ffffff"
    }
    function accentText(onColor) {
        const a = luminance(accent) + 0.05
        const b = luminance(onColor) + 0.05
        return Math.max(a, b) / Math.min(a, b) >= 4.5 ? accent : ink
    }
    readonly property color selectionInk: readableInk(accent)
}
