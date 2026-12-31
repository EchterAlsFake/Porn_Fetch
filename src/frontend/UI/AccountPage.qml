import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: root
    required property var backendController
    property bool compact: Qt.platform.os === "android" || (typeof androidLayout !== "undefined" && androidLayout)
    readonly property real scale: Math.max(1, font.pointSize / 12)
    readonly property bool narrow: availableWidth < 650 * scale
    readonly property var providers: backendController.accountProviders || []
    readonly property var states: backendController.accountStates || ({})
    property string selectedKey: ""
    readonly property var accountProvider: providers.find(p => p.key === selectedKey) || ({})
    readonly property string selectedProvider: accountProvider.name || ""
    property bool showDetail: false
    property var membership: ({})
    readonly property string query: search.text.trim().toLocaleLowerCase()
    readonly property bool hiddenSelection: selectedKey !== "" && !matches(accountProvider)
    readonly property bool hasResults: providers.some(p => matches(p))
    padding: compact ? 12 : 20
    background: Rectangle { radius: 10; color: Theme.settingsCanvas }

    property alias accountPanel: detail
    function focusSearch() {
        if (narrow) showDetail = false
        search.forceActiveFocus(Qt.ShortcutFocusReason)
        search.selectAll()
    }
    function openSelected() {
        if (!selectedKey) return
        selectProvider(selectedKey)
        if (!narrow) detail.focusFirst()
    }

    function matches(p) { return !query || (p.name || "").toLocaleLowerCase().includes(query) }
    function status(key) {
        const s = states[key] || {}
        switch (s.phase) {
        case "locked": return qsTr("Session locked")
        case "saving": return qsTr("Protecting session")
        case "removing": return qsTr("Removing session")
        case "unlocking": return qsTr("Unlocking session")
        case "connected": return qsTr("Connected")
        case "authenticating": return qsTr("Signing in")
        case "checking": return qsTr("Checking connection")
        case "pending": return qsTr("Verification pending")
        case "expired": return qsTr("Session expired")
        case "unknown": return qsTr("Connection unverified")
        default: return qsTr("Not connected")
        }
    }
    function statusIcon(phase) {
        switch (phase) {
        case "connected": return "qrc:/images/graphics/accounts/connected.svg"
        case "pending": case "authenticating": case "checking": case "saving": case "unlocking": case "removing": return "qrc:/images/graphics/accounts/clock.svg"
        case "locked": return "qrc:/images/graphics/settings/shield.svg"
        case "expired": case "unknown": return "qrc:/images/graphics/accounts/attention.svg"
        default: return ""
        }
    }
    function statusColor(phase) {
        if (phase === "connected" && !Theme.highContrast) return Theme.dark ? "#72dba5" : "#166540"
        return Theme.muted
    }
    function regroup() {
        // Keep rows anchored while the pointer or keyboard is using the list.
        if (listHover.hovered || listScroll.activeFocus) return
        let groups = {}
        for (const p of providers) groups[p.key] = Boolean(states[p.key]?.configured)
        if (providers.every(p => groups[p.key] === membership[p.key])) return
        const flick = listScroll.contentItem
        const top = flick.contentY
        const anchor = providerRows.visibleChildren.find(row => row.providerKey
                             && row.y + row.height > top && row.y < top + flick.height)
        const key = anchor?.providerKey
        const offset = anchor ? top - anchor.y : 0
        membership = groups
        if (key && top > 0) Qt.callLater(() => {
            const row = providerRows.visibleChildren.find(r => r.providerKey === key)
            if (row) flick.contentY = Math.max(0, Math.min(row.y + offset, flick.contentHeight - flick.height))
        })
    }
    function selectProvider(key) {
        selectedKey = key
        backendController.select_account_provider(key)
        showDetail = true
        if (narrow) Qt.callLater(detail.focusFirst)
    }
    function restoreProvider(key) {
        if (!key) { if (narrow && showDetail) backToList(); return }
        if (providers.some(p => p.key === key)) selectProvider(key)
    }
    function backToList() {
        showDetail = false
        Qt.callLater(() => {
            if (!visible || !narrow || showDetail) return
            for (const button of providerRows.visibleChildren) {
                if (button.providerKey === selectedKey) { button.forceActiveFocus(); return }
            }
            search.forceActiveFocus()
        })
    }
    // Prompt once per visit. A cancellation or a manual lock must not reopen the OS prompt.
    function presentSavedSession() {
        if (!visible) return
        const locked = providers.filter(p => states[p.key]?.phase === "locked")
        if (!locked.length) return
        selectedKey = (locked.find(p => p.key === selectedKey) || locked[0]).key
        showDetail = true
        detail.presentUnlock()
    }
    onVisibleChanged: if (visible) Qt.callLater(presentSavedSession)
    onStatesChanged: Qt.callLater(regroup)
    Component.onCompleted: {
        regroup()
        Qt.callLater(presentSavedSession)
        const previous = backendController.lastAccountProvider
        selectedKey = (providers.find(p => p.key === previous)
                       || providers.find(p => states[p.key]?.configured))?.key || ""
    }

    component Heading: Label {
        Layout.fillWidth: true
        color: Theme.ink
        font.bold: true
        wrapMode: Text.Wrap
    }

    component ProviderRow: SettingsDestination {
        required property var modelData
        property string providerKey: modelData.key || ""
        text: modelData.name || ""
        readonly property string phase: root.states[providerKey]?.phase || ""
        detail: root.status(providerKey)
        detailIcon: root.statusIcon(phase)
        detailIconColor: root.statusColor(phase)
        icon.source: modelData.icon || ""
        initials: modelData.icon || !text ? "" : (text.match(/[A-Z0-9]/g) || [text.charAt(0)]).slice(0, 2).join("")
        highlighted: root.selectedKey === providerKey
        showArrow: root.narrow
        objectName: "accountProvider-" + providerKey
        onActiveFocusChanged: if (activeFocus) {
            const flick = listScroll.contentItem
            if (y < flick.contentY) flick.contentY = y
            else if (y + height > flick.contentY + flick.height) flick.contentY = y + height - flick.height
        }
        onClicked: root.selectProvider(providerKey)
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 12
        GridLayout {
            Layout.fillWidth: true
            columnSpacing: 0
            columns: back.visible && riskButton.visible
                     && back.implicitWidth + riskButton.implicitWidth + columnSpacing > root.availableWidth ? 1 : 2
            Heading {
                visible: !back.visible
                text: qsTr("Accounts"); font.pixelSize: Math.round(26 * root.scale)
            }
            Item {
                visible: root.narrow && root.showDetail
                Layout.fillWidth: true
                implicitWidth: back.implicitWidth
                implicitHeight: back.implicitHeight
                AppButton {
                    id: back
                    objectName: "accountBack"
                    flat: true; text: qsTr("Back to providers")
                    onClicked: root.backToList()
                }
            }
            AppButton {
                id: riskButton
                Layout.alignment: Qt.AlignRight
                visible: !riskNotice.visible
                text: qsTr("Account ban risk")
                onClicked: riskNotice.expanded = true
            }
        }
        Label {
            visible: !back.visible && root.availableHeight > 440 * root.scale
            text: qsTr("Connect your accounts to load videos and images from your lists.")
            Layout.fillWidth: true; color: Theme.muted; wrapMode: Text.Wrap
        }
        AccountNotice {
            Layout.fillWidth: true
            Layout.maximumHeight: Math.max(80, root.availableHeight * 0.45)
            id: riskNotice
            property bool expanded: false
            visible: expanded || !appSettings.account_notice_seen
            onDismissed: {
                expanded = false
                appSettings.dismiss_account_notice()
                if (root.narrow && root.showDetail) detail.focusFirst()
                else search.forceActiveFocus(Qt.TabFocusReason)
            }
        }
        RowLayout {
            Layout.fillWidth: true; Layout.fillHeight: true
            spacing: root.narrow ? 0 : 20
            ColumnLayout {
                Layout.fillWidth: root.narrow
                Layout.preferredWidth: root.narrow ? -1 : 235 * root.scale
                Layout.fillHeight: true
                visible: !root.narrow || !root.showDetail
                spacing: 6
                AppTextField {
                    id: search
                    objectName: "accountSearch"
                    Layout.fillWidth: true
                    placeholderText: qsTr("Search providers")
                    Accessible.name: placeholderText
                    selectByMouse: true
                }
                SmoothScrollView {
                    id: listScroll
                    Layout.fillWidth: true; Layout.fillHeight: true
                    clip: true; contentWidth: availableWidth; contentHeight: providerRows.implicitHeight
                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                    ScrollBar.vertical.policy: contentHeight > availableHeight ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff
                    onActiveFocusChanged: if (!activeFocus) Qt.callLater(root.regroup)
                    HoverHandler { id: listHover; onHoveredChanged: if (!hovered) Qt.callLater(root.regroup) }
                    ColumnLayout {
                        id: providerRows
                        width: listScroll.availableWidth
                        spacing: 3
                        Heading { visible: root.hiddenSelection; text: qsTr("Selected provider") }
                        ProviderRow { modelData: root.accountProvider; visible: root.hiddenSelection }
                        Label {
                            Layout.fillWidth: true; Layout.topMargin: 8
                            visible: !root.hasResults
                            text: qsTr("No providers found."); color: Theme.muted; wrapMode: Text.Wrap
                        }
                        Heading {
                            Layout.topMargin: 10; text: qsTr("My accounts")
                            visible: root.providers.some(p => root.matches(p) && root.membership[p.key])
                        }
                        Repeater {
                            model: root.providers
                            ProviderRow { visible: root.matches(modelData) && Boolean(root.membership[providerKey]) }
                        }
                        Heading {
                            Layout.topMargin: 10; text: qsTr("More providers")
                            visible: root.providers.some(p => root.matches(p) && !root.membership[p.key])
                        }
                        Repeater {
                            model: root.providers
                            ProviderRow { visible: root.matches(modelData) && !root.membership[providerKey] }
                        }
                    }
                }
            }
            Rectangle {
                visible: !root.narrow; Layout.fillHeight: true
                implicitWidth: 1; color: Theme.settingsDivider
            }
            ColumnLayout {
                visible: !root.narrow || root.showDetail
                Layout.fillWidth: true; Layout.fillHeight: true
                Layout.minimumWidth: 0
                Label {
                    visible: !root.selectedKey
                    Layout.fillWidth: true; Layout.fillHeight: true
                    verticalAlignment: Text.AlignVCenter; horizontalAlignment: Text.AlignHCenter
                    text: qsTr("Choose a provider to manage your account.")
                    color: Theme.muted; wrapMode: Text.Wrap
                }
                AccountDetail {
                    id: detail
                    visible: Boolean(root.selectedKey)
                    Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumWidth: 0
                    page: root
                }
            }
        }
    }
}
