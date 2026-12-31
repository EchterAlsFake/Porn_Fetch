pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    spacing: 10
    required property bool remoteDns
    readonly property bool strict: appSettings.pq_mode === "strict"
    readonly property var providers: appSettings.dns_providers
    readonly property var names: providers.map(p => p.name === "AdGuard (unfiltered)"
                                                     ? qsTr("AdGuard (unfiltered)") : p.name)
    visible: appSettings.service_transport !== "tor_all"
             && (strict || appSettings.require_ech || appSettings.dns_over_https)

    component Resolver: ColumnLayout {
        id: row
        required property bool fallback
        readonly property string url: fallback ? appSettings.fallback_dns : appSettings.dns_server
        readonly property string help: fallback ? AppStrings.fallbackDNSHelp : AppStrings.dnsPrimaryHelp
        readonly property int preset: root.providers.findIndex(provider => url === provider.url)
        readonly property int customIndex: root.providers.length
        property bool editing: false
        Layout.fillWidth: true
        spacing: 4

        function save(address) {
            editing = false
            if (fallback)
                appSettings.fallback_dns = address
            else
                appSettings.dns_server = address
        }

        Label {
            id: label
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            font.weight: Font.DemiBold
            text: row.fallback ? qsTr("Fallback DNS server") : qsTr("Primary DNS server")
        }
        RowLayout {
            Layout.fillWidth: true
            AppComboBox {
                id: picker
                objectName: row.fallback ? "dnsFallbackCombo" : "dnsProviderCombo"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.minimumHeight: 48
                Accessible.name: label.text
                Accessible.description: row.help
                model: root.names.concat([qsTr("Custom")], row.fallback ? [qsTr("Off")] : [])
                currentIndex: row.editing ? row.customIndex : row.preset >= 0 ? row.preset
                              : row.fallback && !row.url ? row.customIndex + 1 : row.customIndex
                onActivated: index => {
                    if (index === row.customIndex) {
                        row.editing = true
                        editor.forceActiveFocus()
                        editor.selectAll()
                    } else {
                        row.save(index < row.customIndex ? root.providers[index].url : "")
                    }
                }
            }
            SettingsHelp {
                helpText: row.help
                Accessible.name: qsTranslate("LibraryExportSettings", "Help: %1").arg(label.text)
            }
        }
        AppTextField {
            id: editor
            objectName: row.fallback ? "dnsFallbackInput" : "dnsPrimaryInput"
            visible: picker.currentIndex === row.customIndex
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Accessible.name: row.fallback ? qsTr("Fallback DNS over HTTPS Server") : qsTr("Primary DNS over HTTPS Server")
            Accessible.description: row.help
            placeholderText: "https://…/dns-query"
            text: row.url
            validator: RegularExpressionValidator { regularExpression: /^https:\/\/\S+$/i }
            color: acceptableInput || !text.length ? Theme.ink : Theme.dark ? "#ff9696" : "#b91c1c"
            onActiveFocusChanged: {
                if (!activeFocus && !acceptableInput) {
                    row.editing = false
                    text = Qt.binding(() => row.url)
                }
            }
            onEditingFinished: {
                if (acceptableInput)
                    row.save(text)
                else
                    row.editing = false
                text = Qt.binding(() => row.url)
            }
        }
    }

    Resolver { fallback: false }
    Resolver { fallback: true; visible: !root.remoteDns }
    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        color: Theme.muted
        text: root.strict
              ? qsTr("Strict requires encrypted DNS. Each DNS server you use must support hybrid key exchange.")
              : qsTr("Your DNS provider can see the names you look up.")
    }
}
