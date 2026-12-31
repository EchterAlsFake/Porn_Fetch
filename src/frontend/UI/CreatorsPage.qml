import QtQuick
import QtQuick.Window
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: root
    property bool showBackButton: true
    readonly property real fontScale: typeof appSettings !== "undefined" && appSettings ? Math.max(1, appSettings.font_size / 12) : 1
    objectName: "creatorsPage"
    padding: width < 600 ? 12 : 24
    background: Rectangle { color: Theme.background }
    property alias addActionButton: addButton
    property alias scanActionButton: scanButton
    property alias recentActionButton: historyButton
    property alias retryActionButton: retryButton
    property alias settingsActionButton: sourceSettings
    property alias previewModel: mockData
    property var dataSource: typeof creatorBridge !== "undefined" ? liveData : mockData
    CreatorController { id: liveData; bridge: typeof creatorBridge !== "undefined" ? creatorBridge : null }
    readonly property var importAccounts: {
        if (!visible || detailOpen || dataSource.isPreview || typeof backend === "undefined" || !backend) return []
        const states = backend.accountStates || {}
        return (backend.accountProviders || []).filter(p => p.creatorImport && states[p.key]?.phase === "connected")
    }
    property string selectedId: ""
    property int sourceFilter: 0
    property int videoFilter: 0
    property int videoPage: 0
    property string pendingFocusName: ""
    property bool historyOpen: false
    property bool availabilityDetailsOpen: false
    property bool waitingForAvailabilityFocus: false
    readonly property color successTone: Theme.highContrast ? Theme.ink : Theme.dark ? "#8cdeb5" : "#16633f"
    readonly property color infoTone: Theme.highContrast ? Theme.ink : Theme.dark ? "#a9ceff" : "#254c98"
    readonly property color waitingTone: Theme.highContrast ? Theme.ink : Theme.dark ? "#f1cb88" : "#815000"
    readonly property color newTone: Theme.highContrast ? Theme.ink : Theme.dark ? "#d6b7ff" : "#6736a1"
    function qualityText(value) {
        if (value === "best") return qsTr("Best available")
        if (value === "half") return qsTr("Middle quality")
        if (value === "worst") return qsTr("Lowest quality")
        return /^\d+$/.test(value) ? value + "p" : value
    }
    component FlowButton: CreatorButton {
        width: Math.min(implicitWidth, parent.width)
    }
    component RefreshFailure: ColumnLayout {
        Layout.fillWidth: true
        visible: root.dataSource.viewState === "error"
        Label {
            Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.ink
            text: qsTr("The library could not be refreshed. Try again.")
            Accessible.role: Accessible.AlertMessage
        }
        CreatorButton {
            objectName: "creatorRetryView"
            text: qsTr("Try again")
            onClicked: {
                root.requestVideoPage()
                if (root.detailOpen) videoStatusFilter.forceActiveFocus(Qt.TabFocusReason)
                else root.focusInitial()
            }
        }
    }
    component DetailTile: Rectangle {
        property string caption
        property string value
        property string note: ""
        property color tone: Theme.ink
        property string valueName: ""
        Layout.fillWidth: true; Layout.fillHeight: true
        implicitHeight: tileContent.implicitHeight + 28
        radius: 9; color: Theme.surface
        border.width: 1; border.color: Qt.rgba(Theme.outline.r, Theme.outline.g, Theme.outline.b, Theme.highContrast ? 1 : 0.5)
        ColumnLayout {
            id: tileContent
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 14
            spacing: 6
            Label { Layout.fillWidth: true; text: caption; color: Theme.muted; font.pixelSize: 12 * root.fontScale; wrapMode: Text.WordWrap }
            Label { objectName: valueName; Layout.fillWidth: true; text: value; textFormat: Text.PlainText; color: tone; font.pixelSize: 15 * root.fontScale; font.bold: true; wrapMode: Text.WrapAnywhere }
            Label { Layout.fillWidth: true; visible: note.length > 0; text: note; color: Theme.muted; font.pixelSize: 12 * root.fontScale; wrapMode: Text.WordWrap }
        }
    }
    function scanProgressText(discovered, pages) {
        //: Number of video links found during a creator scan, including links already in the library.
        const videos = qsTr("%n video(s) found", "", discovered || 0)
        //: Number of source listing pages reached by the same scan.
        const reached = pages > 0 ? qsTr("%n page(s) reached", "", pages) : ""
        //: %1 and %2 are the complete video count and page count above.
        return reached ? qsTr("%1 · %2").arg(videos).arg(reached) : videos
    }

    signal websitesRequested()
    readonly property int eligible: (selectedCounts.newCount || 0) + (selectedCounts.paused || 0) + (selectedCounts.failed || 0)
    function publishedText(value) {
        // Older libraries include relative strings calculated from missing timestamps.
        if (!value || !/^\d{4}-\d\d-\d\d/.test(value)) return qsTr("Date unavailable")
        const date = new Date(String(value).slice(0, 10) + "T12:00:00")
        return isNaN(date.getTime()) || date.getFullYear() <= 1970 ? qsTr("Date unavailable")
            : qsTr("Published %1").arg(date.toLocaleDateString(Qt.locale(), Locale.ShortFormat))
    }
    function dateText(value) {
        if (!value) return qsTr("Not yet")
        var date = new Date(String(value).replace(/^(\d{4}-\d\d-\d\d) /, "$1T"))
        return isNaN(date.getTime()) ? value : date.toLocaleString(Qt.locale(), Locale.ShortFormat)
    }
    readonly property bool compact: width < 760 * fontScale
    readonly property bool narrow: scroll.availableWidth < 370 * fontScale
    readonly property bool canChange: dataSource.available && !dataSource.transferBusy
    readonly property bool canEdit: canChange && !dataSource.saving
    readonly property bool storageSupported: dataSource.isPreview || storageDialog.supported
    readonly property bool privateMode: typeof appSettings !== "undefined" && appSettings && appSettings.anonymous_mode === true
    readonly property var selectedSource: { var all = dataSource.sources; return dataSource.source(selectedId) }
    readonly property var selectedCounts: dataSource.counts(selectedSource)
    readonly property int downloadTotal: Math.max(0, selectedCounts.total - selectedCounts.ignored)
    readonly property bool detailOpen: selectedSource !== null
    readonly property var visibleSources: dataSource.sources.filter(function(s) {
        if (sourceFilter === 1) return dataSource.counts(s).newCount > 0
        if (sourceFilter === 2) return ["incomplete", "stopped"].indexOf(s.scan) >= 0 || dataSource.counts(s).failed > 0
        if (sourceFilter === 3) return s.automatic
        return true
    })
    readonly property var filteredVideos: !dataSource.isPreview ? dataSource.videos : selectedSource ? selectedSource.videos.filter(function(v) {
        return videoFilter === 0 || v.status === ["", "new", "pending", "downloading", "paused", "completed", "failed", "ignored"][videoFilter]
    }) : []
    readonly property int pageSize: dataSource.videoPageSize
    readonly property int pageCount: Math.max(1, Math.ceil((dataSource.isPreview ? filteredVideos.length : dataSource.videoTotal) / pageSize))
    readonly property var pageVideos: !dataSource.isPreview ? dataSource.videos : filteredVideos.slice(videoPage * pageSize, (videoPage + 1) * pageSize)
    function requestVideoPage() { if (!dataSource.isPreview) dataSource.select(selectedId, videoFilter, videoPage) }
    onSelectedIdChanged: {
        historyOpen = false
        if (videoFilter !== 0) videoFilter = 0
        else if (videoPage !== 0) videoPage = 0
        else requestVideoPage()
    }
    onVideoFilterChanged: {
        if (videoPage !== 0) videoPage = 0
        else requestVideoPage()
    }
    onVideoPageChanged: requestVideoPage()
    onPageCountChanged: videoPage = Math.min(videoPage, pageCount - 1)
    function focusInitial() {
        if (!visible || subscriptionDialog.visible || removeDialog.visible || storageDialog.visible) return
        if (detailOpen) (showBackButton ? backButton : videoStatusFilter).forceActiveFocus(Qt.TabFocusReason)
        else if (root.dataSource.available) (addButton.enabled ? addButton : sourceStatusFilter).forceActiveFocus(Qt.TabFocusReason)
        else if (root.dataSource.availability === "unavailable") availabilityCheckButton.forceActiveFocus(Qt.TabFocusReason)
        else {
            waitingForAvailabilityFocus = root.dataSource.availability === "checking"
            availabilityHeading.forceActiveFocus(Qt.TabFocusReason)
        }
    }
    function openSource(id) {
        selectedId = id
        scroll.contentItem.contentY = 0
        Qt.callLater(focusInitial)
    }
    function restoreSource(id) {
        if (selectedId === id) return
        if (id && dataSource.source(id)) openSource(id)
        else goBack()
    }
    function goBack() {
        if (!detailOpen) return false
        var previousId = selectedId
        selectedId = ""; scroll.contentItem.contentY = 0
        Qt.callLater(function() {
            if (!root.visible || root.detailOpen) return
            var card = root.findControl(root, "creatorSource-" + previousId)
            if (card && card.visible) card.forceActiveFocus(Qt.TabFocusReason)
            else root.focusInitial()
        })
        return true
    }
    // Retain native text editing and ComboBox navigation; handle unconsumed D-pad keys.
    Keys.priority: Keys.AfterItem
    Keys.onPressed: function(event) {
        if (event.key === Qt.Key_Escape || event.key === Qt.Key_Back) { event.accepted = detailOpen; return }
        if ([Qt.Key_Down, Qt.Key_Up, Qt.Key_Left, Qt.Key_Right].indexOf(event.key) >= 0) {
            var current = root.Window.window.activeFocusItem
            if (!current) return
            var next = current.nextItemInFocusChain((event.key === Qt.Key_Down || event.key === Qt.Key_Right))
            var guard = 0
            while (next && (!next.activeFocusOnTab || !next.visible || !next.enabled) && guard++ < 300) next = next.nextItemInFocusChain((event.key === Qt.Key_Down || event.key === Qt.Key_Right))
            if (next) { next.forceActiveFocus(Qt.TabFocusReason); event.accepted = true }
        }
    }
    Keys.onReleased: function(event) {
        if (event.key === Qt.Key_Escape || event.key === Qt.Key_Back) event.accepted = goBack()
    }
    function findControl(item, name) {
        if (item.objectName === name) return item
        for (var i = 0; i < item.children.length; ++i) {
            var found = findControl(item.children[i], name)
            if (found) return found
        }
        return null
    }
    Connections {
        target: root.dataSource
        function onAvailabilityChanged() {
            if (!root.visible || !root.waitingForAvailabilityFocus) return
            Qt.callLater(function() {
                root.focusInitial()
                if (root.dataSource.availability !== "checking") root.waitingForAvailabilityFocus = false
            })
        }
        function onAboutToChange() {
            var item = scroll.activeFocus && root.Window.window ? root.Window.window.activeFocusItem : null
            root.pendingFocusName = item && item.objectName ? item.objectName : ""
        }
        function onSourcesChanged() {
            var name = root.pendingFocusName
            root.pendingFocusName = ""
            if (!name) return
            Qt.callLater(function() {
                if (!root.visible || !root.Window.window || subscriptionDialog.visible || removeDialog.visible || storageDialog.visible) return
                var current = root.Window.window.activeFocusItem
                if (current && current !== scroll && current.objectName && current.objectName !== name) return
                var item = root.findControl(root, name)
                if (!item || !item.visible) {
                    if (name.startsWith("creatorVideoAction-"))
                        item = root.findControl(root, name.replace("creatorVideoAction-", "creatorIgnore-"))
                    else if (name.startsWith("creatorIgnore-"))
                        item = root.findControl(root, name.replace("creatorIgnore-", "creatorVideoAction-"))
                }
                if (item && item.visible && item.enabled) item.forceActiveFocus(Qt.TabFocusReason)
                else if (name === "creatorDownloadButton" || name.startsWith("creatorVideoAction-") || name.startsWith("creatorIgnore-"))
                    videoStatusFilter.forceActiveFocus(Qt.TabFocusReason)
            })
        }
    }
    CreatorPreviewModel { id: mockData; active: root.visible && root.dataSource.isPreview }
    CreatorSubscriptionDialog {
        id: subscriptionDialog
        preview: root.dataSource
        onWebsitesRequested: root.websitesRequested()
        onBackgroundSaveFailed: saveNotice.visible = true
        onOpened: saveNotice.visible = false
    }
    LibraryStorageDialog { id: storageDialog }
    Dialog {
        id: removeDialog
        objectName: "creatorRemoveDialog"
        property string sourceId: ""
        property var returnFocusItem
        parent: Overlay.overlay; anchors.centerIn: parent
        width: Math.min(440, parent ? parent.width - 24 : 440)
        height: Math.min(260, parent ? parent.height - 24 : 260)
        enter: Transition {}
        exit: Transition {}
        modal: true; focus: true; title: qsTr("Remove subscription?")
        background: Rectangle { color: Theme.surface; radius: 12; border.width: 1; border.color: Theme.outline }
        Overlay.modal: Rectangle { color: "#99000000" }
        standardButtons: Dialog.Cancel | Dialog.Ok
        onOpened: {
            standardButton(Dialog.Ok).text = qsTr("Remove subscription")
            standardButton(Dialog.Cancel).forceActiveFocus(Qt.TabFocusReason)
        }
        contentItem: Label { text: qsTr("This removes the subscription from your library. Downloaded files and history are kept."); wrapMode: Text.WordWrap; color: Theme.ink }
        onAccepted: {
            if (!root.canEdit || !sourceId || root.selectedId !== sourceId || !root.detailOpen) return
            root.goBack()
            root.dataSource.remove(sourceId)
        }
        onRejected: if (returnFocusItem && returnFocusItem.visible) returnFocusItem.forceActiveFocus()
    }

    FormScrollView {
        id: scroll
        objectName: "creatorLibraryScroll"
        anchors.fill: parent
        contentHeight: libraryContent.implicitHeight
        ColumnLayout {
            id: libraryContent
            width: scroll.availableWidth
            spacing: 20
            ColumnLayout {
                visible: !root.detailOpen
                Layout.fillWidth: true; spacing: 12
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 5
                    Label { text: qsTr("Your creator library"); color: Theme.ink; font.pixelSize: (root.compact ? 26 : 32) * root.fontScale; font.weight: Font.DemiBold; Layout.fillWidth: true; wrapMode: Text.WordWrap }
                    Label { text: qsTr("Follow once. Keep your collection up to date."); color: Theme.muted; Layout.fillWidth: true; wrapMode: Text.WordWrap }
                }
                Flow {
                    id: libraryActions
                    objectName: "creatorLibraryActions"
                    Layout.fillWidth: true; spacing: 8
                    readonly property bool stacked: width < 500 * root.fontScale
                    readonly property real secondaryWidth: width < 270 * root.fontScale ? width : Math.floor((width - spacing) / 2)
                    CreatorButton {
                        id: addButton
                        objectName: "creatorAddButton"
                        width: libraryActions.stacked ? libraryActions.width : implicitWidth
                        enabled: root.canEdit
                        text: qsTr("+ Add subscription")
                        highlighted: true
                        onClicked: subscriptionDialog.present("", this)
                    }
                    CreatorButton {
                        objectName: "creatorImportButton"
                        visible: root.storageSupported
                        width: libraryActions.stacked ? libraryActions.secondaryWidth : implicitWidth
                        text: qsTr("Import library"); enabled: root.canEdit
                        onClicked: storageDialog.presentMigration("import", this)
                    }
                    CreatorButton {
                        objectName: "creatorExportButton"
                        visible: root.storageSupported
                        width: libraryActions.stacked ? libraryActions.secondaryWidth : implicitWidth
                        text: qsTr("Export library"); enabled: root.canEdit
                        onClicked: storageDialog.presentMigration("export", this)
                    }
                }
            }
            ColumnLayout {
                visible: root.dataSource.available && root.importAccounts.length > 0 && !root.detailOpen
                Layout.fillWidth: true
                spacing: 4
                Label {
                    text: qsTr("Follow creators from your accounts")
                    color: Theme.ink; font.bold: true; wrapMode: Text.Wrap; Layout.fillWidth: true
                }
                Repeater {
                    model: root.importAccounts
                    CreatorAccountImport {
                        required property var modelData
                        provider: modelData
                        library: liveData.bridge
                        Layout.fillWidth: true
                    }
                }
            }
            Rectangle {
                visible: root.dataSource.isPreview
                Layout.fillWidth: true; implicitHeight: previewNotice.implicitHeight + 24; radius: 8
                color: Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, Theme.highContrast ? 0 : 0.08)
                border.color: Theme.highContrast ? Theme.ink : Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.35); border.width: 1
                Label { id: previewNotice; anchors.fill: parent; anchors.margins: 12; text: qsTr("INTERACTIVE PREVIEW  ·  Sample subscriptions and videos. Changes reset when the app closes; scans and downloads are simulated."); color: Theme.muted; wrapMode: Text.WordWrap; font.pixelSize: 12 * root.fontScale }
            }

            Label {
                id: saveNotice
                Layout.fillWidth: true; visible: false; wrapMode: Text.Wrap
                text: qsTr("The subscription could not be saved. Open the form and try again.")
                color: Theme.ink; Accessible.role: Accessible.AlertMessage
            }
            Label { Layout.fillWidth: true; visible: dataSource.message.length > 0; text: root.privateMode ? qsTr("Library message hidden in anonymous mode.") : dataSource.message; textFormat: Text.PlainText; color: Theme.ink; wrapMode: Text.Wrap; Accessible.role: Accessible.AlertMessage }
            Rectangle {
                objectName: "creatorAvailabilityNotice"
                visible: root.dataSource.availability !== "ready"
                Layout.fillWidth: true; implicitHeight: availabilityContent.implicitHeight + 32
                radius: 10; color: Theme.surface; border.width: 1; border.color: Theme.accent
                ColumnLayout {
                    id: availabilityContent
                    anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 16
                    spacing: 12
                    Label {
                        id: availabilityHeading
                        objectName: "creatorAvailabilityTitle"; Layout.fillWidth: true
                        text: root.dataSource.availability === "checking" ? qsTr("Checking PocketBase…") : root.dataSource.availability === "unsupported" ? qsTr("Creator storage is not supported yet") : qsTr("PocketBase is unavailable")
                        color: Theme.ink; font.bold: true; font.pixelSize: 18 * root.fontScale; wrapMode: Text.WordWrap
                        Accessible.role: Accessible.AlertMessage
                    }
                    Label {
                        Layout.fillWidth: true; color: Theme.muted; wrapMode: Text.WordWrap
                        text: root.dataSource.availability === "checking" ? qsTr("Checking the local database before you add a subscription. This may take a moment.") : qsTr("Creator subscriptions need PocketBase. Follow these steps before adding a source.")
                    }
                    TextArea {
                        visible: root.dataSource.availability !== "checking"
                        Layout.fillWidth: true; text: root.dataSource.availabilityHelp
                        readOnly: true; selectByMouse: true; activeFocusOnTab: visible
                        textFormat: TextEdit.PlainText; renderType: Text.NativeRendering
                        wrapMode: TextEdit.Wrap; color: Theme.ink; padding: 0
                        font.pixelSize: 13 * root.fontScale
                        background: Rectangle { color: "transparent"; border.width: parent.activeFocus ? 2 : 0; border.color: Theme.accent; radius: 4 }
                        Accessible.name: qsTr("PocketBase setup instructions")
                    }
                    Flow {
                        visible: root.dataSource.availability === "unavailable"
                        Layout.fillWidth: true; spacing: 8
                        FlowButton { visible: root.dataSource.canManageComponents; text: qsTr("Manage components"); onClicked: root.dataSource.manageComponents() }
                        FlowButton { id: availabilityCheckButton; objectName: "creatorCheckAvailabilityButton"; text: qsTr("Check again"); highlighted: true; onClicked: { root.waitingForAvailabilityFocus = true; root.availabilityDetailsOpen = false; root.dataSource.checkAvailability() } }
                        FlowButton { visible: !root.privateMode && root.dataSource.availabilityError.length > 0; text: root.availabilityDetailsOpen ? qsTr("Hide error details") : qsTr("Show error details"); flat: true; onClicked: root.availabilityDetailsOpen = !root.availabilityDetailsOpen }
                    }
                    TextArea {
                        visible: !root.privateMode && root.availabilityDetailsOpen && root.dataSource.availability === "unavailable"
                        Layout.fillWidth: true; text: visible ? root.dataSource.availabilityError : ""
                        readOnly: true; selectByMouse: true; activeFocusOnTab: visible
                        textFormat: TextEdit.PlainText; renderType: Text.NativeRendering
                        wrapMode: TextEdit.Wrap; color: Theme.muted; padding: 4
                        background: Rectangle { color: Theme.background; border.width: parent.activeFocus ? 2 : 0; border.color: Theme.accent; radius: 4 }
                        Accessible.name: qsTr("PocketBase error details")
                    }
                }
            }

            RefreshFailure { visible: !root.detailOpen && root.dataSource.viewState === "error" }
            // Overview
            GridLayout {
                visible: root.dataSource.available && !root.detailOpen; Layout.fillWidth: true; columns: root.compact ? 2 : 4; columnSpacing: 12; rowSpacing: 12
                Repeater {
                    model: [{label: qsTr("Subscriptions"), value: dataSource.sources.length}, {label: qsTr("Newly discovered"), value: dataSource.total("newCount")}, {label: qsTr("Downloaded"), value: dataSource.total("completed")}, {label: qsTr("Needs attention"), value: dataSource.total("failed")}]
                    delegate: Rectangle {
                        required property var modelData
                        Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredWidth: 1
                        implicitHeight: Math.max(96, metric.implicitHeight + 32)
                        radius: 10; color: Theme.surface
                        border.width: 1; border.color: Qt.rgba(Theme.outline.r, Theme.outline.g, Theme.outline.b, Theme.highContrast ? 1 : 0.3)
                        ColumnLayout { id: metric; anchors.fill: parent; anchors.margins: 16; spacing: 4
                            Label { text: modelData.value; font.pixelSize: 28 * root.fontScale; font.weight: Font.DemiBold; color: Theme.ink }
                            Label { text: modelData.label; color: Theme.muted; font.pixelSize: 12 * root.fontScale; Layout.fillWidth: true; wrapMode: Text.Wrap }
                        }
                    }
                }
            }
            GridLayout {
                columns: root.narrow ? 1 : 2
                visible: root.dataSource.available && !root.detailOpen; Layout.fillWidth: true
                Label { text: qsTr("Subscriptions"); font.pixelSize: 20 * root.fontScale; font.bold: true; color: Theme.ink; Layout.fillWidth: true }
                AppComboBox { id: sourceStatusFilter; objectName: "creatorSourceFilter"; currentIndex: root.sourceFilter; Layout.fillWidth: root.narrow; Layout.preferredWidth: root.compact ? 180 : 210; model: [qsTr("All sources"), qsTr("With new videos"), qsTr("Needs attention"), qsTr("Auto-download on")]; Accessible.name: qsTr("Filter subscriptions"); onActivated: root.sourceFilter = currentIndex }
            }
            GridLayout {
                visible: root.dataSource.available && !root.detailOpen; Layout.fillWidth: true
                columns: root.width >= 1250 * root.fontScale ? 3 : root.compact ? 1 : 2
                columnSpacing: 16; rowSpacing: 16
                Repeater {
                    model: root.detailOpen ? [] : root.visibleSources
                    delegate: CreatorSourceCard {
                        required property var modelData
                        Layout.fillWidth: true; Layout.preferredWidth: 1
                        objectName: "creatorSource-" + modelData.id
                        sourceData: modelData; counts: dataSource.counts(modelData); privateMode: root.privateMode
                        onClicked: root.openSource(modelData.id)
                    }
                }
            }
            ColumnLayout {
                visible: root.dataSource.available && !root.detailOpen && root.visibleSources.length === 0 && root.dataSource.viewState === "ready"
                Layout.fillWidth: true; Layout.topMargin: 30; Layout.bottomMargin: 36; spacing: 12
                Label { Layout.alignment: Qt.AlignHCenter; text: dataSource.sources.length ? qsTr("No subscriptions match this filter") : qsTr("Your collection starts here"); font.pixelSize: 22 * root.fontScale; font.bold: true; color: Theme.ink; wrapMode: Text.WordWrap; Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter }
                Label { Layout.fillWidth: true; text: dataSource.sources.length ? qsTr("Choose another filter to see your sources.") : qsTr("Add a creator or collection URL to discover their videos in one place."); color: Theme.muted; wrapMode: Text.WordWrap; horizontalAlignment: Text.AlignHCenter }
                CreatorButton { Layout.alignment: Qt.AlignHCenter; enabled: root.canEdit; text: qsTr("Add subscription"); onClicked: subscriptionDialog.present("", this) }
            }

            // Source detail
            ColumnLayout {
                visible: root.detailOpen; Layout.fillWidth: true; spacing: 16
                CreatorButton { id: backButton; visible: root.showBackButton; objectName: "creatorBackButton"; text: qsTr("‹ All subscriptions"); flat: true; onClicked: root.goBack() }
                GridLayout {
                    columns: root.narrow ? 1 : 2
                    Layout.fillWidth: true
                    ColumnLayout {
                        Layout.fillWidth: true
                        Label { Layout.fillWidth: true; text: root.privateMode ? qsTr("Hidden subscription") : root.selectedSource ? root.selectedSource.name : ""; textFormat: Text.PlainText; font.pixelSize: (root.narrow ? 23 : 28) * root.fontScale; font.bold: true; color: Theme.ink; wrapMode: Text.Wrap }
                        Label { Layout.fillWidth: true; text: root.selectedSource ? root.selectedSource.provider + " · " + root.selectedSource.kind : ""; color: Theme.muted; textFormat: Text.PlainText; wrapMode: Text.Wrap }
                    }
                    CreatorStatus { status: root.selectedSource ? root.selectedSource.scan : "complete" }
                }
                Label { Layout.fillWidth: true; visible: !root.privateMode; text: root.selectedSource ? root.selectedSource.url : ""; textFormat: Text.PlainText; color: Theme.muted; wrapMode: Text.WrapAnywhere; font.pixelSize: 12 * root.fontScale }
                Rectangle {
                    visible: root.selectedSource !== null && ["incomplete", "stopped", "scanning"].indexOf(root.selectedSource.scan) >= 0
                    Layout.fillWidth: true; radius: 8; color: Theme.surface
                    implicitHeight: scanInfo.implicitHeight + 24
                    border.width: 1; border.color: Theme.outline
                    ColumnLayout {
                        id: scanInfo; anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 12
                        Label { Layout.fillWidth: true; color: Theme.ink; wrapMode: Text.WordWrap
                            textFormat: Text.PlainText; text: !root.selectedSource ? "" : root.selectedSource.scan === "incomplete" ? ((!root.privateMode && root.selectedSource.error) || qsTr("Scan incomplete. A page could not be reached. Your discovered videos are safe; scan again to retry.")) : root.selectedSource.scan === "stopped" ? qsTr("Scan stopped. Discovered videos are kept. Scan again whenever you are ready.") : qsTr("Discovering videos. You can browse and download the videos already found.") }
                        ProgressBar { visible: root.selectedSource !== null && root.selectedSource.scan === "scanning"; Layout.fillWidth: true; indeterminate: visible; Accessible.name: qsTr("Scanning source pages") }
                        Label { Layout.fillWidth: true; visible: root.selectedSource !== null && root.selectedSource.scan === "scanning"; text: root.selectedSource ? root.scanProgressText(root.selectedSource.scan_discovered, root.selectedSource.scan_pages) : ""; color: Theme.muted; wrapMode: Text.WordWrap }
                        CreatorButton { visible: root.dataSource.isPreview && root.selectedSource !== null && root.selectedSource.scan === "scanning"; text: qsTr("Finish sample scan"); onClicked: dataSource.finishScan(root.selectedId) }
                    }
                }
                Flow {
                    Layout.fillWidth: true; spacing: 8
                    FlowButton { objectName: "creatorDownloadButton"; text: !root.dataSource.premium ? (root.eligible === 1 ? qsTr("Download 1 preview video") : qsTr("Download %1 preview videos").arg(root.eligible)) : qsTr("Download all videos"); highlighted: true; enabled: root.canChange && root.eligible > 0; onClicked: dataSource.bulk(root.selectedId, "download") }
                    FlowButton { text: qsTr("Pause downloads"); enabled: root.canChange && root.selectedCounts.pending + root.selectedCounts.downloading > 0; onClicked: dataSource.bulk(root.selectedId, "pause") }
                    FlowButton { id: scanButton; enabled: root.canChange; objectName: "creatorScanButton"; text: root.selectedSource && root.selectedSource.scan === "scanning" ? qsTr("Stop scan") : qsTr("Scan now"); onClicked: dataSource.scan(root.selectedId) }
                    FlowButton { id: sourceSettings; objectName: "creatorEditButton"; enabled: root.canEdit; text: qsTr("Settings"); onClicked: subscriptionDialog.present(root.selectedId, this) }
                    FlowButton { objectName: "creatorMoveLocationButton"; visible: root.storageSupported; text: qsTr("Move location…"); enabled: root.canEdit; onClicked: storageDialog.present(root.selectedSource ? root.selectedSource.folder : "", this) }
                }
                Label {
                    Layout.fillWidth: true
                    text: root.dataSource.premium
                        ? qsTr("Downloads all discovered videos across every page, resumes paused downloads and retries failures. Downloaded and ignored videos are skipped.")
                        : qsTr("Free scans find up to five videos. Downloads include paused and failed items and skip ignored and completed videos.")
                    color: Theme.muted; wrapMode: Text.WordWrap
                }
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 8
                    Label {
                        objectName: "creatorTotalProgressLabel"
                        Layout.fillWidth: true
                        text: qsTr("%1 of %2 videos downloaded").arg(root.selectedCounts.completed).arg(root.downloadTotal)
                        color: Theme.ink; font.bold: true; wrapMode: Text.WordWrap
                    }
                    ProgressBar {
                        objectName: "creatorTotalProgressBar"
                        Layout.fillWidth: true
                        from: 0; to: Math.max(1, root.downloadTotal); value: root.selectedCounts.completed
                        Accessible.name: qsTr("Total download progress")
                        Accessible.description: qsTr("%1 of %2 videos downloaded").arg(root.selectedCounts.completed).arg(root.downloadTotal)
                    }
                    Label {
                        Layout.fillWidth: true
                        text: qsTr("%1 active · %2 queued · %3 failed").arg(root.selectedCounts.downloading).arg(root.selectedCounts.pending).arg(root.selectedCounts.failed)
                        color: Theme.muted; wrapMode: Text.WordWrap
                    }
                    Label {
                        Layout.fillWidth: true
                        text: qsTr("Downloads follow the library order, one video at a time per creator. Ignored videos are excluded from progress.")
                        color: Theme.muted; wrapMode: Text.WordWrap
                    }
                }
                Flow {
                    objectName: "creatorSummary"; Layout.fillWidth: true; spacing: 10
                    Repeater {
                        model: [
                            {caption: qsTr("Videos"), count: root.selectedCounts.total, tone: Theme.ink},
                            {caption: qsTr("Downloaded"), count: root.selectedCounts.completed, tone: root.successTone},
                            {caption: qsTr("Queued"), count: root.selectedCounts.pending, tone: root.infoTone},
                            {caption: qsTr("Paused"), count: root.selectedCounts.paused, tone: root.waitingTone},
                            {caption: qsTr("New"), count: root.selectedCounts.newCount, tone: root.newTone}]
                        delegate: Rectangle {
                            required property var modelData
                            width: Math.max(108, countLabel.implicitWidth + 32); height: metricColumn.implicitHeight + 24
                            radius: 9; color: Theme.highContrast ? Theme.surface : Qt.rgba(modelData.tone.r, modelData.tone.g, modelData.tone.b, 0.08)
                            border.width: 1; border.color: Qt.rgba(modelData.tone.r, modelData.tone.g, modelData.tone.b, Theme.highContrast ? 1 : 0.45)
                            Column { id: metricColumn; anchors.left: parent.left; anchors.top: parent.top; anchors.margins: 12; spacing: 5
                                Label { text: modelData.count; color: modelData.tone; font.pixelSize: 22 * root.fontScale; font.bold: true }
                                Label { id: countLabel; text: modelData.caption; color: Theme.ink; font.pixelSize: 13 * root.fontScale }
                            }
                        }
                    }
                }
                GridLayout {
                    Layout.fillWidth: true; columns: root.width < 600 ? 1 : 2; columnSpacing: 12; rowSpacing: 12
                    DetailTile { caption: qsTr("Quality"); valueName: "creatorQualityValue"; value: root.selectedSource ? root.qualityText(root.selectedSource.quality) : ""; tone: root.newTone; note: root.dataSource.premium ? "" : qsTr("Free preview downloads are limited to 720p.") }
                    DetailTile { caption: qsTr("Destination"); valueName: "creatorDestinationValue"; value: root.privateMode ? qsTr("Destination hidden") : root.selectedSource ? root.selectedSource.folder : "" }
                    DetailTile { caption: qsTr("Last attempt"); valueName: "creatorLastAttemptValue"; value: root.selectedSource ? root.dateText(root.selectedSource.last_scan || root.selectedSource.lastScan) : ""; tone: root.infoTone }
                    DetailTile { caption: qsTr("Last complete scan"); valueName: "creatorLastCompleteValue"; value: root.selectedSource ? root.dateText(root.selectedSource.last_success) : ""; tone: root.selectedSource && root.selectedSource.last_success ? root.successTone : root.waitingTone; note: root.dataSource.premium ? "" : qsTr("Full scans require Premium.") }
                }
                CreatorButton { id: historyButton; objectName: "creatorScanHistoryButton"; text: root.historyOpen ? qsTr("Hide recent scans") : qsTr("Show recent scans"); flat: true; onClicked: root.historyOpen = !root.historyOpen }
                ColumnLayout {
                    visible: root.historyOpen; Layout.fillWidth: true; spacing: 10
                    Label { text: qsTr("Recent scans (latest 10)"); color: Theme.ink; font.bold: true }
                    Label { visible: root.dataSource.viewState === "ready" && root.dataSource.scanHistory.length === 0; text: qsTr("No scan attempts yet."); color: Theme.muted }
                    Repeater {
                        model: root.historyOpen ? root.dataSource.scanHistory : []
                        delegate: ColumnLayout {
                            required property var modelData
                            Layout.fillWidth: true; spacing: 4
                            Label { Layout.fillWidth: true; text: root.dateText(modelData.started) + " · " + (modelData.trigger === "startup" ? qsTr("Startup") : modelData.trigger === "initial" ? qsTr("First scan") : qsTr("Manual")); color: Theme.ink; wrapMode: Text.WordWrap }
                            CreatorStatus { status: modelData.status === "running" ? "scanning" : modelData.status === "cancelled" ? "stopped" : modelData.status }
                            Label { Layout.fillWidth: true; text: root.scanProgressText(modelData.discovered, modelData.pages); color: Theme.muted; wrapMode: Text.WordWrap }
                            Label { Layout.fillWidth: true; visible: !!modelData.finished; text: qsTr("Finished: %1").arg(root.dateText(modelData.finished)); color: Theme.muted; wrapMode: Text.WordWrap }
                            Label { Layout.fillWidth: true; visible: !root.privateMode && !!modelData.error; text: visible ? modelData.error : ""; textFormat: Text.PlainText; color: Theme.muted; wrapMode: Text.WordWrap }
                        }
                    }
                }
                GridLayout {
                    columns: root.narrow ? 1 : 2
                    Layout.fillWidth: true
                    Label { text: qsTr("Video library"); font.pixelSize: 20 * root.fontScale; font.bold: true; color: Theme.ink; Layout.fillWidth: true }
                    AppComboBox { id: videoStatusFilter; objectName: "creatorVideoFilter"; Layout.fillWidth: root.narrow; Layout.preferredWidth: root.compact ? 180 : 210; model: [qsTr("All videos"), qsTr("New"), qsTr("Queued"), qsTr("Downloading"), qsTr("Paused"), qsTr("Downloaded"), qsTr("Needs attention"), qsTr("Ignored")]; currentIndex: root.videoFilter; Accessible.name: qsTr("Filter videos"); onActivated: root.videoFilter = currentIndex }
                }
                RefreshFailure {}
                Repeater {
                    model: root.pageVideos
                    delegate: Rectangle {
                        id: videoRow
                        required property var modelData
                        Layout.fillWidth: true; implicitHeight: rowLayout.implicitHeight + 24; radius: 8; color: Theme.surface
                        border.width: 1; border.color: Qt.rgba(Theme.outline.r, Theme.outline.g, Theme.outline.b, Theme.highContrast ? 1 : 0.25)
                        GridLayout {
                            id: rowLayout; anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 12
                            columns: root.compact ? 1 : 3; columnSpacing: 18; rowSpacing: 10
                            ColumnLayout {
                                Layout.fillWidth: true; spacing: 4
                                Label { Layout.fillWidth: true; text: root.privateMode ? qsTr("Hidden video") : videoRow.modelData.title; textFormat: Text.PlainText; color: Theme.ink; font.bold: true; wrapMode: Text.Wrap }
                                Label { Layout.fillWidth: true; wrapMode: Text.Wrap; text: [videoRow.modelData.duration, videoRow.modelData.quality, root.publishedText(videoRow.modelData.published)].filter(function(value) { return !!value }).join(" · ") || qsTr("Details load when downloading"); color: Theme.muted; font.pixelSize: 12 * root.fontScale }
                                ProgressBar { visible: ["downloading", "paused"].indexOf(videoRow.modelData.status) >= 0; Layout.fillWidth: true; from: 0; to: 100; value: videoRow.modelData.progress; Accessible.name: qsTr("Video progress"); Accessible.description: value + "%" }
                                Label { visible: videoRow.modelData.status === "failed" || (videoRow.modelData.status === "paused" && !!videoRow.modelData.error); textFormat: Text.PlainText; text: (!root.privateMode && videoRow.modelData.error) || qsTr("Connection interrupted. Ready to retry."); color: Theme.muted; font.pixelSize: 12 * root.fontScale; Layout.fillWidth: true; wrapMode: Text.WordWrap }
                            }
                            CreatorStatus { status: videoRow.modelData.status }
                            RowLayout {
                                enabled: root.canChange
                                CreatorButton {
                                    id: videoActionButton
                                    objectName: "creatorVideoAction-" + videoRow.modelData.id
                                    text: videoRow.modelData.status === "downloading" ? qsTr("Pause") : videoRow.modelData.status === "failed" ? qsTr("Retry") : videoRow.modelData.status === "paused" ? qsTr("Resume") : videoRow.modelData.status === "ignored" ? qsTr("Restore") : qsTr("Download")
                                    visible: !["completed", "pending"].includes(videoRow.modelData.status)
                                    Accessible.name: text + " " + (root.privateMode ? qsTr("video") : videoRow.modelData.title)
                                    onClicked: { dataSource.videoAction(root.selectedId, videoRow.modelData.id, videoRow.modelData.status === "downloading" ? "paused" : videoRow.modelData.status === "ignored" ? "new" : "downloading") }
                                }
                                CreatorButton {
                                    objectName: "creatorIgnore-" + videoRow.modelData.id
                                    text: qsTr("Ignore"); flat: true; visible: ["new", "failed", "pending"].indexOf(videoRow.modelData.status) >= 0
                                    Accessible.name: qsTr("Ignore %1").arg(root.privateMode ? qsTr("video") : videoRow.modelData.title)
                                    onClicked: dataSource.videoAction(root.selectedId, videoRow.modelData.id, "ignored")
                                }
                            }
                        }
                    }
                }
                Label {
                    objectName: "creatorVideoPlaceholder"
                    visible: root.filteredVideos.length === 0 && root.dataSource.viewState !== "error"
                    Layout.fillWidth: true; Layout.topMargin: 24; Layout.bottomMargin: 24
                    text: root.dataSource.viewState === "loading" ? qsTr("Loading videos…")
                        : root.selectedCounts.total > 0 ? qsTr("No videos in this view. Choose another status to explore the library.")
                        : root.selectedSource?.scan === "scanning" ? qsTr("Discovered videos will appear here as the scan progresses.")
                        : qsTr("No videos found. Choose Scan now to check again.")
                    color: Theme.muted; wrapMode: Text.WordWrap; horizontalAlignment: Text.AlignHCenter
                }
                RowLayout {
                    Layout.fillWidth: true; visible: root.filteredVideos.length > 0
                    CreatorButton { id: previousPageButton; text: qsTr("Previous"); enabled: root.videoPage > 0; onClicked: { root.videoPage--; videoStatusFilter.forceActiveFocus() } }
                    Label { Layout.fillWidth: true; text: qsTr("Page %1 of %2").arg(root.videoPage + 1).arg(root.pageCount); color: Theme.muted; horizontalAlignment: Text.AlignHCenter }
                    CreatorButton { text: qsTr("Next"); enabled: root.videoPage + 1 < root.pageCount; onClicked: { root.videoPage++; videoStatusFilter.forceActiveFocus() } }
                }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.outline; opacity: 0.3 }
                GridLayout {
                    Layout.fillWidth: true; columns: root.narrow ? 1 : 3
                    CreatorButton { id: retryButton; text: qsTr("Retry failed"); enabled: root.canChange && root.selectedCounts.failed > 0; onClicked: dataSource.bulk(root.selectedId, "retry") }
                    Item { visible: !root.narrow; Layout.fillWidth: true }
                    CreatorButton {
                        objectName: "creatorRemoveButton"
                        enabled: root.canEdit; text: qsTr("Remove subscription"); flat: true
                        onClicked: {
                            removeDialog.sourceId = root.selectedId
                            removeDialog.returnFocusItem = this
                            removeDialog.open()
                        }
                    }
                }
            }
            Label { Layout.fillWidth: true; text: (root.detailOpen ? root.selectedSource.startup : root.dataSource.sources.some(s => s.startup))
                    ? qsTr("Startup scans run for subscriptions with that option enabled. Choose Scan now for a manual scan.")
                    : qsTr("Manual scans only. Choose Scan now to check for new videos."); color: Theme.muted; wrapMode: Text.WordWrap; font.pixelSize: 12 * root.fontScale; Layout.topMargin: 8; Layout.bottomMargin: 8 }
            Frame {
                objectName: "creatorIntegrityNotice"
                visible: root.dataSource.integrityBusy || root.dataSource.integrityMessage.length > 0
                Layout.fillWidth: true
                background: Rectangle { color: Theme.surface; radius: 10; border.width: 1; border.color: root.dataSource.integrityIssues > 0 ? root.waitingTone : Theme.outline }
                contentItem: ColumnLayout {
                    spacing: 8
                    Label { Layout.fillWidth: true; text: qsTr("Download integrity"); color: Theme.ink; font.bold: true }
                    Label { objectName: "creatorIntegrityMessage"; Layout.fillWidth: true; text: root.privateMode ? qsTr("Verification details hidden in anonymous mode.") : root.dataSource.integrityMessage; textFormat: Text.PlainText; color: Theme.ink; wrapMode: Text.WordWrap }
                    ProgressBar {
                        objectName: "creatorIntegrityProgress"; Layout.fillWidth: true
                        visible: root.dataSource.integrityBusy
                        from: 0; to: Math.max(1, root.dataSource.integrityTotal); value: root.dataSource.integrityDone
                        indeterminate: root.dataSource.integrityTotal === 0
                        Accessible.name: qsTr("Checking downloaded files")
                        Accessible.description: qsTr("%1 of %2 files checked").arg(root.dataSource.integrityDone).arg(root.dataSource.integrityTotal)
                    }
                    Label { Layout.fillWidth: true; visible: root.dataSource.integrityBusy && root.dataSource.integrityTotal > 0; text: qsTr("%1 of %2 files checked").arg(root.dataSource.integrityDone).arg(root.dataSource.integrityTotal); color: Theme.muted; wrapMode: Text.WordWrap }
                    Label { Layout.fillWidth: true; visible: root.dataSource.integrityPaused; text: qsTr("Content verification is paused during downloads or library storage operations."); color: Theme.muted; wrapMode: Text.WordWrap }
                    Label { Layout.fillWidth: true; text: qsTr("Quick checks use file metadata. Full verification reads every byte and runs only when you request it."); color: Theme.muted; wrapMode: Text.WordWrap }
                    Flow {
                        Layout.fillWidth: true; spacing: 8
                        FlowButton { objectName: "creatorCheckIntegrityButton"; text: qsTr("Quick check"); enabled: !root.dataSource.integrityBusy && !root.dataSource.transferBusy; onClicked: root.dataSource.checkIntegrity() }
                        FlowButton { objectName: "creatorFullVerificationButton"; text: qsTr("Full verification"); enabled: !root.dataSource.integrityBusy && !root.dataSource.transferBusy; onClicked: root.dataSource.fullVerification() }
                    }
                }
            }
            Rectangle {
                Layout.fillWidth: true; implicitHeight: premiumNotice.implicitHeight + 32
                color: Theme.surface; radius: 10; border.width: Theme.highContrast ? 2 : 1; border.color: root.newTone
                ColumnLayout {
                    id: premiumNotice
                    anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 16
                    spacing: 10
                    Label { objectName: "creatorPremiumNotice"; Layout.fillWidth: true; text: root.dataSource.premium ? qsTr("Premium creator archives") : qsTr("Creator archives are a Premium feature"); color: root.newTone; font.pixelSize: 18 * root.fontScale; font.bold: true; wrapMode: Text.WordWrap }
                    Label { Layout.fillWidth: true; text: root.dataSource.premium ? qsTr("Full scans, the highest available quality and automatic downloads are unlocked.") : qsTr("Try it free: download and resume five videos per subscription at up to 720p. Premium unlocks full creator scans, higher resolutions and automatic downloads."); color: Theme.ink; wrapMode: Text.WordWrap }
                    CreatorButton { visible: !root.dataSource.premium; text: qsTr("Get Premium ↗"); onClicked: Qt.openUrlExternally("https://pornfetch.to"); Accessible.description: qsTr("Open pornfetch.to in your browser. Activate your license in Settings.") }
                }
            }
        }
    }
}
