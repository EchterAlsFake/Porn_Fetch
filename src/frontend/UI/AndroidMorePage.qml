import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: root
    signal openPage(int index)
    signal openActivity()
    padding: 12
    background: Rectangle { color: Theme.settingsCanvas }
    Keys.onPressed: event => scroll.handlePageKey(event)

    FormScrollView {
        id: scroll
        objectName: "moreScroll"
        anchors.fill: parent

        ColumnLayout {
            width: scroll.availableWidth
            spacing: 10

            Destination {
                id: creators
                objectName: "moreCreators"
                text: qsTr("Creators")
                icon.source: "qrc:/navigation/creators.svg"
                KeyNavigation.down: activity
                onClicked: root.openPage(7)
            }
            Destination {
                id: activity
                objectName: "moreActivity"
                text: qsTr("Recent activity")
                icon.source: "qrc:/navigation/transfers.svg"
                KeyNavigation.down: about
                onClicked: root.openActivity()
            }
            Destination {
                id: about
                objectName: "moreAbout"
                text: qsTr("About Porn Fetch")
                description: qsTr("Version, licenses and credits")
                icon.source: "qrc:/navigation/about.svg"
                KeyNavigation.down: websites
                onClicked: root.openPage(3)
            }
            Destination {
                id: websites
                objectName: "moreWebsites"
                text: qsTr("Supported websites")
                description: qsTr("Explore websites and supported links")
                icon.source: "qrc:/navigation/network.svg"
                onClicked: root.openPage(4)
            }
        }
    }

    component Destination: ItemDelegate {
        id: entry
        property string description
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        activeFocusOnTab: true
        padding: 14
        implicitHeight: Math.max(Theme.carMode ? 72 : 64, contentItem.implicitHeight + 2 * padding)
        Accessible.description: description
        Keys.onReturnPressed: click()
        Keys.onEnterPressed: click()
        Keys.onSelectPressed: click()
        background: Rectangle {
            radius: 14
            color: entry.down || entry.hovered ? Theme.background : Theme.surface
            border.width: entry.visualFocus ? 3 : 1
            border.color: entry.visualFocus ? Theme.accentText(color) : Theme.settingsDivider
        }
        contentItem: RowLayout {
            spacing: 12
            Image {
                source: entry.icon.source
                sourceSize: Qt.size(28, 28)
                Accessible.ignored: true
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 4
                Label {
                    Layout.fillWidth: true
                    text: entry.text
                    color: Theme.ink
                    font.weight: Font.DemiBold
                    wrapMode: Text.Wrap
                }
                Label {
                    Layout.fillWidth: true
                    visible: text.length > 0
                    text: entry.description
                    color: Theme.muted
                    wrapMode: Text.Wrap
                }
            }
            Label {
                text: "›"
                color: Theme.muted
                font.pixelSize: 26
                Accessible.ignored: true
            }
        }
    }
}
