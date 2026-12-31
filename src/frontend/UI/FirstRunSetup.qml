import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Dialogs as Dialogs
import QtQuick.Layouts

Dialog {
    id: root
    objectName: "firstRunSetup"
    required property var settings
    required property string licenseText
    required property string reportDisclosure
    property bool keyboardNavigation: true
    onKeyboardNavigationChanged: if (visible) resetScroll()
    property bool fullScreen: false
    property bool requireOutputFolder: Qt.platform.os === "android"
    readonly property bool sharedDownloadsAvailable: requireOutputFolder && backend.android_shared_downloads_available === true
    property var steps: []
    property string saveError: ""
    Connections {
        target: root.settings
        enabled: root.active
        function onSaveFailed(message) { root.saveError = message }
    }
    property int currentIndex: 0
    property int reportingChoice: -1
    property bool importAfterSetup: false
    readonly property string step: steps.length ? steps[currentIndex] : ""
    readonly property bool active: !settings.smoke_test && (!settings.setup_completed || visible)
    readonly property bool compactHeight: height < 480
    readonly property real textScale: Math.max(1, font.pointSize / 12)
    readonly property string stepTitle: step === "license" ? qsTr("Review the license")
        : step === "offer" ? qsTr("Choose how you use Porn Fetch")
        : step === "reporting" ? qsTr("Make error reporting your choice")
        : step === "ukraine" ? qsTr("A personal message from me")
        : step === "finish" ? qsTr("Finish setup") : qsTr("Choose where your videos are saved")
    readonly property bool canContinue: step === "license" ? acceptLicense.checked
        : step === "reporting" ? reportingChoice >= 0
        : step === "folder" ? !!settings.android_output_folder : true
    signal finished()
    signal quitRequested()

    function begin() {
        if (settings.smoke_test || settings.setup_completed) return false
        if (opened) return true
        saveError = ""
        importAfterSetup = false
        currentIndex = 0
        var pending = []
        if (!settings.license_accepted) pending.push("license")
        if (!settings.license_offer_seen) pending.push("offer")
        if (!settings.error_reporting_decided) pending.push("reporting")
        if ((fullScreen || requireOutputFolder) && !settings.ukraine_message_seen) pending.push("ukraine")
        if (requireOutputFolder && !settings.android_output_folder) pending.push("folder")
        steps = pending
        if (!steps.length) {
            if (settings.finish_setup(requireOutputFolder)) {
                finished()
                return false
            }
            // All answers are durable. Only the completion marker needs a retry.
            steps = ["finish"]
        }
        open()
        return true
    }

    function advance() {
        if (!visible || settings.setup_completed || !canContinue) return
        saveError = ""
        if (step === "license" && !settings.accept_application_license(licenseText)) return
        if (step === "offer" && !settings.mark_license_offer_seen()) return
        if (step === "reporting" && !settings.set_error_reporting_options(reportingChoice !== 0, reportingChoice === 2)) return
        if (step === "ukraine" && !settings.mark_ukraine_message_seen()) return
        if (currentIndex + 1 < steps.length) {
            currentIndex += 1
        } else if (settings.finish_setup(requireOutputFolder)) {
            close()
            finished()
        }
    }

    function resetScroll() {
        Qt.callLater(function() {
            if (!root.visible) return
            pageScroll.contentItem.contentY = 0
            if (root.keyboardNavigation) readerFocus.forceActiveFocus(Qt.TabFocusReason)
            else root.contentItem.forceActiveFocus(Qt.OtherFocusReason)
        })
    }

    // Keep the remote inside this modal, skipping unavailable choices. Moving
    // focus across reporting options must never select one implicitly.
    function navigationItems() {
        var items = [discoveryButton, pageScroll, ownerButton, buyLicenseButton,
            reportsOff, reportsBasic, reportsFull, disclosureToggle,
            chooseFolderButton, sharedDownloadsButton, acceptLicense, backButton, continueButton]
        return items.filter(function(item) { return item.visible && item.enabled })
    }

    function moveFocus(item, direction) {
        var items = navigationItems()
        var index = items.indexOf(item)
        var target = items[(index + direction + items.length) % items.length]
        // ScrollView is a focus scope and otherwise restores its last child,
        // which can now belong to a hidden setup step.
        if (target === pageScroll) readerFocus.forceActiveFocus(Qt.TabFocusReason)
        else target.forceActiveFocus(Qt.TabFocusReason)
    }

    function revealControl(item) {
        if (!item.activeFocus) return
        Qt.callLater(function() {
            var flick = pageScroll.contentItem
            var ancestor = item.parent
            while (ancestor && ancestor !== flick.contentItem) ancestor = ancestor.parent
            if (!item.activeFocus || !ancestor) return
            var y = item.mapToItem(flick.contentItem, 0, 0).y
            var target = flick.contentY
            if (y < target) target = y
            else if (y + item.height > target + flick.height) target = y + item.height - flick.height
            flick.contentY = Math.max(0, Math.min(target, flick.contentHeight - flick.height))
        })
    }

    function scrollPage(amount) {
        var flick = pageScroll.contentItem
        var target = Math.max(0, Math.min(flick.contentY + amount, flick.contentHeight - flick.height))
        if (Math.abs(target - flick.contentY) < 1) return false
        flick.contentY = target
        return true
    }

    function activationKey(key) {
        // Qt maps Android DPAD_CENTER to Enter; a hardware Enter is Return.
        return key === Qt.Key_Enter || key === Qt.Key_Return || key === Qt.Key_Select || key === Qt.Key_Space
    }

    function navigationPressed(event, item) {
        if (event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)) return
        if (activationKey(event.key) || event.key === Qt.Key_Back || event.key === Qt.Key_Escape) {
            event.accepted = true // Activate on release, ignoring held-key repeats.
        } else if (event.key === Qt.Key_Up || event.key === Qt.Key_Down) {
            var direction = event.key === Qt.Key_Up ? -1 : 1
            if (item !== pageScroll || !scrollPage(direction * 72 * textScale)) moveFocus(item, direction)
            event.accepted = true
        } else if (event.key === Qt.Key_Left || event.key === Qt.Key_Right || event.key === Qt.Key_F11 || event.key === Qt.Key_F12
                   || event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab) {
            var backwards = event.key === Qt.Key_Left || event.key === Qt.Key_F12 || event.key === Qt.Key_Backtab
                || (event.key === Qt.Key_Tab && (event.modifiers & Qt.ShiftModifier))
            moveFocus(item, backwards ? -1 : 1)
            event.accepted = true
        } else if (item === pageScroll && (event.key === Qt.Key_PageUp || event.key === Qt.Key_PageDown)) {
            scrollPage((event.key === Qt.Key_PageUp ? -1 : 1) * pageScroll.height * 0.85)
            event.accepted = true
        }
    }

    function navigationReleased(event, item) {
        if (event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)) return
        if (activationKey(event.key)) {
            event.accepted = true
            if (event.isAutoRepeat) return
            if (item === pageScroll) moveFocus(item, 1)
            else item.click()
        } else if (event.key === Qt.Key_Back || event.key === Qt.Key_Escape) {
            event.accepted = true
            if (event.isAutoRepeat) return
            if (currentIndex) currentIndex -= 1
            else backButton.forceActiveFocus(Qt.TabFocusReason)
        }
    }
    onCurrentIndexChanged: {
        saveError = ""
        resetScroll()
    }
    onSaveErrorChanged: if (saveError && visible) resetScroll()
    onAboutToShow: resetScroll()
    onOpened: resetScroll()
    // Keep the footer usable when a large desktop font is restored on a phone.
    font.pointSize: Math.min(settings.font_size, Math.max(16, Math.floor(width / 30)))
    Material.theme: settings.dark_mode ? Material.Dark : Material.Light
    Material.accent: Theme.accent
    Material.foreground: Theme.ink
    palette.text: Theme.ink
    palette.buttonText: Theme.ink
    palette.windowText: Theme.ink
    palette.highlight: Theme.accent
    palette.highlightedText: Theme.selectionInk
    palette.disabled.text: Theme.disabledInk
    palette.disabled.buttonText: Theme.disabledInk
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: fullScreen ? parent.width : Math.min(900, parent.width - 32)
    height: fullScreen ? parent.height : Math.min(820, parent.height - 32)
    margins: 0
    topInset: 0; bottomInset: 0; leftInset: 0; rightInset: 0
    padding: compactHeight ? 14 : width < 480 ? 20 : 32
    leftPadding: padding + (fullScreen ? parent.SafeArea.margins.left : 0)
    rightPadding: padding + (fullScreen ? parent.SafeArea.margins.right : 0)
    topPadding: padding + (fullScreen ? parent.SafeArea.margins.top : 0)
    bottomPadding: 12 + (fullScreen ? parent.SafeArea.margins.bottom : 0)
    modal: true
    focus: true
    closePolicy: Popup.NoAutoClose
    title: qsTr("Set up Porn Fetch")
    z: 1000
    background: Rectangle {
        color: Theme.background
        radius: root.fullScreen ? 0 : 18
        border.width: root.fullScreen ? 0 : root.settings.high_contrast ? 2 : 1
        border.color: root.settings.high_contrast ? Theme.ink : Theme.outline
    }

    header: ColumnLayout {
        spacing: root.compactHeight ? 6 : 10
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: root.leftPadding
            Layout.rightMargin: root.rightPadding
            Layout.topMargin: root.topPadding
            Label {
                visible: root.availableWidth >= implicitWidth + counter.implicitWidth + (discoveryButton.visible ? 68 : 16)
                text: qsTr("PORN FETCH")
                color: Theme.accentText(Theme.background)
                font.bold: true
                font.letterSpacing: 2
                font.pixelSize: 12 * root.textScale
            }
            Item { Layout.fillWidth: true }
            Label {
                id: counter
                Layout.maximumWidth: root.availableWidth - (discoveryButton.visible ? 56 : 0)
                wrapMode: Text.Wrap
                objectName: "setupStepCounter"
                text: qsTr("Setup %1 of %2").arg(root.currentIndex + 1).arg(root.steps.length)
                color: Theme.muted
                font.pixelSize: 12 * root.textScale
            }
            ToolButton {
                id: discoveryButton
                objectName: "ukraineDiscoveryButton"
                visible: root.step === "ukraine"
                Layout.preferredWidth: 44
                Layout.preferredHeight: 44
                hoverEnabled: true
                text: "✦"
                Accessible.name: qsTr("A small surprise")
                Accessible.description: qsTr("Open a surprise in your browser.")
                ToolTip.visible: hovered || activeFocus
                ToolTip.text: qsTr("Curious?")
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                Keys.onPressed: event => root.navigationPressed(event, discoveryButton)
                Keys.onReleased: event => root.navigationReleased(event, discoveryButton)
                contentItem: Label {
                    text: discoveryButton.text
                    color: Theme.accent
                    font.pixelSize: 24
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    Accessible.ignored: true
                }
                background: Rectangle {
                    color: discoveryButton.down ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.24)
                        : discoveryButton.hovered ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.12) : Theme.surface
                    radius: 12
                    border.width: discoveryButton.visualFocus ? 2 : 1
                    border.color: discoveryButton.visualFocus || discoveryButton.hovered ? Theme.accent : Theme.outline
                }
                onClicked: Qt.openUrlExternally("https://www.youtube.com/watch?v=lV9q901vS6o")
            }
        }
        ProgressBar {
            Layout.fillWidth: true
            Layout.leftMargin: root.leftPadding
            Layout.rightMargin: root.rightPadding
            from: 0; to: Math.max(1, root.steps.length)
            value: root.currentIndex + 1
            Accessible.name: qsTr("Setup progress")
        }
    }

    contentItem: ColumnLayout {
        id: setupBody
        Keys.onPressed: event => root.navigationPressed(event, pageScroll)
        Keys.onReleased: event => root.navigationReleased(event, pageScroll)
        spacing: 12
        SmoothScrollView {
            id: pageScroll
            objectName: "setupPageScroll"
            padding: 10
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            clip: true
            activeFocusOnTab: true
            Keys.onPressed: event => root.navigationPressed(event, pageScroll)
            Keys.onReleased: event => root.navigationReleased(event, pageScroll)
            SetupFocusRing { control: pageScroll }
            Item {
                id: readerFocus
                objectName: "setupTextReader"
                parent: pageScroll
            }
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                id: pageBody
                width: pageScroll.availableWidth
                spacing: 14
                Label {
                    Layout.fillWidth: true
                    text: root.stepTitle
                    color: Theme.ink
                    font.pixelSize: (root.width < 480 || root.compactHeight ? 23 : 30) * root.textScale
                    font.weight: Font.DemiBold
                    wrapMode: Text.Wrap
                    Accessible.role: Accessible.Heading
                }
                Label {
                    Layout.fillWidth: true
                    visible: root.step === "license" && !root.compactHeight
                    text: qsTr("A one-time setup for this device. Your choices are saved, and this setup will not appear again after you finish. You can change reporting and storage in Settings.")
                    color: Theme.muted
                    font.pixelSize: 13 * root.textScale
                    wrapMode: Text.Wrap
                }
                Label {
                    objectName: "setupSaveError"
                    Layout.fillWidth: true
                    visible: root.saveError.length > 0
                    text: root.saveError
                    color: Theme.ink
                    font.bold: true
                    wrapMode: Text.Wrap
                    Accessible.role: Accessible.AlertMessage
                }
                Rectangle {
                    visible: root.step === "license"
                    Layout.fillWidth: true
                    implicitHeight: licenseBody.contentHeight + 32
                    color: Theme.surface
                    radius: 10
                    border.color: Theme.outline
                    TextEdit {
                        id: licenseBody
                        objectName: "setupLicenseText"
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                        height: contentHeight
                        text: root.licenseText
                        textFormat: TextEdit.PlainText
                        readOnly: true
                        activeFocusOnTab: false
                        Keys.onPressed: event => root.navigationPressed(event, pageScroll)
                        Keys.onReleased: event => root.navigationReleased(event, pageScroll)
                        selectByMouse: true
                        wrapMode: TextEdit.Wrap
                        color: Theme.ink
                        font.pixelSize: 14 * root.textScale
                        Accessible.name: qsTr("Full application license")
                    }
                }
                Label {
                    visible: root.step === "offer"
                    Layout.fillWidth: true
                    text: qsTr("Free plan · Up to %1p and the first %2 videos per channel or playlist.")
                        .arg(root.settings.free_maximum_quality).arg(root.settings.free_collection_preview)
                    font.bold: true
                    wrapMode: Text.Wrap
                }
                SetupButton {
                    id: ownerButton
                    objectName: "setupOwnerButton"
                    visible: root.step === "offer" && !root.fullScreen && !root.requireOutputFolder
                    text: qsTr("I have a license")
                    onClicked: { root.importAfterSetup = true; root.advance() }
                }
                LicenseOfferContent {
                    settings: root.settings
                    visible: root.step === "offer"
                    Layout.fillWidth: true
                }
                SetupButton {
                    id: buyLicenseButton
                    objectName: "setupBuyLicenseButton"
                    visible: root.step === "offer"
                    Layout.fillWidth: true
                    text: qsTr("Get a license")
                    onClicked: Qt.openUrlExternally("https://pornfetch.to")
                }
                ColumnLayout {
                    visible: root.step === "reporting"
                    Layout.fillWidth: true
                    spacing: 12
                    ButtonGroup { id: reportOptions }
                    ReportOption {
                        id: reportsOff
                        objectName: "setupReportsOff"
                        Layout.fillWidth: true
                        text: qsTr("Off · No reports or timing samples")
                        ButtonGroup.group: reportOptions
                        checked: root.reportingChoice === 0
                        onClicked: root.reportingChoice = 0
                    }
                    ReportOption {
                        id: reportsBasic
                        objectName: "setupReportsBasic"
                        Layout.fillWidth: true
                        text: qsTr("Basic · Error details and timing samples for 1% of successful lookups")
                        ButtonGroup.group: reportOptions
                        checked: root.reportingChoice === 1
                        onClicked: root.reportingChoice = 1
                    }
                    Label {
                        Layout.fillWidth: true
                        text: qsTr("App/OS information, error type, operation and provider or quality. No video URLs, exception messages, local paths or Python tracebacks.")
                        color: Theme.muted
                        wrapMode: Text.Wrap
                    }
                    ReportOption {
                        id: reportsFull
                        objectName: "setupReportsFull"
                        Layout.fillWidth: true
                        text: qsTr("Full · Adds filtered tracebacks. Reports can identify you. Includes timing samples for 1% of successful lookups.")
                        ButtonGroup.group: reportOptions
                        checked: root.reportingChoice === 2
                        onClicked: root.reportingChoice = 2
                    }
                    Label {
                        Layout.fillWidth: true
                        text: qsTr("Tracebacks include file names, functions and line numbers. Reports exclude video URLs and exception messages. Timing samples exclude provider names.")
                        color: Theme.muted
                        wrapMode: Text.Wrap
                    }
                    Label {
                        Layout.fillWidth: true
                        text: qsTr("All choices let you use the app. You can change your choice later in Settings.")
                        color: Theme.ink
                        wrapMode: Text.Wrap
                    }
                    SetupButton {
                        id: disclosureToggle
                        objectName: "setupDisclosureToggle"
                        Layout.fillWidth: true
                        checkable: true
                        text: checked ? qsTr("Hide full reporting disclosure") : qsTr("How reports are sent, stored and deleted")
                        Accessible.description: qsTr("Expand the full error-reporting disclosure")
                    }
                    Label {
                        visible: disclosureToggle.checked
                        Layout.fillWidth: true
                        text: root.reportDisclosure
                        textFormat: Text.PlainText
                        color: Theme.muted
                        wrapMode: Text.Wrap
                    }
                }
                ColumnLayout {
                    visible: root.step === "ukraine"
                    Layout.fillWidth: true
                    spacing: 16
                    RowLayout {
                        Layout.fillWidth: true
                        Image {
                            source: "qrc:/images/graphics/ukraine_flag.svg"
                            Layout.preferredWidth: 48
                            Layout.preferredHeight: 32
                        }
                        Label {
                            Layout.fillWidth: true
                            text: qsTr("I stand with Ukraine.")
                            color: Theme.ink
                            font.bold: true
                            font.pixelSize: 22 * root.textScale
                            wrapMode: Text.Wrap
                        }
                    }
                    UkraineMessageContent { settings: root.settings; Layout.fillWidth: true }
                }
                ColumnLayout {
                    visible: root.step === "folder"
                    Layout.fillWidth: true
                    spacing: 18
                    Label {
                        Layout.fillWidth: true
                        text: qsTr("Choose a shared folder so you can open your completed videos in a player or file manager.")
                        color: Theme.ink
                        font.bold: true
                        wrapMode: Text.Wrap
                    }
                    SetupButton {
                        id: chooseFolderButton
                        objectName: "setupChooseFolderButton"
                        Layout.fillWidth: true
                        text: root.settings.android_output_folder ? qsTr("Choose another folder") : qsTr("Choose output folder")
                        onClicked: folderPicker.open()
                    }
                    Label {
                        objectName: "setupFolderStatus"
                        Layout.fillWidth: true
                        text: root.settings.android_output_folder
                            ? qsTr("Folder selected. Completed videos will be saved there automatically.")
                            : qsTr("Choose an output folder to finish setup.")
                        color: root.settings.android_output_folder ? Theme.accentText(Theme.background) : Theme.ink
                        wrapMode: Text.Wrap
                    }
                    Label {
                        Layout.fillWidth: true
                        text: qsTr("Without an output folder, videos stay in Android's private app directory. Your normal file manager and other apps cannot open them there; accessing that directory generally requires root. You need to choose a different folder before using the downloader.")
                        color: Theme.muted
                        wrapMode: Text.Wrap
                    }
                    Label {
                        Layout.fillWidth: true
                        text: qsTr("In the system picker, open or create a folder and allow Porn Fetch to use it. The permission is saved for future launches. Cancelling keeps you on this page.")
                        color: Theme.muted
                        wrapMode: Text.Wrap
                    }
                    Label {
                        visible: root.sharedDownloadsAvailable
                        Layout.fillWidth: true
                        text: qsTr("If this device does not support a folder picker, use shared Downloads/Porn Fetch instead. Completed files will be available to other apps and remain after uninstalling Porn Fetch.")
                        color: Theme.muted
                        wrapMode: Text.Wrap
                    }
                    SetupButton {
                        id: sharedDownloadsButton
                        objectName: "setupSharedDownloadsButton"
                        visible: root.sharedDownloadsAvailable
                        Layout.fillWidth: true
                        text: qsTr("Use shared Downloads/Porn Fetch")
                        onClicked: {
                            root.saveError = ""
                            backend.use_android_shared_downloads()
                        }
                    }
                }
            }
        }
        AppCheckBox {
            id: acceptLicense
            parent: root.compactHeight ? pageBody : setupBody
            onActiveFocusChanged: root.revealControl(acceptLicense)
            objectName: "setupAcceptLicenseCheckBox"
            visible: root.step === "license"
            Layout.fillWidth: true
            text: qsTr("I have read and accept the Porn Fetch Source-Available License 1.0.")
            Keys.onPressed: event => root.navigationPressed(event, acceptLicense)
            Keys.onReleased: event => root.navigationReleased(event, acceptLicense)
            SetupFocusRing { control: acceptLicense }
            contentItem: Label {
                text: acceptLicense.text
                leftPadding: acceptLicense.indicator.width + acceptLicense.spacing
                color: Theme.ink
                wrapMode: Text.Wrap
                verticalAlignment: Text.AlignVCenter
            }
        }
    }

    component SetupFocusRing: Rectangle {
        required property Item control
        parent: control
        anchors.fill: parent
        z: 10
        objectName: "setupFocusRing"
        visible: (root.keyboardNavigation || control.visualFocus)
            && (control === pageScroll ? readerFocus.activeFocus || licenseBody.activeFocus : control.activeFocus)
        color: "transparent"
        radius: 6
        border.width: 3
        border.color: Theme.accent
    }

    component SetupButton: AppButton {
        id: control
        Layout.minimumHeight: 48
        contentItem: Label {
            text: control.text
            wrapMode: Text.Wrap
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            color: !control.enabled ? Theme.disabledInk : control.highlighted ? Theme.selectionInk : Theme.ink
        }
        Keys.onPressed: event => root.navigationPressed(event, control)
        Keys.onReleased: event => root.navigationReleased(event, control)
        onActiveFocusChanged: root.revealControl(control)
        SetupFocusRing { control: control }
    }

    component ReportOption: RadioButton {
        id: control
        Keys.onPressed: event => root.navigationPressed(event, control)
        Keys.onReleased: event => root.navigationReleased(event, control)
        onActiveFocusChanged: root.revealControl(control)
        SetupFocusRing { control: control }
        contentItem: Label {
            text: control.text
            font: control.font
            color: Theme.ink
            leftPadding: control.indicator.width + control.spacing
            wrapMode: Text.Wrap
            verticalAlignment: Text.AlignVCenter
        }
    }

    Dialogs.FolderDialog {
        id: folderPicker
        objectName: "setupFolderPicker"
        title: qsTr("Choose where to save videos")
        onAccepted: {
            root.saveError = ""
            const error = backend.set_android_output_folder(selectedFolder.toString())
            if (error) root.saveError = error
        }
        onVisibleChanged: if (!visible && root.visible) Qt.callLater(function() {
            if (root.keyboardNavigation && !root.saveError) chooseFolderButton.forceActiveFocus(Qt.TabFocusReason)
        })
    }

    footer: ColumnLayout {
        spacing: 8
        GridLayout {
            id: actions
            columns: backButton.implicitWidth + continueButton.implicitWidth + 2 * columnSpacing > root.availableWidth ? 1 : 3
            Layout.fillWidth: true
            Layout.leftMargin: root.leftPadding
            Layout.rightMargin: root.rightPadding
            Layout.topMargin: 10
            Layout.bottomMargin: root.bottomPadding
            SetupButton {
                id: backButton
                Layout.fillWidth: actions.columns === 1
                objectName: "setupBackButton"
                text: root.currentIndex ? qsTr("Back") : root.step === "license" ? qsTr("Decline and exit") : qsTr("Exit setup")
                onClicked: root.currentIndex ? root.currentIndex -= 1 : root.quitRequested()
            }
            Item { visible: actions.columns > 1; Layout.fillWidth: true }
            SetupButton {
                id: continueButton
                Layout.fillWidth: actions.columns === 1
                objectName: "setupContinueButton"
                text: root.step === "finish" ? qsTranslate("CreatorsPage", "Try again")
                    : root.currentIndex === root.steps.length - 1 ? qsTr("Finish setup")
                    : root.step === "offer" ? qsTr("Continue free") : qsTr("Continue")
                enabled: root.canContinue
                highlighted: true
                onClicked: { if (root.step === "offer") root.importAfterSetup = false; root.advance() }
            }
        }
    }
}
