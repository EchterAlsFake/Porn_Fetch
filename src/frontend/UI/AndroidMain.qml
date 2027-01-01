import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

ApplicationWindow {
    id: window
    visible: true
    width: 400
    height: 800
    title: qsTr("Porn Fetch")
    LayoutMirroring.enabled: Qt.application.layoutDirection === Qt.RightToLeft
    LayoutMirroring.childrenInherit: true
    palette.window: Theme.background
    palette.windowText: Theme.ink
    palette.text: Theme.ink
    palette.base: Theme.background
    palette.button: Theme.surface
    palette.buttonText: Theme.ink
    palette.placeholderText: Theme.muted
    palette.highlight: Theme.accent
    palette.highlightedText: Theme.selectionInk
    palette.mid: Theme.outline
    palette.disabled.text: Theme.disabledInk
    palette.disabled.buttonText: Theme.disabledInk
    font.pointSize: Math.max(television || carInterface ? 16 : 12, appSettings.font_size)
    Material.theme: appSettings.dark_mode ? Material.Dark : Material.Light
    Material.accent: Theme.accent
    Material.foreground: Theme.ink
    Material.background: Theme.background
    Material.primary: Theme.accent

    readonly property color backgroundColor: Theme.background
    readonly property color surfaceColor: Theme.surface
    readonly property color navigationColor: Theme.surface
    readonly property color primaryTextColor: Theme.ink
    readonly property color secondaryTextColor: Theme.muted
    readonly property color accentColor: Theme.accent
    background: Rectangle { color: window.backgroundColor }

    property alias safeToClose: shutdownController.safeToClose
    readonly property bool onboardingActive: startup.onboardingActive

    ServiceTorFailureDialog { id: torFailure; presentationBlocked: startup.blocked || window.vehicleBlocked }
    GuestLicenseCheck {
        automatic: true
        managingLicense: window.pageIndex === 2 && settingsPage.section === 5
        presentationBlocked: !window.active || startup.blocked || window.vehicleBlocked
                             || torFailure.visible || androidUpdateDialog.visible || tvWebLinkDialog.visible
    }

    ActivityEdge {
        objectName: "activityEdge"
        outline: androidDisplay.outline
        parent: Overlay.overlay
        anchors.fill: parent
        z: 100
        active: backend.activityActive
        accentColor: Theme.accent
        animationAllowed: window.visibility !== Window.Minimized && window.visibility !== Window.Hidden
                          && androidDisplay.foreground !== false && !window.vehicleBlocked
    }
    property int pageIndex: 0
    readonly property bool tablet: contentItem.width >= 600
    readonly property bool expanded: contentItem.width >= 840
    readonly property bool settingsDetail: pageIndex === 2 && !settingsPage.tablet && settingsPage.section >= 0
    readonly property var pageNames: [qsTranslate("Main", "Queue"), qsTr("Account"), qsTr("Settings"),
                                      qsTr("Info"), qsTr("Supported websites"), qsTr("More"),
                                      qsTranslate("DownloadManagerPage", "Transfers"), qsTr("Creators")]
    readonly property var pageIcons: ["qrc:/navigation/queue.svg", "qrc:/navigation/account.svg",
                                      "qrc:/navigation/settings.svg", "qrc:/navigation/about.svg",
                                      "qrc:/navigation/network.svg", "qrc:/navigation/about.svg",
                                      "qrc:/navigation/transfers.svg", "qrc:/navigation/creators.svg"]

    readonly property bool keyboardNavigation: androidDisplay.keyboardNavigation
    readonly property bool television: androidDisplay.television === true
    readonly property bool carInterface: androidDisplay.carMode === true
    readonly property bool vehicleBlocked: androidDisplay.interactionBlocked === true
    readonly property bool systemNavigation: androidDisplay.systemNavigation === true
    property int lastVehiclePause: 0
    readonly property var remoteNavigation: remoteNavigator
    RemoteNavigation {
        id: remoteNavigator
        targetWindow: window
        onNavigationKeyRequested: key => androidDisplay.sendNavigationKey(window, key)
        automaticFocus: window.keyboardNavigation
        suspended: shutdownController.closing
                   || (window.onboardingActive && !tvWebLinkDialog.visible && !vehicleRestrictionDialog.visible)
    }
    property int previousPage: 0
    property bool navigationReady: false
    property var pageFocus: ({})
    readonly property bool canGoBack: history.canGoBack

    onPageIndexChanged: {
        if (!navigationReady) return
        for (var item = window.activeFocusItem; item; item = item.parent) {
            if (item === pageStack) {
                pageFocus[previousPage] = window.activeFocusItem
                break
            }
        }
        previousPage = pageIndex
        Qt.callLater(restorePageFocus)
    }

    function restorePageFocus(keyboardRequested) {
        if (startup.blocked || vehicleBlocked || androidDisplay.foreground === false
                || (!keyboardNavigation && !keyboardRequested) || !history.gesturesEnabled) return
        function reveal(item) {
            for (var ancestor = item.parent; ancestor; ancestor = ancestor.parent) {
                if (ancestor.contentItem && typeof ancestor.contentY === "number") {
                    var position = item.mapToItem(ancestor.contentItem, 0, 0)
                    var bottom = position.y + item.height - ancestor.height
                    ancestor.contentY = Math.max(0, Math.min(ancestor.contentHeight - ancestor.height,
                        Math.min(position.y, Math.max(ancestor.contentY, bottom))))
                }
            }
        }
        var saved = pageFocus[pageIndex]
        if (saved && saved.visible && saved.enabled) {
            saved.forceActiveFocus(Qt.BacktabFocusReason)
            reveal(saved)
            return
        }
        function focusFirst(item) {
            if (!item.visible || !item.enabled) return false
            if (item.activeFocusOnTab) {
                item.forceActiveFocus(Qt.TabFocusReason)
                reveal(item)
                return true
            }
            for (var i = 0; i < item.children.length; ++i)
                if (focusFirst(item.children[i])) return true
            return false
        }
        focusFirst(pageStack.children[pageIndex])
    }

    function availableInPrivateMode(page) {
        return page < 3 || page === 6 || page === 7
    }

    function goBack() {
        if (history.gesturesEnabled && history.step(-1)) Qt.callLater(restorePageFocus)
    }

    ApplicationShutdown {
        id: shutdownController
        targetWindow: window
        backendController: backend
    }

    Connections {
        target: typeof systemNotifier !== "undefined" ? systemNotifier : null
        function onActivated() {
            if (!startup.blocked && !window.vehicleBlocked) window.pageIndex = 0
        }
    }

    Connections {
        target: appSettings
        function onAnonymousModeChanged() {
            if (appSettings.anonymous_mode) {
                // Back must not reopen pages hidden by anonymous mode.
                if (!window.availableInPrivateMode(window.pageIndex)) window.pageIndex = 0
                history.keepPages(window.availableInPrivateMode)
            }
        }
    }

    ApplicationStartup {
        id: startup
        migrationDialog: migration
        setupDialog: setupWizard
        shutdown: shutdownController
    }

    Component.onCompleted: Qt.callLater(function() {
        window.syncCarControls()
        window.navigationReady = true
        startup.begin()
        window.updateCarState()
    })

    function syncCarControls() {
        if (typeof androidDisplay.setCarControls === "function")
            androidDisplay.setCarControls(appSettings.car_controls === true)
    }
    function updateCarState() {
        var generation = typeof androidDisplay.pauseGeneration === "number" ? androidDisplay.pauseGeneration : 0
        if (generation !== lastVehiclePause) {
            lastVehiclePause = generation
            remoteNavigator.editingItem = null
            Qt.inputMethod.hide()
        }
        if (!window.keyboardNavigation) remoteNavigator.editingItem = null
        if (window.vehicleBlocked) vehicleRestrictionDialog.open()
        else vehicleRestrictionDialog.close()
        if (window.vehicleBlocked || androidDisplay.foreground === false) {
            remoteNavigator.editingItem = null
            Qt.inputMethod.hide()
        }
    }
    Connections {
        target: appSettings
        ignoreUnknownSignals: true
        function onAccessibilityChanged() { window.syncCarControls() }
    }
    Connections {
        target: androidDisplay
        ignoreUnknownSignals: true
        function onCarStateChanged() { window.updateCarState() }
    }

    NetworkMigration {
        id: migration
        settings: appSettings
        enabled: !window.vehicleBlocked
    }

    FirstRunSetup {
        id: setupWizard
        enabled: !window.vehicleBlocked
        keyboardNavigation: window.keyboardNavigation
        settings: appSettings
        licenseText: applicationLicenseText
        reportDisclosure: backend.errorReportDisclosure
        fullScreen: true
        requireOutputFolder: Qt.platform.os !== "ios"
    }

    NotificationPanel {
        id: feedback
        visible: false
        blocked: startup.blocked || window.vehicleBlocked || androidDisplay.foreground === false
                 || torFailure.visible || androidUpdateDialog.visible || tvWebLinkDialog.visible
        z: 150
    }

    Item {
        visible: !window.onboardingActive
        enabled: visible && !window.vehicleBlocked && !shutdownController.closing
        anchors.fill: parent
        anchors.leftMargin: parent.SafeArea.margins.left + (window.television || window.carInterface ? 24 : 0)
        anchors.rightMargin: parent.SafeArea.margins.right + (window.television || window.carInterface ? 24 : 0)
        anchors.topMargin: parent.SafeArea.margins.top + (window.television || window.carInterface ? 24 : 0)
        anchors.bottomMargin: parent.SafeArea.margins.bottom + (window.television || window.carInterface ? 24 : 0)
        focus: true
        Keys.onBackPressed: event => { event.accepted = window.canGoBack }
        Keys.onEscapePressed: event => { event.accepted = window.canGoBack }
        Keys.onReleased: function(event) {
            if (event.key === Qt.Key_Back || event.key === Qt.Key_Escape) {
                if (window.canGoBack) {
                    window.goBack()
                    event.accepted = true
                }
            }
        }

        RowLayout {
            anchors.fill: parent
            spacing: 0

            Rectangle {
                visible: window.tablet
                Layout.preferredWidth: visible ? (window.expanded ? 204 : 88) : 0
                Layout.fillHeight: true
                color: window.navigationColor

                ScrollView {
                    id: navigationScroll
                    anchors.fill: parent
                    anchors.margins: window.expanded ? 12 : 4
                    contentWidth: availableWidth
                    clip: true
                    ColumnLayout {
                    width: navigationScroll.availableWidth
                    spacing: 8

                    RowLayout {
                        Layout.fillWidth: window.expanded
                        Layout.alignment: Qt.AlignHCenter
                        Layout.preferredHeight: 76
                        spacing: 10
                        Image {
                            Layout.preferredWidth: 38
                            Layout.preferredHeight: 38
                            source: "qrc:/images/graphics/logo.png"
                            fillMode: Image.PreserveAspectFit
                        }
                        Label {
                            visible: window.expanded
                            text: qsTr("Porn Fetch")
                            color: window.primaryTextColor
                            font.pixelSize: 18 * appSettings.font_size / 12
                            font.bold: true
                        }
                    }

                    Repeater {
                        id: sidebarNavigation
                        model: [0, 1, 7, 2, 3, 4]
                        delegate: ItemDelegate {
                            required property int index
                            required property int modelData
                            objectName: "sidebarNavigation-" + modelData
                            Keys.onUpPressed: {
                                for (var i = index - 1; i >= 0; --i) {
                                    var item = sidebarNavigation.itemAt(i)
                                    if (item.enabled) { item.forceActiveFocus(Qt.TabFocusReason); break }
                                }
                            }
                            Keys.onDownPressed: {
                                for (var i = index + 1; i < sidebarNavigation.count; ++i) {
                                    var item = sidebarNavigation.itemAt(i)
                                    if (item.enabled) { item.forceActiveFocus(Qt.TabFocusReason); break }
                                }
                            }
                            Keys.onRightPressed: window.restorePageFocus(true)
                            Layout.fillWidth: true
                            Layout.preferredHeight: Math.max(implicitHeight, window.carInterface ? 64 : window.expanded ? 54 : 72)
                            horizontalPadding: window.expanded ? 12 : 2
                            verticalPadding: 6
                            Accessible.selected: window.pageIndex === modelData
                            enabled: !appSettings.anonymous_mode || window.availableInPrivateMode(modelData)
                            Accessible.name: window.pageNames[modelData]
                            onClicked: {
                                window.pageIndex = modelData
                            }
                            background: Rectangle {
                                radius: 18
                                border.width: parent.visualFocus ? 3 : 0
                                border.color: Theme.accent
                                color: window.pageIndex === modelData
                                       ? Qt.rgba(window.accentColor.r, window.accentColor.g,
                                                 window.accentColor.b, 0.20)
                                       : "transparent"
                            }
                            contentItem: GridLayout {
                                columns: window.expanded ? 2 : 1
                                rowSpacing: 2
                                columnSpacing: 12
                                Image {
                                    source: window.pageIcons[modelData]
                                    sourceSize: Qt.size(28, 28)
                                    Layout.alignment: Qt.AlignHCenter
                                    Layout.preferredWidth: 28
                                    Layout.preferredHeight: 28
                                    fillMode: Image.PreserveAspectFit
                                }
                                Label {
                                    objectName: "sidebarCaption-" + modelData
                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                    text: window.pageNames[modelData]
                                    wrapMode: Text.Wrap
                                    maximumLineCount: 2
                                    horizontalAlignment: window.expanded ? Text.AlignLeft : Text.AlignHCenter
                                    font.pixelSize: window.television || window.carInterface ? 18 : window.expanded ? 14 : 11
                                    color: window.pageIndex === modelData
                                           ? Theme.accentText(Qt.tint(window.navigationColor, Qt.alpha(Theme.accent, 0.2)))
                                           : window.primaryTextColor
                                    font.bold: window.pageIndex === modelData
                                    elide: Text.ElideRight
                                }
                            }
                        }
                    }
                    }
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 0

                Rectangle {
                    id: pageHeader
                    visible: !window.systemNavigation && (window.canGoBack || window.carInterface)
                    Layout.fillWidth: true
                    Layout.preferredHeight: visible ? (window.carInterface ? 64 : 48) : 0
                    color: window.backgroundColor

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 8
                        anchors.rightMargin: 8
                        spacing: 8
                        AppButton {
                            objectName: "androidBackButton"
                            Keys.onDownPressed: window.restorePageFocus(true)
                            Keys.onReturnPressed: window.goBack()
                            Keys.onEnterPressed: window.goBack()
                            visible: window.canGoBack
                            Layout.preferredWidth: visible ? 48 : 0
                            activeFocusOnTab: true
                            Layout.preferredHeight: window.carInterface ? 64 : 48
                            text: "←"
                            font.pixelSize: 25 * appSettings.font_size / 12
                            Accessible.name: qsTr("Back")
                            onClicked: window.goBack()
                            contentItem: Label {
                                text: "←"
                                color: Theme.accentText(Qt.tint(window.backgroundColor, Qt.alpha(Theme.accent, 0.18)))
                                font.pixelSize: 28 * appSettings.font_size / 12
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                            }
                            background: Rectangle {
                                radius: 24
                                border.width: parent.visualFocus ? 2 : 0
                                border.color: window.accentColor
                                color: Qt.rgba(window.accentColor.r, window.accentColor.g,
                                               window.accentColor.b, 0.18)
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            text: window.settingsDetail ? settingsPage.titles[settingsPage.section]
                                  : window.pageNames[window.pageIndex]
                            Accessible.role: Accessible.Heading
                            color: window.primaryTextColor
                            font.pixelSize: 18 * appSettings.font_size / 12
                            font.bold: true
                            fontSizeMode: Text.HorizontalFit
                            minimumPixelSize: 14
                            elide: Text.ElideRight
                        }
                        AppButton {
                            objectName: "androidCloseButton"
                            visible: window.carInterface
                            text: qsTr("Close app")
                            onClicked: shutdownController.request()
                        }
                    }
                }

                StackLayout {
                    id: pageStack
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    currentIndex: window.pageIndex

                    AndroidDownloadsPage { id: downloadsPage; onOpenManager: window.pageIndex = 6 }
                    AndroidAccountPage { id: accountsPage }
                    AndroidSettingsPage { id: settingsPage; objectName: "androidSettingsPage" }
                    InfoPage { mobile: true; visible: !appSettings.anonymous_mode }
                    SupportedWebsitesPage {
                        showBackButton: false
                        showHeading: !pageHeader.visible
                        onBackRequested: window.goBack()
                    }
                    AndroidMorePage {
                        onOpenActivity: feedback.openActivity()
                        visible: !appSettings.anonymous_mode
                        onOpenPage: function(index) { window.pageIndex = index }
                    }
                    DownloadManagerPage {
                        showHeading: !pageHeader.visible
                        cleanupOnStop: downloadsPage.cleanupOnStop
                        onQueueRequested: window.pageIndex = 0
                    }
                    CreatorsPage { id: creatorsPage; showBackButton: !window.systemNavigation }
                }

                Rectangle {
                    visible: !window.tablet
                    Layout.fillWidth: true
                    Layout.preferredHeight: visible ? 74 : 0
                    color: window.navigationColor

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 4
                        anchors.rightMargin: 4
                        spacing: 0
                        Repeater {
                            id: mobileNavigation
                            model: [0, 1, 7, 2, 5]
                            delegate: AbstractButton {
                                required property int index
                                required property int modelData
                                readonly property bool selected: window.pageIndex === modelData
                                    || (modelData === 5 && [3, 4, 5, 6].includes(window.pageIndex))
                                objectName: "mobileNavigation-" + modelData
                                Accessible.selected: selected
                                Layout.fillWidth: true
                                Layout.minimumWidth: 48
                                Layout.preferredWidth: Math.max(56, mobileCaption.implicitWidth + 4)
                                Layout.fillHeight: true
                                Accessible.name: window.pageNames[modelData]
                                enabled: !appSettings.anonymous_mode || window.availableInPrivateMode(modelData)
                                Keys.onLeftPressed: mobileNavigation.itemAt(Math.max(0, index - 1)).forceActiveFocus(Qt.TabFocusReason)
                                Keys.onRightPressed: mobileNavigation.itemAt(Math.min(mobileNavigation.count - 1, index + 1)).forceActiveFocus(Qt.TabFocusReason)
                                Keys.onUpPressed: window.restorePageFocus(true)
                                Keys.onReturnPressed: clicked()
                                Keys.onEnterPressed: clicked()
                                Keys.onSelectPressed: clicked()
                                onClicked: {
                                    window.pageIndex = modelData
                                }
                                background: Rectangle {
                                    anchors.horizontalCenter: parent.horizontalCenter
                                    anchors.top: parent.top
                                    anchors.topMargin: 7
                                    width: 56
                                    height: 34
                                    radius: 17
                                    border.width: parent.visualFocus ? 3 : 0
                                    border.color: Theme.accent
                                    color: selected
                                           ? Qt.rgba(window.accentColor.r, window.accentColor.g,
                                                     window.accentColor.b, 0.22) : "transparent"
                                }
                                contentItem: ColumnLayout {
                                    spacing: 0
                                    Image {
                                        Layout.alignment: Qt.AlignHCenter
                                        Layout.preferredWidth: 28
                                        Layout.preferredHeight: 28
                                        source: window.pageIcons[modelData]
                                        sourceSize: Qt.size(28, 28)
                                        fillMode: Image.PreserveAspectFit
                                    }
                                    Label {
                                        id: mobileCaption
                                        Layout.alignment: Qt.AlignHCenter
                                        text: window.pageNames[modelData]
                                        Layout.fillWidth: true
                                        horizontalAlignment: Text.AlignHCenter
                                        fontSizeMode: Text.HorizontalFit
                                        minimumPixelSize: 11
                                        elide: Text.ElideRight
                                        color: selected ? Theme.accentText(window.navigationColor) : window.secondaryTextColor
                                        font.pixelSize: 11 * appSettings.font_size / 12
                                        font.bold: selected
                                    }
                                }
                            }
                        }
                    }

                }
            }
        }
        NavigationHistory {
            id: history
            location: ({
                page: window.pageIndex,
                section: window.pageIndex === 2 ? settingsPage.section : -1,
                provider: window.pageIndex === 1 && accountsPage.narrow && accountsPage.showDetail ? accountsPage.selectedKey : "",
                creator: window.pageIndex === 7 ? creatorsPage.selectedId : ""
            })
            onRestore: function(destination) {
                window.pageIndex = destination.page
                if (destination.page === 1 && accountsPage.narrow) accountsPage.restoreProvider(destination.provider)
                if (destination.page === 2) settingsPage.section = destination.section
                if (destination.page === 7) creatorsPage.restoreSource(destination.creator)
            }
        }
        Repeater {
            model: 2
            delegate: BackSwipeArea {
                required property int index
                objectName: index === 0 ? "leftBackSwipe" : "rightBackSwipe"
                fromRight: index === 1
                anchors.top: parent.top
                anchors.bottom: parent.bottom
                x: fromRight ? parent.width - width : 0
                enabled: window.canGoBack
                accentColor: window.accentColor
                onBackRequested: window.goBack()
            }
        }
    }
    Dialog {
        id: vehicleRestrictionDialog
        objectName: "vehicleRestrictionDialog"
        parent: Overlay.overlay
        width: parent.width
        height: parent.height
        margins: 0
        padding: 32
        z: 20000
        modal: true
        focus: true
        closePolicy: Popup.NoAutoClose
        background: Rectangle { color: Theme.background }
        contentItem: ColumnLayout {
            Item { Layout.fillHeight: true }
            Label {
                Layout.fillWidth: true
                text: qsTr("Available while parked")
                font.bold: true
                font.pixelSize: 28
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
            }
            Label {
                Layout.fillWidth: true
                text: androidDisplay.restrictionsKnown === true
                    ? qsTr("The vehicle currently restricts this screen. Continue when the vehicle allows parked apps.")
                    : qsTr("Waiting for the vehicle's parked-use status.")
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
            }
            AppButton {
                objectName: "vehicleRestrictionCloseButton"
                Layout.alignment: Qt.AlignHCenter
                text: qsTr("Close app")
                onClicked: shutdownController.request()
            }
            Item { Layout.fillHeight: true }
        }
    }
    Dialog {
        id: tvWebLinkDialog
        objectName: "tvWebLinkDialog"
        property string address: ""
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(window.width - 48, 720)
        modal: true
        focus: true
        title: qsTr("Open on your phone or computer")
        standardButtons: Dialog.Close
        contentItem: ColumnLayout {
            spacing: 16
            Label {
                Layout.fillWidth: true
                text: qsTr("Open this address on your phone or computer to continue.")
                wrapMode: Text.WordWrap
            }
            TextArea {
                id: tvWebAddress
                Layout.fillWidth: true
                text: tvWebLinkDialog.address
                textFormat: TextEdit.PlainText
                readOnly: true
                selectByMouse: true
                wrapMode: TextEdit.WrapAnywhere
                Accessible.name: qsTr("Website address")
            }
            AppButton {
                text: qsTr("Copy address")
                onClicked: { tvWebAddress.selectAll(); tvWebAddress.copy(); tvWebAddress.deselect() }
            }
        }
    }
    Connections {
        target: androidDisplay
        function onWebLinkRequested(address) {
            tvWebLinkDialog.address = address
            tvWebLinkDialog.open()
        }
    }
    Dialog {
        id: androidUpdateDialog
        objectName: "updateDialog"
        ContrastPopupBackground { popup: androidUpdateDialog }
        property var details: ({})
        property bool busy: false
        property real downloadedBytes: 0
        property real totalBytes: 0
        property string status: ""
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(window.width - 32, 520)
        height: Math.min(window.height - 56, 700)
        topPadding: 0
        bottomPadding: 0
        modal: true
        focus: true
        title: qsTr("Porn Fetch update")
        standardButtons: Dialog.Close
        onRejected: if (busy) backend.cancel_update()
        contentItem: ColumnLayout {
            spacing: 8
            ScrollView {
                id: androidUpdateScroll
                objectName: "androidUpdateScroll"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 0
                clip: true
                contentWidth: availableWidth
                rightPadding: ScrollBar.vertical.width + 4
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

                // Keep one scrollable document even on a short landscape screen.
                ColumnLayout {
                    width: Math.max(1, androidUpdateScroll.availableWidth)
                    spacing: 8
                    ProgressBar {
                        objectName: "androidUpdateProgressBar"
                        Layout.fillWidth: true
                        visible: androidUpdateDialog.busy || androidUpdateDialog.downloadedBytes > 0
                        from: 0
                        to: Math.max(1, androidUpdateDialog.totalBytes)
                        value: androidUpdateDialog.downloadedBytes
                        indeterminate: androidUpdateDialog.busy && androidUpdateDialog.totalBytes <= 0
                        Accessible.name: qsTr("Update download progress")
                    }
                    Label {
                        objectName: "androidUpdateProgressText"
                        Layout.fillWidth: true
                        visible: androidUpdateDialog.totalBytes > 0
                        text: qsTr("%1 / %2 MB")
                            .arg((androidUpdateDialog.downloadedBytes / 1000000).toFixed(1))
                            .arg((androidUpdateDialog.totalBytes / 1000000).toFixed(1))
                        horizontalAlignment: Text.AlignRight
                        Accessible.name: text
                    }
                    Label { Layout.fillWidth: true; visible: text !== ""; wrapMode: Text.Wrap; text: androidUpdateDialog.status; textFormat: Text.PlainText }
                    Label { Layout.fillWidth: true; wrapMode: Text.WordWrap; visible: appSettings.service_transport !== "direct"; text: torStatus.text }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        font.bold: true
                        text: androidUpdateDialog.details.version
                            ? qsTr("Version %1 is available").arg(androidUpdateDialog.details.version + " " + (androidUpdateDialog.details.channel || ""))
                            : qsTr("App updates")
                    }
                    Label { Layout.fillWidth: true; wrapMode: Text.Wrap; text: qsTr("Installed: %1").arg(backend.installed_release) }
                    Label {
                        objectName: "updateDownloadSizeText"
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        text: androidUpdateDialog.details.download_size > 0
                            ? qsTr("Download size: %1").arg((androidUpdateDialog.details.download_size / 1000000).toFixed(1) + " MB")
                            : qsTr("Download size: unavailable")
                    }
                    Label {
                        Layout.fillWidth: true
                        visible: text !== ""
                        wrapMode: Text.Wrap
                        text: androidUpdateDialog.details.entitlement_message || ""
                    }
                    UpdateNotes {
                        id: androidChangelogText
                        Layout.fillWidth: true
                        Layout.topMargin: 8
                    }
                    CheckBox {
                        objectName: "hideUpdatePromptsCheckBox"
                        Layout.fillWidth: true
                        text: qsTr("Don't show update dialogs again")
                        checked: !appSettings.update_prompts
                        onToggled: appSettings.update_prompts = !checked
                    }
                }
            }
            AppButton {
                objectName: "installUpdateButton"
                Layout.fillWidth: true
                text: androidUpdateDialog.details.install_allowed === true ? qsTr("Download and install update") : qsTr("Open release page ↗")
                enabled: !androidUpdateDialog.busy
                onClicked: {
                    if (androidUpdateDialog.details.install_allowed !== true) {
                        Qt.openUrlExternally(androidUpdateDialog.details.release_url || "https://pornfetch.to/download")
                        return
                    }
                    androidUpdateScroll.contentItem.contentY = androidUpdateScroll.contentItem.originY
                    androidUpdateDialog.busy = true
                    androidUpdateDialog.status = qsTr("Preparing verified download…")
                    backend.auto_update()
                }
            }
        }
    }
    Connections {
        target: backend
        function onUpdateAvailable(details) {
            if (androidUpdateDialog.busy || shutdownController.closing) return
            androidUpdateDialog.downloadedBytes = 0
            androidUpdateDialog.totalBytes = 0
            androidUpdateDialog.details = details
            androidUpdateDialog.busy = false
            androidUpdateDialog.status = ""
            androidChangelogText.loadNotes(details)
            androidUpdateScroll.contentItem.contentY = androidUpdateScroll.contentItem.originY
            if (startup.shouldShowUpdate(details.automatic) && !window.vehicleBlocked)
                androidUpdateDialog.open()
        }
        function onUpdateStatus(status) { androidUpdateDialog.status = status }
        function onUpdateProgress(current, total) { androidUpdateDialog.totalBytes = total; androidUpdateDialog.downloadedBytes = current }
        function onUpdateCheckStarted() {
            if (androidUpdateDialog.busy) return
            androidUpdateDialog.details = ({})
            androidChangelogText.clear()
            androidUpdateDialog.status = ""
            androidUpdateDialog.downloadedBytes = 0
            androidUpdateDialog.totalBytes = 0
        }
        function onUpdateFinished() { androidUpdateDialog.busy = false }
    }

}
