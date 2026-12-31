import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: root
    // The parent supplies the actual width. Deriving its size hint from the
    // responsive content feeds that width back into StackLayout/Pane sizing.
    implicitWidth: 640
    objectName: "supportedWebsitesPage"
    signal backRequested()
    property bool showBackButton: true
    property bool showHeading: true
    readonly property real textScale: Math.max(1, appSettings.font_size / 12)
    readonly property var websites: backend.matchingWebsites("")
    readonly property var filteredWebsites: {
        const matches = search.text.trim() ? backend.matchingWebsites(search.text) : websites
        return matches.filter(site => (typeFilter.currentIndex !== 1 || site.profiles)
                                   && (typeFilter.currentIndex !== 2 || site.collections))
    }
    padding: width < 600 ? 12 : 24
    background: Rectangle { color: Theme.background }

    function focusInitial() { search.forceActiveFocus(Qt.TabFocusReason) }
    function focusCard(index) {
        const card = cards.itemAt(Math.max(0, Math.min(cards.count - 1, index)))
        if (card) card.forceActiveFocus(Qt.TabFocusReason)
    }
    Connections {
        target: appSettings
        ignoreUnknownSignals: true
        function onAnonymousModeChanged(anonymous) {
            if (anonymous) {
                search.clear()
                typeFilter.currentIndex = 0
            }
        }
    }

    Keys.onPressed: event => scroll.handlePageKey(event)

    // Navigate on release so Android's window-level Back handler cannot act
    // on the same key after focus has already returned to the previous page.
    Keys.onEscapePressed: event => { event.accepted = true }
    Keys.onBackPressed: event => { event.accepted = true }
    Keys.onReleased: event => {
        if (event.key === Qt.Key_Back || event.key === Qt.Key_Escape) {
            event.accepted = true
            root.backRequested()
        }
    }

    FormScrollView {
        id: scroll
        objectName: "websitesScroller"
        anchors.fill: parent

        ColumnLayout {
            width: scroll.availableWidth
            spacing: 12
            RowLayout {
                visible: root.showHeading || root.showBackButton
                Layout.fillWidth: true
                AppButton {
                    id: back
                    visible: root.showBackButton
                    Layout.minimumWidth: 0
                    Layout.minimumHeight: Theme.carMode ? 64 : 48
                    objectName: "websitesBackButton"
                    text: qsTr("Back")
                    Accessible.name: qsTr("Back from supported websites")
                    onClicked: root.backRequested()
                    KeyNavigation.right: search
                    KeyNavigation.down: search
                }
                Label {
                    Layout.fillWidth: true
                    visible: root.showHeading
                    Accessible.role: Accessible.Heading
                    text: qsTr("Supported websites")
                    font.pixelSize: 25 * root.textScale
                    font.bold: true
                    color: Theme.ink
                    wrapMode: Text.Wrap
                }
            }
            Label {
                Layout.fillWidth: true
                visible: root.showHeading
                text: qsTr("Find your website. See which links you can use.")
                color: Theme.muted
                wrapMode: Text.Wrap
            }
            GridLayout {
                Layout.fillWidth: true
                Layout.topMargin: root.showHeading ? 0 : 10
                columns: scroll.availableWidth < Math.max(460, 330 * root.textScale) ? 1 : 2
                uniformCellWidths: true
                columnSpacing: 12
                rowSpacing: 4
                AppTextField {
                    id: search
                    objectName: "websiteSearch"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.minimumHeight: Theme.carMode ? 64 : 48
                    placeholderText: qsTr("Name or domain")
                    Accessible.name: placeholderText
                    selectByMouse: true
                    inputMethodHints: Qt.ImhNoAutoUppercase | Qt.ImhNoPredictiveText
                    KeyNavigation.up: back.visible ? back : null
                    Keys.onDownPressed: typeFilter.forceActiveFocus(Qt.TabFocusReason)
                    onAccepted: root.focusCard(0)
                }
                AppComboBox {
                    id: typeFilter
                    objectName: "websiteTypeFilter"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.minimumHeight: Theme.carMode ? 64 : 48
                    model: [qsTr("All websites"), qsTr("Profiles and channels"), qsTr("Playlists and collections")]
                    Accessible.name: qsTr("Filter by supported link type")
                    contentItem: Label {
                        leftPadding: 10
                        text: typeFilter.displayText
                        color: Theme.ink
                        wrapMode: Text.Wrap
                        verticalAlignment: Text.AlignVCenter
                    }
                    delegate: ItemDelegate {
                        id: option
                        required property int index
                        required property string modelData
                        width: typeFilter.popup.availableWidth
                        highlighted: index === typeFilter.highlightedIndex
                        implicitHeight: Math.max(Theme.carMode ? 64 : 48, contentItem.implicitHeight + topPadding + bottomPadding)
                        contentItem: Label {
                            text: option.modelData
                            wrapMode: Text.Wrap
                            verticalAlignment: Text.AlignVCenter
                        }
                    }
                    Keys.onUpPressed: event => {
                        if (!popup.visible) search.forceActiveFocus(Qt.BacktabFocusReason)
                        else event.accepted = false
                    }
                    Keys.onDownPressed: event => {
                        if (!popup.visible) { root.focusCard(0); event.accepted = true }
                        else event.accepted = false
                    }
                }
            }
            Label {
                Layout.fillWidth: true
                text: (width < 560 || !root.filteredWebsites.length
                       ? qsTr("%1 of %2 websites") : qsTr("%1 of %2 websites · Select a card for link guidance"))
                      .arg(root.filteredWebsites.length).arg(root.websites.length)
                color: Theme.muted
                wrapMode: Text.Wrap
                font.pixelSize: 12 * root.textScale
            }
            Label {
                Layout.fillWidth: true
                visible: root.filteredWebsites.length === 0
                text: typeFilter.currentIndex === 0 ? qsTr("No matching websites. Try another name or domain.")
                      : qsTr("No matching websites. Try another name or choose All websites.")
                color: Theme.ink
                wrapMode: Text.Wrap
                padding: 24
            }
            GridLayout {
                id: grid
                Layout.fillWidth: true
                columns: Math.max(1, Math.min(3, Math.floor(scroll.availableWidth / (290 * root.textScale))))
                columnSpacing: 12
                rowSpacing: 12
                Repeater {
                    id: cards
                    model: root.filteredWebsites
                    delegate: AbstractButton {
                        id: card
                        required property var modelData
                        required property int index
                        objectName: "websiteCard-" + modelData.id
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        Layout.preferredWidth: 1
                        Layout.alignment: Qt.AlignTop
                        implicitHeight: cardContent.implicitHeight + 32
                        padding: 16
                        checkable: true
                        activeFocusOnTab: true
                        Accessible.name: modelData.name + ". " + capabilities.text
                        Accessible.description: [modelData.notice, checked ? modelData.details
                                                  : qsTr("Activate to show supported link guidance")].filter(Boolean).join(" ")
                        Keys.onReturnPressed: toggle()
                        Keys.onEnterPressed: toggle()
                        Keys.onSelectPressed: toggle()
                        Keys.onLeftPressed: root.focusCard(index - 1)
                        Keys.onRightPressed: root.focusCard(index + 1)
                        Keys.onUpPressed: moveVertically(-1)
                        Keys.onDownPressed: moveVertically(1)

                        function moveVertically(direction) {
                            // A remote has no Page Down key. Read the rest of a
                            // tall card before moving focus to the adjacent row.
                            const view = scroll.contentItem
                            const top = mapToItem(view, 0, 0).y
                            const hidden = direction > 0 ? top + height - view.height : -top
                            if (hidden > 1) {
                                view.contentY += direction * Math.min(hidden, view.height * 0.8)
                                return
                            }
                            const next = index + direction * grid.columns
                            if (next < 0) typeFilter.forceActiveFocus(Qt.TabFocusReason)
                            else if (index === cards.count - 1 && direction > 0)
                                view.contentY = Math.max(0, view.contentHeight - view.height)
                            else root.focusCard(next)
                        }
                        background: Rectangle {
                            radius: 16
                            color: card.down ? Theme.background : Theme.surface
                            border.width: card.visualFocus ? 3 : 1
                            border.color: card.visualFocus || card.hovered || card.checked ? Theme.accent : Theme.outline
                        }
                        contentItem: ColumnLayout {
                            id: cardContent
                            spacing: 10
                            RowLayout {
                                Layout.fillWidth: true
                                Rectangle {
                                    Layout.preferredWidth: 42
                                    Layout.preferredHeight: 42
                                    radius: 12
                                    color: Theme.accent
                                    Label {
                                        anchors.centerIn: parent
                                        text: card.modelData.name.substring(0, 1)
                                        font.pixelSize: 21 * root.textScale
                                        font.bold: true
                                        color: Theme.selectionInk
                                    }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 2
                                    Label {
                                        Layout.fillWidth: true
                                        text: card.modelData.name
                                        color: Theme.ink
                                        font.pixelSize: 18 * root.textScale
                                        font.bold: true
                                        wrapMode: Text.Wrap
                                    }
                                    Label {
                                        Layout.fillWidth: true
                                        text: card.modelData.domain
                                        color: Theme.muted
                                        font.pixelSize: 12 * root.textScale
                                        wrapMode: Text.WrapAnywhere
                                    }
                                }
                                Label {
                                    text: card.checked ? "−" : "+"
                                    color: Theme.accentText(Theme.surface)
                                    font.pixelSize: 22 * root.textScale
                                }
                            }
                            Label {
                                id: capabilities
                                Layout.fillWidth: true
                                text: [qsTr("Videos"), card.modelData.profiles ? qsTr("Profiles / channels") : "",
                                       card.modelData.collections ? qsTr("Playlists / collections") : ""].filter(Boolean).join(" · ")
                                color: Theme.ink
                                font.pixelSize: 13 * root.textScale
                                wrapMode: Text.Wrap
                            }
                            Label {
                                Layout.fillWidth: true
                                visible: text.length > 0
                                text: card.modelData.notice
                                textFormat: Text.PlainText
                                color: Theme.accentText(Theme.surface)
                                font.pixelSize: 14 * root.textScale
                                wrapMode: Text.Wrap
                            }
                            Label {
                                Layout.fillWidth: true
                                visible: card.checked
                                text: card.modelData.details
                                textFormat: Text.PlainText
                                color: Theme.muted
                                font.pixelSize: 13 * root.textScale
                                wrapMode: Text.Wrap
                            }
                        }
                    }
                }
            }
            Label {
                Layout.fillWidth: true
                text: qsTr("Paste a video, profile or collection link in Queue. Website homepages and keyword searches are not supported.")
                color: Theme.muted
                wrapMode: Text.Wrap
                font.pixelSize: 13 * root.textScale
                topPadding: 8
                bottomPadding: 16
            }
        }
    }
}
