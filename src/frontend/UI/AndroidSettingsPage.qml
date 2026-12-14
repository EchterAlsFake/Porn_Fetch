import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Dialogs as Dialogs
import QtQuick.Layouts

Pane {
    id: root
    readonly property bool mediaTor: appSettings.service_transport === "tor_all"
    readonly property bool remoteDns: mediaTor || /^(https?|socks4a|socks5h):\/\//i.test(appSettings.proxy)
    padding: 0
    property int section: -1
    readonly property bool tablet: width >= 740
    readonly property int activeSection: section < 0 ? 0 : section
    readonly property color textColor: Theme.ink
    readonly property color mutedColor: Theme.muted
    readonly property int gutter: tablet ? 24 : 16
    readonly property var titles: [qsTr("Downloads"), qsTr("Performance"), qsTr("Privacy & network"),
                                   qsTr("Appearance"), qsTr("System & data"), qsTr("License")]
    readonly property var subtitles: [qsTr("Video options and saved files"), qsTr("Download speed and request limits"),
                                      qsTr("Anonymous mode, Tor and proxy"), qsTr("Theme, text size and language"),
                                      qsTr("Notifications, updates and reset"), qsTr("Premium access")]

    function goBack() {
        if (!tablet && section >= 0) {
            section = -1
            return true
        }
        return false
    }

    background: Rectangle { color: Theme.settingsCanvas }

    component ToggleRow: RowLayout {
        id: row
        property string label: ""
        property string helpText: ""
        property string detail: ""
        property bool value: false
        signal changed(bool selected)
        Layout.fillWidth: true
        spacing: 12
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            TapHandler { onTapped: row.changed(!row.value) }
            Label {
                Layout.fillWidth: true
                text: row.label
                color: root.textColor
                wrapMode: Text.Wrap
            }
            Label {
                Layout.fillWidth: true
                visible: row.detail !== ""
                text: row.detail
                color: root.mutedColor
                font.pixelSize: 12 * appSettings.font_size / 12
                wrapMode: Text.Wrap
            }
        }
        SettingsHelp { visible: row.helpText !== ""; helpText: row.helpText }
        Switch {
            Layout.minimumHeight: Theme.carMode ? 64 : 48
            Layout.minimumWidth: Theme.carMode ? 64 : 0
            checked: row.value
            Accessible.name: row.label
            Accessible.description: row.detail || row.helpText
            onToggled: row.changed(checked)
        }
    }

    component NumberRow: GridLayout {
        id: row
        property string label: ""
        property string helpText: ""
        property int number: 0
        property int minimum: 0
        property int maximum: 9999
        signal changed(int number)
        Layout.fillWidth: true
        columns: width < 310 * appSettings.font_size / 12 ? 1 : 2
        columnSpacing: 8
        rowSpacing: 0
        RowLayout {
            Layout.fillWidth: true
            Label {
                Layout.fillWidth: true
                text: row.label
                color: root.textColor
                wrapMode: Text.Wrap
            }
            SettingsHelp { visible: row.helpText !== ""; helpText: row.helpText }
        }
        AppSpinBox {
            Layout.preferredWidth: 132
            Layout.fillWidth: row.columns === 1
            from: row.minimum
            to: row.maximum
            value: row.number
            editable: true
            Accessible.name: row.label
            onValueModified: row.changed(value)
        }
    }

    component ChoiceRow: ColumnLayout {
        id: row
        property string label: ""
        property string helpText: ""
        property var choices: []
        property int selected: 0
        property var allowed: null
        signal chosen(int index)
        Layout.fillWidth: true
        spacing: 4
        RowLayout {
            Layout.fillWidth: true
            Label { Layout.fillWidth: true; text: row.label; color: root.textColor; wrapMode: Text.Wrap }
            SettingsHelp { visible: row.helpText !== ""; helpText: row.helpText }
        }
        AppComboBox {
            id: choiceCombo
            Layout.fillWidth: true
            model: row.choices
            currentIndex: row.selected
            Accessible.name: row.label
            delegate: ItemDelegate {
                id: choiceDelegate
                required property var modelData
                required property int index
                width: choiceCombo.width
                enabled: !row.allowed || row.allowed(index)
                contentItem: RowLayout {
                    spacing: 8
                    Label {
                        Layout.fillWidth: true
                        text: String(choiceDelegate.modelData)
                        color: choiceDelegate.enabled ? root.textColor : root.mutedColor
                        verticalAlignment: Text.AlignVCenter
                    }
                    Image {
                        source: "qrc:/images/graphics/lock.png"
                        visible: row.allowed && !row.allowed(choiceDelegate.index)
                        Layout.preferredWidth: 16
                        Layout.preferredHeight: 16
                        fillMode: Image.PreserveAspectFit
                        Layout.alignment: Qt.AlignVCenter
                    }
                }
            }
            onActivated: {
                if (row.allowed && !row.allowed(currentIndex)) {
                    currentIndex = Qt.binding(function() { return row.selected })
                    return
                }
                row.chosen(currentIndex)
            }
        }
    }

    component TextRow: ColumnLayout {
        id: row
        property string label: ""
        property string helpText: ""
        property string value: ""
        property bool locked: false
        signal submitted(string value)
        Layout.fillWidth: true
        spacing: 4
        RowLayout {
            Layout.fillWidth: true
            Label { Layout.fillWidth: true; text: row.label; color: root.textColor; wrapMode: Text.Wrap }
            SettingsHelp { visible: row.helpText !== ""; helpText: row.helpText }
        }
        AppTextField {
            Layout.fillWidth: true
            text: row.value
            readOnly: row.locked
            Accessible.name: row.label
            onEditingFinished: {
                if (!row.locked && text.trim() !== "") row.submitted(text.trim())
            }
        }
    }

    component DefaultQuality: ChoiceRow {
        label: qsTr("Default quality"); helpText: AppStrings.videoQualityHelp
        choices: [qsTr("Best available"), qsTr("Middle quality"), qsTr("Lowest quality"), "2160p", "1440p", "1080p", "720p",
                  "540p", "480p", "360p", "250p", "240p", "144p"]
        selected: appSettings.quality
        allowed: function(index) {
            return bridge.isPremium || [0, 1, 3, 4, 5].indexOf(index) === -1
        }
        onChosen: function(index) { backend.set_default_quality(index) }
    }

    ProxyWindow {
        id: proxyWindow
        onProxyTestRequested: function(proxyUrl, verifySsl) { backend.testProxy(proxyUrl, verifySsl) }
        onProxyAccepted: function(proxyUrl, verifySsl) { backend.applyProxy(proxyUrl, verifySsl) }
        onProxyDisabled: backend.applyProxy("", true)
    }
    Connections {
        target: backend
        function onProxyTestSucceeded(proxyUrl, stats) { proxyWindow.showTestSuccess(proxyUrl, stats) }
        function onProxyTestFailed(proxyUrl, message) { proxyWindow.showTestFailure(proxyUrl, message) }
        function onProxySslError(proxyUrl, message) { proxyWindow.showSslWarning(proxyUrl, message) }
    }

    Dialogs.FileDialog {
        id: licenseFileDialog
        title: qsTr("Import license file")
        nameFilters: [qsTr("All files (*)"), qsTr("License files (*.license *.lic *.json)")]
        onAccepted: bridge.installFromPath(selectedFile.toString())
    }

    Dialogs.FolderDialog {
        id: outputFolderDialog
        title: qsTr("Choose where to save videos")
        onAccepted: backend.set_android_output_folder(selectedFolder.toString())
    }

    readonly property string currentOutputFolderName: {
        var folder = appSettings.android_output_folder
        if (!folder || folder.trim() === "") return qsTr("App storage")
        if (folder === "mediastore:Download/Porn Fetch") return qsTr("Downloads/Porn Fetch")
        var decoded = decodeURIComponent(folder).replace(/\/+$/, "")
        if (decoded.indexOf("/storage/emulated/0/") !== -1) {
            return decoded.substring(decoded.indexOf("/storage/emulated/0/") + 20)
        }
        if (decoded.indexOf(":") !== -1) {
            var afterColon = decoded.substring(decoded.lastIndexOf(":") + 1)
            if (afterColon.length > 0) return afterColon
        }
        var parts = decoded.split("/")
        return parts[parts.length - 1] || qsTr("Selected folder")
    }

    function outputFolderName() {
        return root.currentOutputFolderName
    }

    component CategoryRow: SettingsDestination {
        required property int sectionIndex
        text: root.titles[sectionIndex]
        detail: root.subtitles[sectionIndex]
        highlighted: root.tablet && root.activeSection === sectionIndex
        showArrow: !root.tablet
        icon.source: "qrc:/images/graphics/" + ["settings/video.svg", "settings/gauge.svg", "settings/shield.svg",
                                               "settings/palette.svg", "settings/settings.svg", "lock.png"][sectionIndex]
        onClicked: root.section = sectionIndex
    }

    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: root.gutter
        anchors.rightMargin: root.gutter
        anchors.topMargin: 8
        spacing: root.tablet ? 24 : 0

        ScrollView {
            id: categoryScroll
            visible: root.tablet || root.section < 0
            Layout.preferredWidth: root.tablet ? Math.min(root.width * 0.34, 340) : 0
            Layout.fillWidth: !root.tablet
            Layout.minimumWidth: 0
            Layout.fillHeight: true
            contentWidth: availableWidth
            clip: true

            ColumnLayout {
                width: categoryScroll.availableWidth
                spacing: 20

                SettingsGroup {
                    visible: !root.tablet
                    heading: qsTr("Download defaults")
                    DefaultQuality {}
                    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.settingsDivider }
                    SettingsDestination {
                        text: appSettings.anonymous_mode ? qsTr("Choose download folder") : qsTr("Save videos to")
                        detail: appSettings.anonymous_mode ? "" : root.currentOutputFolderName
                        icon.source: "qrc:/images/graphics/download.svg"
                        showArrow: true
                        leftPadding: 0
                        rightPadding: 0
                        onClicked: outputFolderDialog.open()
                    }
                }
                AppButton {
                    id: cleanupButton
                    objectName: "cleanupButton"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.minimumHeight: 48
                    highlighted: true
                    enabled: !backend.cleanupBusy
                    text: backend.cleanupBusy ? qsTr("Cleanup in progress…") : qsTr("Free up space")
                    Accessible.description: qsTr("Clear temporary files")
                    onClicked: backend.clear_temporary_files()
                }
                SettingsGroup {
                    heading: qsTr("Preferences")
                    inset: 4
                    rowSpacing: 0
                    CategoryRow { sectionIndex: 0; divider: true }
                    CategoryRow { sectionIndex: 3; divider: true }
                    CategoryRow { sectionIndex: 2 }
                }
                SettingsGroup {
                    heading: qsTr("Application")
                    inset: 4
                    rowSpacing: 0
                    CategoryRow { sectionIndex: 1; divider: true }
                    CategoryRow { sectionIndex: 4; divider: true }
                    CategoryRow { sectionIndex: 5 }
                }
                Item { Layout.preferredHeight: 4 }
            }
        }

        ColumnLayout {
            visible: root.tablet || root.section >= 0
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 8

            RowLayout {
                visible: root.tablet
                Layout.fillWidth: true
                Layout.preferredHeight: visible ? 52 : 0
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 0
                    Label {
                        Layout.fillWidth: true
                        text: root.titles[root.activeSection]
                        color: root.textColor
                        font.pixelSize: 21 * appSettings.font_size / 12
                        font.bold: true
                        elide: Text.ElideRight
                    }
                    Label {
                        Layout.fillWidth: true
                        text: root.subtitles[root.activeSection]
                        color: root.mutedColor
                        font.pixelSize: 12 * appSettings.font_size / 12
                        elide: Text.ElideRight
                    }
                }
            }

            Label {
                objectName: "settingsRestartNotice"
                Layout.fillWidth: true
                visible: typeof noticeCenter !== "undefined" && noticeCenter.restartRequired
                text: qsTr("Restart Porn Fetch to apply your changed settings.")
                font.bold: true
                color: root.textColor
                wrapMode: Text.Wrap
            }

            ScrollView {
                id: detailScroll
                Layout.fillWidth: true
                Layout.fillHeight: true
                contentWidth: availableWidth
                clip: true
                Loader {
                    id: sectionLoader
                    onLoaded: detailScroll.contentItem.contentY = 0
                    width: detailScroll.availableWidth
                    sourceComponent: [downloadsSection, performanceSection, privacySection,
                                      appearanceSection, systemSection, licenseSection][root.activeSection]
                }
            }
        }
    }

    Component {
        id: downloadsSection
        ColumnLayout {
            width: sectionLoader.width
            spacing: 20
            SettingsGroup {
                heading: qsTr("Video preferences")
                DefaultQuality {}
                ChoiceRow {
                    label: qsTr("Model videos"); helpText: AppStrings.modelVideosHelp
                    choices: [qsTr("Both"), qsTr("Uploaded"), qsTr("Featured")]
                    selected: appSettings.model_videos
                    onChosen: function(index) { appSettings.model_videos = index }
                }
                NumberRow {
                    label: qsTr("Maximum results"); helpText: AppStrings.resultLimitHelp
                    number: appSettings.result_limit
                    maximum: 5000
                    onChanged: function(number) { appSettings.result_limit = number }
                }
                ToggleRow {
                    label: qsTr("Prefer content language"); helpText: AppStrings.strictEnforcementHelp
                    detail: qsTr("Use website page text to request titles in your chosen language. This can be slower.")
                    value: appSettings.strict_enforcement
                    onChanged: function(selected) { appSettings.strict_enforcement = selected }
                }
            }
            SettingsGroup {
                heading: qsTr("Files")
                ToggleRow {
                    label: qsTr("Write metadata"); helpText: AppStrings.writeMetadataHelp
                    value: appSettings.write_metadata
                    onChanged: function(selected) { appSettings.write_metadata = selected }
                }
                ToggleRow {
                    label: qsTr("Skip existing files"); helpText: AppStrings.skipExistingFilesHelp
                    value: appSettings.skip_existing_files
                    onChanged: function(selected) { appSettings.skip_existing_files = selected }
                }
                SettingsDestination {
                    text: qsTr("Save completed videos to")
                    detail: root.currentOutputFolderName
                    showArrow: true
                    icon.source: "qrc:/images/graphics/download.svg"
                    onClicked: outputFolderDialog.open()
                }
                AppButton {
                    Layout.fillWidth: true
                    visible: backend.android_shared_downloads_available === true
                    text: qsTr("Use shared Downloads/Porn Fetch")
                    onClicked: backend.use_android_shared_downloads()
                }
                AppButton {
                    Layout.fillWidth: true
                    visible: Qt.platform.os !== "android" && appSettings.android_output_folder !== ""
                    text: qsTr("Use app storage")
                    flat: true
                    onClicked: appSettings.android_output_folder = ""
                }

            }
            Item { Layout.preferredHeight: 14 }
        }
    }

    Component {
        id: performanceSection
        ColumnLayout {
            width: sectionLoader.width
            spacing: 20
            SettingsGroup {
                heading: qsTr("Download speed")
                NumberRow { label: qsTr("Parallel downloads"); helpText: AppStrings.parallelDownloadsHelp; number: appSettings.parallel_downloads; minimum: 1; maximum: bridge.isPremium ? 20 : 1; onChanged: function(n) { backend.set_parallel_downloads(n) } }
                NumberRow { label: qsTr("Download workers"); helpText: AppStrings.downloadWorkersHelp; number: appSettings.download_workers; minimum: 1; maximum: 64; onChanged: function(n) { appSettings.download_workers = n } }
                TextRow {
                    label: qsTr("Speed limit (MB/s, 0 for unlimited)"); helpText: AppStrings.speedLimitHelp
                    value: String(appSettings.speed_limit)
                    onSubmitted: function(value) {
                        var speed = Number(value)
                        if (isFinite(speed) && speed >= 0 && speed <= 100) appSettings.speed_limit = speed
                    }
                }
            }
            SettingsGroup {
                heading: qsTr("Requests")
                NumberRow { label: qsTr("Retries"); helpText: AppStrings.retriesHelp; number: appSettings.retries; maximum: 30; onChanged: function(n) { appSettings.retries = n } }
                NumberRow { label: qsTr("Timeout in seconds"); helpText: AppStrings.timeoutHelp; number: appSettings.timeout; minimum: 1; maximum: 600; onChanged: function(n) { appSettings.timeout = n } }
                NumberRow { label: qsTr("Delay between requests"); helpText: AppStrings.networkDelayHelp; number: appSettings.network_delay; maximum: 120; onChanged: function(n) { appSettings.network_delay = n } }
                NumberRow { label: qsTr("Processing delay"); helpText: AppStrings.processingDelay; number: appSettings.processing_delay; maximum: 100; onChanged: function(n) { appSettings.processing_delay = n } }
                NumberRow { label: qsTr("Video requests at once"); helpText: AppStrings.videosConcurrencyHelp; number: appSettings.videos_concurrency; minimum: 1; maximum: 100; onChanged: function(n) { appSettings.videos_concurrency = n } }
                NumberRow { label: qsTr("Page requests at once"); helpText: AppStrings.pagesConcurrencyHelp; number: appSettings.pages_concurrency; minimum: 1; maximum: 100; onChanged: function(n) { appSettings.pages_concurrency = n } }
            }
            Item { Layout.preferredHeight: 14 }
        }
    }

    Component {
        id: privacySection
        ColumnLayout {
            width: sectionLoader.width
            spacing: 20
            SettingsGroup {
                heading: qsTr("Privacy")
                ToggleRow {
                    label: qsTr("Anonymous mode"); helpText: AppStrings.anonymousModeHelp
                    detail: qsTr("Hide titles and private information in the app.")
                    value: appSettings.anonymous_mode
                    onChanged: function(selected) { appSettings.anonymous_mode = selected }
                }
                ToggleRow {
                    label: qsTr("Share private errors and sampled lookup times")
                    detail: qsTr("Basic and Full both send the duration of 1% of successful metadata lookups to my GlitchTip server. Timings exclude video URLs.")
                    helpText: backend.errorReportDisclosure
                    value: appSettings.enable_logging
                    onChanged: function(selected) { appSettings.set_error_reporting_consent(selected) }
                }
            }
            SettingsGroup {
                heading: qsTr("Report details")
                ToggleRow {
                    label: qsTr("Include filtered Python tracebacks")
                    detail: qsTr("Full reports add file names, functions and line numbers. Both levels exclude video URLs and exception messages.")
                    helpText: backend.errorReportDisclosure
                    enabled: appSettings.enable_logging
                    value: appSettings.error_reporting_full_traceback
                    onChanged: function(selected) { appSettings.error_reporting_full_traceback = selected }
                }
            }
            SettingsGroup {
                heading: qsTr("Connection protection")
                PostQuantumSettings { Layout.fillWidth: true }
                ToggleRow {
                    label: qsTr("Try Encrypted Client Hello (ECH)")
                    helpText: AppStrings.encryptedCHHelp
                    enabled: !root.remoteDns && !appSettings.require_ech
                    value: !root.remoteDns && (appSettings.require_ech || appSettings.encrypted_ch)
                    onChanged: function(v) { appSettings.encrypted_ch = v }
                }
                ToggleRow {
                    label: qsTr("Require ECH for media")
                    helpText: AppStrings.requireEchHelp
                    enabled: !root.mediaTor
                    value: appSettings.require_ech && !root.mediaTor
                    onChanged: function(v) { appSettings.require_ech = v }
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    color: root.textColor
                    text: AppStrings.echStatus(root.mediaTor, appSettings.require_ech, appSettings.proxy,
                                               appSettings.encrypted_ch, appSettings.dns_over_https || appSettings.pq_mode === "strict")
                }
                ToggleRow {
                    label: qsTr("DNS over HTTPS")
                    helpText: AppStrings.dnsOverHTTPSHelp
                    enabled: !root.mediaTor && !appSettings.require_ech && appSettings.pq_mode !== "strict"
                    value: !root.mediaTor && (appSettings.require_ech || appSettings.pq_mode === "strict" || appSettings.dns_over_https)
                    onChanged: function(v) { appSettings.dns_over_https = v }
                }
                DnsProviders { Layout.fillWidth: true; remoteDns: root.remoteDns }
                TorRouting { Layout.fillWidth: true }
                AppButton {
                    Layout.fillWidth: true
                    text: appSettings.proxy ? qsTr("Configure proxy") : qsTr("Set up proxy")
                    onClicked: proxyWindow.openWithProxy(appSettings.proxy)
                }
                NetworkCheck { Layout.fillWidth: true }
            }
            Item { Layout.preferredHeight: 14 }
        }
    }

    Component {
        id: appearanceSection
        ColumnLayout {
            width: sectionLoader.width
            spacing: 20
            SettingsGroup {
                heading: qsTr("Theme")
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Repeater {
                        model: [qsTr("Light"), qsTr("Dark")]
                        delegate: AppButton {
                            id: scheme
                            required property int index
                            required property string modelData
                            Layout.fillWidth: true
                            Layout.preferredWidth: 1
                            Layout.minimumHeight: Theme.carMode ? 64 : 48
                            text: modelData
                            checked: appSettings.dark_mode === (index === 1)
                            Accessible.role: Accessible.RadioButton
                            Accessible.checked: checked
                            onClicked: appSettings.dark_mode = index === 1
                            contentItem: Label {
                                color: Theme.ink
                                text: scheme.text
                                font.weight: scheme.checked ? Font.DemiBold : Font.Normal
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                            }
                            background: Rectangle {
                                radius: 8
                                color: scheme.checked || scheme.down ? Qt.alpha(Theme.accent, 0.18) : "transparent"
                                border.color: scheme.visualFocus ? Theme.ink : scheme.checked ? Theme.accent : Theme.settingsDivider
                                border.width: scheme.checked || scheme.visualFocus ? 2 : 1
                            }
                        }
                    }
                    SettingsHelp { helpText: AppStrings.darkModeHelp }
                }
                LightThemeBrightness { Layout.fillWidth: true }
                ChoiceRow {
                    label: qsTr("Accent color"); helpText: AppStrings.accentColorHelp
                    choices: [qsTr("Indigo"), qsTr("Red"), qsTr("Green"), qsTr("Orange"), qsTr("Purple")]
                    selected: Math.max(0, ["#6366f1", "#f44336", "#4caf50", "#ff9800", "#9c27b0"].indexOf(appSettings.accent_color))
                    onChosen: function(index) { appSettings.accent_color = ["#6366f1", "#f44336", "#4caf50", "#ff9800", "#9c27b0"][index] }
                }
            }
            SettingsGroup {
                heading: qsTr("Accessibility")
                ToggleRow { label: qsTr("High contrast"); value: appSettings.high_contrast; onChanged: function(v) { appSettings.high_contrast = v } }
                ToggleRow { label: qsTr("Reduce motion"); value: appSettings.reduced_motion; onChanged: function(v) { appSettings.reduced_motion = v } }
                ToggleRow {
                    label: qsTr("Car layout")
                    detail: qsTr("Larger controls for Android head units that do not identify themselves as cars. Vehicle restriction monitoring is available only on Android Automotive OS.")
                    value: appSettings.car_controls
                    onChanged: function(v) { appSettings.car_controls = v }
                }
                ToggleRow {
                    label: qsTr("Activity glow")
                    detail: qsTr("Show a glowing border while the app is busy.")
                    value: appSettings.activity_glow_enabled
                    onChanged: function(v) { appSettings.activity_glow_enabled = v }
                }
                NumberRow { label: qsTr("Text size"); helpText: AppStrings.fontSizeHelp; number: appSettings.font_size; minimum: 8; maximum: 32; onChanged: function(n) { appSettings.font_size = n } }
            }
            SettingsGroup {
                heading: qsTr("Language")
                GuiLanguageSelector { Layout.fillWidth: true }
                Label { text: qsTr("Content language") }
                ContentLanguageComboBox { Layout.fillWidth: true }
            }
            Item { Layout.preferredHeight: 14 }
        }
    }

    Component {
        id: systemSection
        ColumnLayout {
            width: sectionLoader.width
            spacing: 20
            SettingsGroup {
                heading: qsTr("App behavior")
                ToggleRow {
                    label: qsTr("System notifications when the app is inactive"); helpText: AppStrings.systemNotificationsHelp
                    value: appSettings.system_notifications
                    onChanged: function(v) { appSettings.system_notifications = v }
                }
                Label {
                    Layout.fillWidth: true
                    text: typeof systemNotifier !== "undefined" ? systemNotifier.status : ""
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
                AppButton {
                    text: qsTr("Open system notification settings")
                    implicitHeight: 48
                    visible: Qt.platform.os === "android" || Qt.platform.os === "ios"
                    onClicked: systemNotifier.open_settings()
                }
                ToggleRow { label: qsTr("Reduce repeated error announcements"); helpText: AppStrings.supressErrors; value: appSettings.supress_errors; onChanged: function(v) { appSettings.supress_errors = v } }
                ToggleRow { label: qsTr("Use system proxy settings"); helpText: AppStrings.trustEnvironmentHelp; value: appSettings.trust_environment; onChanged: function(v) { appSettings.trust_environment = v } }
                ToggleRow { label: qsTr("Debug mode"); helpText: AppStrings.debugModeHelp; value: appSettings.debug_mode; onChanged: function(v) { appSettings.debug_mode = v } }
            }
            SettingsGroup {
                heading: qsTr("Maintenance")
                UpdateChannelSelector {}
                ToggleRow { label: qsTr("Check for updates at startup"); value: appSettings.update_checks; onChanged: function(v) { appSettings.update_checks = v } }
                ToggleRow { label: qsTr("Show a dialog when an update is available"); value: appSettings.update_prompts; onChanged: function(v) { appSettings.update_prompts = v } }
                AppButton { Layout.fillWidth: true; text: qsTr("Check for app updates"); onClicked: backend.check_for_updates() }
                AppButton { Layout.fillWidth: true; text: qsTr("Reset settings"); onClicked: backend.reset_pornfetch() }
            }
            Item { Layout.preferredHeight: 14 }
        }
    }

    Component {
        id: licenseSection
        ColumnLayout {
            width: sectionLoader.width
            spacing: 20
            SettingsGroup {
                heading: bridge.isValid ? qsTr("Premium active")
                         : bridge.state === "reactivation_required" ? qsTr("Reactivation required") : qsTr("No active license")
                description: bridge.reason
                GuestLicenseCheck {}
                Label {
                    Layout.fillWidth: true
                    visible: Boolean(bridge.isValid && bridge.licenseExpiresAt !== "")
                    text: qsTr("Premium license expires: %1").arg(bridge.licenseExpiresAt)
                    color: root.mutedColor
                    wrapMode: Text.Wrap
                }
                Label {
                    Layout.fillWidth: true
                    visible: Boolean(bridge.isValid)
                    text: qsTr("Machine Limit: 10 devices")
                    color: root.mutedColor
                    wrapMode: Text.Wrap
                }
                Label {
                    Layout.fillWidth: true
                    visible: Boolean(bridge.isValid && bridge.permitExpiresAt !== "")
                    text: qsTr("Offline Permit Expires: %1").arg(bridge.permitExpiresAt)
                    color: root.mutedColor
                    wrapMode: Text.Wrap
                }
                Label {
                    Layout.fillWidth: true
                    visible: Boolean(bridge.isValid && bridge.nextCheckAt !== "")
                    text: qsTr("Next Online Check: %1").arg(bridge.nextCheckAt)
                    color: root.mutedColor
                    wrapMode: Text.Wrap
                }
                AppButton {
                    Layout.fillWidth: true
                    text: qsTr("Import license file")
                    onClicked: licenseFileDialog.open()
                }
                Label {
                    Layout.fillWidth: true
                    text: qsTr("You can also paste the contents of your license file here. A file picker is not required.")
                    wrapMode: Text.WordWrap
                    color: root.mutedColor
                }
                TextArea {
                    id: licenseText
                    objectName: "androidLicenseText"
                    Layout.fillWidth: true
                    Layout.preferredHeight: 120
                    placeholderText: qsTr("License file contents")
                    Accessible.name: placeholderText
                    wrapMode: TextEdit.WrapAnywhere
                    inputMethodHints: Qt.ImhNoPredictiveText | Qt.ImhNoAutoUppercase | Qt.ImhSensitiveData
                }
                AppButton {
                    Layout.fillWidth: true
                    text: qsTr("Import pasted license")
                    enabled: licenseText.text.trim().length > 0 && !bridge.busy
                    onClicked: {
                        bridge.installFromText(licenseText.text.trim())
                        licenseText.clear()
                        Qt.inputMethod.hide()
                    }
                }
                AppButton {
                    Layout.fillWidth: true
                    text: qsTr("Refresh license (updates offline permit)")
                    enabled: !bridge.busy
                    onClicked: bridge.refresh()
                }
                AppButton {
                    Layout.fillWidth: true
                    visible: bridge.isValid
                    text: qsTr("Deactivate license (frees 1 of 10 machine seats)")
                    enabled: !bridge.busy
                    onClicked: bridge.deactivate()
                }
                Label {
                    Layout.fillWidth: true
                    visible: bridge.isValid
                    text: qsTr("Lifetime Premium costs €29.99 once for up to 10 active installations. Every future Porn Fetch update and feature I release is included. Future development has no guaranteed duration. Activation and periodic online validation are required. If I permanently close the licensing service, I will provide an offline unlock before closure. Deactivating frees an installation slot.")
                    color: root.mutedColor
                    font.pixelSize: 11 * appSettings.font_size / 12
                    wrapMode: Text.Wrap
                }
            }
            SettingsGroup {
                heading: qsTr("Production license")
                description: qsTr("Pay €29.99 once for permanent Premium, including all future versions. No subscription or paid renewal.")
                AppButton {
                    Layout.fillWidth: true
                    text: qsTr("Get lifetime Premium")
                    onClicked: Qt.openUrlExternally("https://pornfetch.to/")
                }
            }
            Item { Layout.preferredHeight: 14 }
        }
    }
}
