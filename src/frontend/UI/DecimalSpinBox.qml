import QtQuick

AppSpinBox {
    id: spin
    required property real realTo
    required property real realValue
    property real realStepSize: 0.1
    readonly property int factor: 100
    signal realValueModified(real newValue)

    editable: true
    inputMethodHints: Qt.ImhFormattedNumbersOnly
    from: 0
    to: Math.round(realTo * factor)
    stepSize: Math.max(1, Math.round(realStepSize * factor))
    value: Math.round(realValue * factor)
    validator: DoubleValidator {
        bottom: 0
        top: spin.realTo
        decimals: 2
        notation: DoubleValidator.StandardNotation
        locale: spin.locale.name
    }
    textFromValue: (value, locale) => Number(value / factor).toLocaleString(locale, "f", 2)
    valueFromText: (text, locale) => {
        // An incomplete edit must never turn a bandwidth limit into zero (unlimited).
        if (!text.trim()) return spin.value
        try {
            const number = Number.fromLocaleString(locale, text)
            if (isFinite(number) && number >= 0 && number <= spin.realTo)
                return Math.round(number * spin.factor)
        } catch (error) {
            return spin.value
        }
        return spin.value
    }
    onValueModified: realValueModified(value / factor)
}
