import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: root
    property bool mobile: false
    readonly property real textScale: Math.max(1, appSettings.font_size / 12)
    readonly property int gutter: width < 600 ? 12 : 20
    implicitWidth: 640
    padding: 0
    background: Rectangle { color: Theme.settingsCanvas }
    Keys.onPressed: event => scroll.handlePageKey(event)

    function visit(link) {
        if (!Qt.openUrlExternally(link)) {
            reader.title = qsTr("Could not open link")
            reader.message = link
            reader.open()
        }
    }

    UkraineMessageDialog { id: personalMessage; settings: appSettings }

    FormScrollView {
        id: scroll
        objectName: "aboutScroll"
        anchors.fill: parent

        ColumnLayout {
            x: root.gutter
            width: Math.max(1, scroll.availableWidth - 2 * root.gutter)
            spacing: 12
            Label {
                Layout.fillWidth: true
                Layout.topMargin: root.gutter
                visible: !root.mobile
                text: qsTr("ABOUT THE PROJECT")
                color: Theme.muted
                font.pixelSize: 11 * root.textScale
                font.letterSpacing: 1.5
                wrapMode: Text.Wrap
            }
            Label {
                Layout.fillWidth: true
                Layout.topMargin: root.mobile ? root.gutter : 0
                text: "Porn Fetch"
                Accessible.role: Accessible.Heading
                color: Theme.ink
                font.pixelSize: (root.mobile ? 26 : 32) * root.textScale
                font.weight: Font.DemiBold
                wrapMode: Text.Wrap
            }
            Label {
                Layout.fillWidth: true
                text: qsTr("Version %1 · By Johannes Habel (EchterAlsFake)").arg(Qt.application.version)
                color: Theme.muted
                wrapMode: Text.Wrap
            }
            Flow {
                Layout.fillWidth: true
                spacing: 8
                AboutButton {
                    visible: !root.mobile
                    text: qsTr("Website")
                    onClicked: root.visit("https://pornfetch.to/")
                }
                AboutButton {
                    visible: !root.mobile
                    text: qsTr("Source code")
                    onClicked: root.visit("https://github.com/EchterAlsFake/Porn_Fetch")
                }
                AboutButton {
                    visible: !root.mobile
                    text: qsTr("Report a problem")
                    onClicked: root.visit("https://github.com/EchterAlsFake/Porn_Fetch/issues")
                }
                AboutButton {
                    text: qsTr("Help translate")
                    onClicked: root.visit(appSettings.translation_help_url)
                }
                AboutButton {
                    objectName: "aboutLicense"
                    text: qsTr("Application license")
                    onClicked: {
                        reader.title = qsTr("Porn Fetch application license")
                        reader.message = applicationLicenseText
                        reader.open()
                    }
                }
                AboutButton {
                    objectName: "aboutNotices"
                    text: qsTr("Third-party notices")
                    onClicked: {
                        reader.title = text
                        reader.message = thirdPartyNoticesText
                        reader.open()
                    }
                }
            }

            CreditCard {
                title: qsTr("People behind Porn Fetch")
                content: qsTr("Created and maintained by **Johannes Habel (EchterAlsFake)**.\n\nSpecial thanks to [Egsagon](https://github.com/Egsagon), whose original PHUB API helped make the early versions possible.")
            }
            CreditCard {
                title: qsTr("Contributors")
                content: qsTr("Thank you for the code, bug reports, ideas and translations contributed to earlier versions.\n\n[Egsagon](https://github.com/Egsagon) · [RSDCFGVHBJNKML](https://github.com/RSDCFGVHBJNKML) · [Joshua-auhsoj](https://github.com/Joshua-auhsoj) · [RonLar1132](https://github.com/RonLar1132) · [xxIndirect](https://github.com/xxIndirect) · [efraxs](https://github.com/efraxs) · [omar-st](https://github.com/omar-st) · [SShattered](https://github.com/SShattered) · [journeym](https://github.com/journeym) · [Joly0](https://github.com/Joly0) · [FatalPuppet](https://github.com/FatalPuppet) · [HeathenSkwerl](https://github.com/HeathenSkwerl)")
            }
            CreditCard {
                title: qsTr("Built with")
                content: AppStrings.components
            }
            CreditCard {
                title: qsTr("Licenses and attribution")
                content: qsTr("Application-owned material uses the **Porn Fetch Source-Available License 1.0**. Earlier GPL copies retain their original rights.\n\nThanks to the authors of the libraries, icons and other assets used by Porn Fetch. Full contributor and asset credits are kept in the repository.")
            }
            Flow {
                Layout.fillWidth: true
                spacing: 8
                AboutButton {
                    text: qsTr("Full credits")
                    onClicked: root.visit("https://github.com/EchterAlsFake/Porn_Fetch/blob/master/docs/CREDITS.md")
                }
                AboutButton {
                    visible: !root.mobile
                    text: qsTr("A personal message from the developer")
                    onClicked: personalMessage.open()
                }
            }
            Label {
                Layout.fillWidth: true
                Layout.bottomMargin: root.gutter
                text: qsTr("Copyright © 2023-2026 Johannes Habel")
                color: Theme.muted
                wrapMode: Text.Wrap
            }
        }
    }

    ScrollableMessageDialog {
        id: reader
        objectName: "aboutReader"
        modal: true
        width: Math.min(720, parent.width - 24)
        height: Math.min(660, parent.height - 24)
        standardButtons: Dialog.Close
        padding: 16
        header: Label {
            text: reader.title
            padding: 16
            bottomPadding: 0
            color: Theme.ink
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
            Accessible.role: Accessible.Heading
        }
        footer: DialogButtonBox { standardButtons: Dialog.Close }
        onClosed: message = ""
    }

    component AboutButton: AppButton {
        id: actionButton
        width: root.mobile ? parent.width : Math.min(parent.width, implicitWidth)
        implicitHeight: Math.max(Theme.carMode ? 64 : 48, contentItem.implicitHeight + topPadding + bottomPadding)
        contentItem: Label {
            text: actionButton.text
            color: Theme.ink
            wrapMode: Text.Wrap
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
        ContrastOutline {
            control: actionButton
            parent: actionButton
            visible: actionButton.visualFocus
            border.color: Theme.accentText(Theme.surface)
        }
    }

    component CreditCard: Rectangle {
        id: card
        objectName: "creditCard"
        property string title
        property string content
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        implicitHeight: body.implicitHeight + 2 * root.gutter
        color: Theme.surface
        border.color: Theme.settingsDivider
        radius: 12
        ColumnLayout {
            id: body
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: root.gutter }
            spacing: 12
            Label {
                Layout.fillWidth: true
                text: card.title
                color: Theme.ink
                font.pixelSize: 19 * root.textScale
                font.weight: Font.DemiBold
                wrapMode: Text.Wrap
            }
            Label {
                Layout.fillWidth: true
                text: card.content
                color: Theme.muted
                linkColor: Theme.accentText(Theme.surface)
                textFormat: Text.MarkdownText
                wrapMode: Text.Wrap
                font.pixelSize: 14 * root.textScale
                lineHeight: 1.3
                onLinkActivated: function(link) { root.visit(link) }
                HoverHandler { cursorShape: parent.hoveredLink ? Qt.PointingHandCursor : Qt.ArrowCursor }
            }
        }
    }
}
