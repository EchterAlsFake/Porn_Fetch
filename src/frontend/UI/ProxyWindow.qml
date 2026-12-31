import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window
import QtQuick.Dialogs as Dialogs

Dialog {
    id: root
    background: Rectangle {
        color: Theme.surface
        radius: 16
        border.color: Theme.outline
        border.width: Theme.highContrast ? 2 : 1
    }
    readonly property bool androidLayoutMode: Qt.platform.os === "android"
                                              || (typeof androidLayout !== "undefined" && androidLayout)

    parent: Overlay.overlay
    anchors.centerIn: parent
    width: parent ? Math.max(0, Math.min(640, parent.width - 32)) : 0
    height: parent ? Math.max(0, Math.min(740, parent.height - 32)) : 0
    modal: true
    closePolicy: Popup.CloseOnEscape
    property var previousFocus: null
    onAboutToShow: previousFocus = root.parent.Window.window.activeFocusItem
    onOpened: hostField.forceActiveFocus()
    onClosed: {
        automaticTest.stop()
        resetWarning()
        backend.closeProxyEditor()
        var item = previousFocus
        Qt.callLater(function() {
            if (item) {
                item.focus = false
                item.forceActiveFocus(Qt.TabFocusReason)
            }
        })
    }
    standardButtons: Dialog.Close
    title: qsTr("Proxy connection")

    signal proxyTestRequested(string proxyUrl, bool verifySsl)
    signal proxyAccepted(string proxyUrl, bool verifySsl)
    signal proxyDisabled()

    property string testState: "idle"
    property string statusMessage: qsTr("Enter the proxy details below.")
    property string lastRequestedProxy: ""
    property bool lastTestVerifiedSsl: true
    property var stats: ({})
    property bool loadingFields: false
    property string certificateProxy: ""
    property bool customCertificate: false
    readonly property bool hasCertificate: certificateProxy === proxyUrl ? customCertificate
                                          : (appSettings.proxy === proxyUrl && !!appSettings.proxy_ca_file)
    LocalFileDialog {
        id: certificateFile
        title: qsTr("Choose a trusted proxy CA certificate")
        fileMode: Dialogs.FileDialog.OpenFile
        onFileChosen: function(file) {
            if (backend.selectProxyCertificate(root.proxyUrl, file)) {
                root.certificateProxy = root.proxyUrl
                root.customCertificate = true
                root.startTest(true)
            } else {
                root.showTestFailure(root.proxyUrl, qsTr("Choose a valid PEM certificate file up to 256 KiB."))
            }
        }
    }
    property bool exceptionPending: false

    function resetWarning() {
        if (exceptionPending) {
            backend.cancelProxyWarning()
            exceptionPending = false
        }
        if (warning.visible)
            warning.close()
    }

    readonly property string proxyUrl: buildProxyUrl()
    readonly property bool inputValid: validationMessage() === ""

    Connections {
        target: appSettings
        enabled: root.visible
        function onReloadClients() {
            if (root.testState === "testing" || root.testState === "success" || root.testState === "sslWarning") {
                root.invalidateTest()
                root.testState = "ready"
                root.statusMessage = qsTr("Connection settings changed. Test the proxy again.")
            }
        }
    }

    function buildProxyUrl() {
        var host = hostField.text.trim()
        if (host.indexOf(":") !== -1 && host.charAt(0) !== "[")
            host = "[" + host + "]"

        var authentication = ""
        if (authenticationCheck.checked) {
            authentication = encodeURIComponent(usernameField.text)
            if (passwordField.text.length > 0)
                authentication += ":" + encodeURIComponent(passwordField.text)
            authentication += "@"
        }

        return schemeBox.currentText + "://" + authentication + host + ":" + portField.text
    }

    function validationMessage() {
        var host = hostField.text.trim()
        var port = Number(portField.text)

        if (host.length === 0)
            return qsTr("Enter a proxy host.")
        if (/\s/.test(host))
            return qsTr("The host cannot contain whitespace.")
        if (/[\\/@?#]/.test(host))
            return qsTr("Enter only a hostname or IP address in the host field.")
        if (portField.text.length === 0 || !Number.isInteger(port) || port < 1 || port > 65535)
            return qsTr("Enter a port between 1 and 65535.")
        if (authenticationCheck.checked && usernameField.text.length === 0)
            return qsTr("Enter the authentication username.")
        return ""
    }

    function invalidateTest() {
        backend.cancelProxyTest()
        lastRequestedProxy = ""
        resetWarning()
        stats = ({})
    }

    function fieldsChanged() {
        if (loadingFields)
            return

        invalidateTest()
        if (inputValid) {
            testState = "ready"
            statusMessage = qsTr("Format looks valid. Waiting to test…")
            automaticTest.restart()
        } else {
            automaticTest.stop()
            testState = "invalid"
            statusMessage = validationMessage()
        }
    }

    function startTest(verifySsl) {
        automaticTest.stop()
        if (!inputValid) {
            testState = "invalid"
            statusMessage = validationMessage()
            return
        }

        if (verifySsl !== false)
            resetWarning()
        lastRequestedProxy = proxyUrl
        lastTestVerifiedSsl = verifySsl === undefined ? true : verifySsl
        testState = "testing"
        statusMessage = lastTestVerifiedSsl
                ? qsTr("Connecting through the proxy…")
                : qsTr("Connecting without SSL certificate verification…")
        stats = ({})
        proxyTestRequested(lastRequestedProxy, lastTestVerifiedSsl)
    }

    function showTestSuccess(testedProxy, result) {
        if (testedProxy !== lastRequestedProxy || testedProxy !== proxyUrl)
            return
        if (result.sslVerificationEnabled !== lastTestVerifiedSsl || (!lastTestVerifiedSsl && !exceptionPending))
            return
        stats = result
        testState = "success"
        statusMessage = result.sslVerificationEnabled
                ? qsTr("Proxy connection successful")
                : qsTr("Proxy connection successful, but SSL verification is disabled")
    }

    function showTestFailure(testedProxy, message) {
        if (testedProxy !== lastRequestedProxy || testedProxy !== proxyUrl)
            return
        stats = ({})
        testState = "error"
        statusMessage = message
    }

    function showSslWarning(testedProxy, message) {
        if (testedProxy !== lastRequestedProxy || testedProxy !== proxyUrl)
            return
        stats = ({})
        testState = "sslWarning"
        statusMessage = message
    }

    function openWithProxy(value) {
        loadingFields = true
        certificateProxy = ""
        loadProxyUrl(value || "")
        lastRequestedProxy = ""
        stats = ({})
        testState = inputValid ? "ready" : "idle"
        statusMessage = inputValid
                ? qsTr("Format looks valid. The proxy will be tested automatically.")
                : qsTr("Enter the proxy details below.")
        loadingFields = false
        open()
        if (inputValid)
            automaticTest.restart()
    }

    function loadProxyUrl(value) {
        schemeBox.currentIndex = 0
        hostField.text = ""
        portField.text = ""
        authenticationCheck.checked = false
        usernameField.text = ""
        passwordField.text = ""

        if (!value)
            return

        var schemeEnd = value.indexOf("://")
        if (schemeEnd < 1)
            return

        var scheme = value.substring(0, schemeEnd).toLowerCase()
        var schemeIndex = schemeBox.find(scheme)
        if (schemeIndex >= 0)
            schemeBox.currentIndex = schemeIndex

        var authority = value.substring(schemeEnd + 3).replace(/\/$/, "")
        var atIndex = authority.lastIndexOf("@")
        if (atIndex >= 0) {
            var credentials = authority.substring(0, atIndex)
            authority = authority.substring(atIndex + 1)
            var credentialSeparator = credentials.indexOf(":")
            authenticationCheck.checked = true
            try {
                usernameField.text = decodeURIComponent(
                            credentialSeparator >= 0
                            ? credentials.substring(0, credentialSeparator)
                            : credentials)
                passwordField.text = credentialSeparator >= 0
                        ? decodeURIComponent(credentials.substring(credentialSeparator + 1))
                        : ""
            } catch (error) {
                usernameField.text = credentials
                passwordField.text = ""
            }
        }

        if (authority.charAt(0) === "[") {
            var bracketEnd = authority.indexOf("]")
            hostField.text = bracketEnd >= 0
                    ? authority.substring(1, bracketEnd)
                    : authority
            portField.text = bracketEnd >= 0 && authority.charAt(bracketEnd + 1) === ":"
                    ? authority.substring(bracketEnd + 2)
                    : ""
        } else {
            var portSeparator = authority.lastIndexOf(":")
            hostField.text = portSeparator >= 0
                    ? authority.substring(0, portSeparator)
                    : authority
            portField.text = portSeparator >= 0
                    ? authority.substring(portSeparator + 1)
                    : ""
        }
    }

    Dialog {
        id: warning
        objectName: "proxyCertificateWarning"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(496, parent.width - 32)
        height: Math.min(implicitHeight, parent.height - 32)
        modal: true
        focus: true
        closePolicy: Popup.CloseOnEscape
        title: qsTr("Certificate warning")
        background: Rectangle {
            color: Theme.surface
            radius: 16
            border.color: Theme.outline
            border.width: Theme.highContrast ? 2 : 1
        }
        header: Label {
            leftPadding: warning.leftPadding
            topPadding: 18
            rightPadding: warning.rightPadding
            text: warning.title
            color: Theme.ink
            font.pixelSize: 22 * appSettings.font_size / 12
            font.bold: true
            wrapMode: Text.Wrap
        }
        property int seconds: 30
        onOpened: {
            acceptedRisk.checked = false
            seconds = 30
            root.exceptionPending = true
            backend.beginProxyWarning(root.proxyUrl)
            warningScroll.contentItem.contentY = 0
            keepChecks.forceActiveFocus()
        }
        onRejected: root.resetWarning()
        Timer {
            interval: 200
            repeat: true
            running: warning.opened && warning.seconds > 0
            onTriggered: warning.seconds = backend.proxyWarningSeconds(root.proxyUrl)
        }
        contentItem: ScrollView {
            id: warningScroll
            clip: true
            contentWidth: availableWidth
            implicitHeight: warningBody.implicitHeight
            rightPadding: 8
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                id: warningBody
                width: warningScroll.availableWidth
                spacing: 12
                Label {
                    Layout.fillWidth: true
                    font.bold: true
                    wrapMode: Text.Wrap
                    text: qsTr("Someone could read or change your downloads.")
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    text: qsTr("Without certificate checks, a proxy or someone on your network can impersonate a website, see what you watch, steal cookies or replace a file. Choose a trusted proxy if you are unsure.")
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    text: qsTr("This applies to the test and public media on this proxy. Saving the proxy keeps the exception after restart. Account and app services keep checking certificates. Change the proxy or restore verification to end the exception.")
                }
                AppCheckBox {
                    id: acceptedRisk
                    objectName: "proxyRiskAcknowledged"
                    Layout.fillWidth: true
                    Layout.minimumHeight: 48
                    text: qsTr("I understand and accept these risks.")
                }
                ProgressBar {
                    Layout.fillWidth: true
                    from: 0
                    to: 30
                    value: 30 - warning.seconds
                    Accessible.name: qsTr("Time to review the warning")
                }
                AppButton {
                    id: keepChecks
                    objectName: "keepCertificateChecks"
                    Layout.fillWidth: true
                    Layout.minimumHeight: 48
                    highlighted: true
                    background: Rectangle {
                        radius: 12
                        color: keepChecks.down ? Qt.darker(Theme.accent, 1.3) : Theme.accent
                        border.color: Theme.ink
                        border.width: keepChecks.visualFocus ? 2 : 0
                    }
                    text: qsTr("Keep verification on")
                    onClicked: warning.reject()
                }
                AppButton {
                    id: retry
                    objectName: "retryWithoutVerification"
                    contentItem: Label {
                        text: retry.text
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        wrapMode: Text.Wrap
                        color: retry.enabled ? Theme.ink : Theme.disabledInk
                    }
                    background: Rectangle {
                        color: retry.down ? Qt.alpha(Theme.ink, 0.1) : "transparent"
                        radius: 12
                        border.width: retry.visualFocus ? 2 : 1
                        border.color: retry.enabled ? Theme.ink : Theme.outline
                    }
                    Layout.fillWidth: true
                    Layout.minimumHeight: 48
                    enabled: warning.seconds === 0 && acceptedRisk.checked
                    text: warning.seconds > 0 ? qsTr("Wait %1 s to retry").arg(warning.seconds)
                                              : qsTr("Retry without verification")
                    onClicked: {
                        warning.accept()
                        root.startTest(false)
                    }
                }
            }
        }
    }

    Timer {
        id: automaticTest
        interval: 900
        repeat: false
        onTriggered: root.startTest()
    }

    contentItem: Pane {
        padding: root.androidLayoutMode ? 8 : 22
        background: Rectangle { color: Theme.surface }

        ScrollView {
            id: proxyScroll
            anchors.fill: parent
            clip: true
            contentWidth: availableWidth
        ColumnLayout {
            width: proxyScroll.availableWidth
            spacing: 14

            RowLayout {
                Layout.fillWidth: true
                Label {
                    Layout.fillWidth: true
                    text: root.testState === "success" ? root.statusMessage
                        : root.testState === "sslWarning" ? qsTr("Certificate verification failed.")
                        : root.testState === "error" ? qsTr("Proxy test failed.")
                        : root.testState === "testing" ? root.statusMessage
                        : qsTr("The connection test runs automatically after a short pause.")
                    color: Theme.ink
                    wrapMode: Text.Wrap
                }
                AppButton {
                    objectName: "viewProxyResult"
                    visible: root.testState === "success" || root.testState === "error" || root.testState === "sslWarning"
                    text: qsTr("View result")
                    onClicked: {
                        const scroll = proxyScroll.contentItem
                        scroll.contentY = Math.max(0, Math.min(scroll.contentHeight - scroll.height,
                                                             resultFrame.mapToItem(scroll.contentItem, 0, 0).y))
                        resultMessage.forceActiveFocus(Qt.TabFocusReason)
                    }
                }
            }

            GridLayout {
                Layout.fillWidth: true
                columns: root.width < 500 ? 1 : 2
                columnSpacing: 12
                rowSpacing: 10

                Label { text: qsTr("Protocol") }
                AppComboBox {
                    id: schemeBox
                    Accessible.name: qsTr("Proxy Protocol")
                    Layout.fillWidth: true
                    model: ["http", "https", "socks4", "socks4a", "socks5", "socks5h"]
                    onActivated: root.fieldsChanged()
                }

                Label { text: qsTr("Host") }
                AppTextField {
                    id: hostField
                    Accessible.name: qsTr("Proxy Host")
                    Accessible.description: qsTr("Enter the proxy hostname or IP address")
                    Layout.fillWidth: true
                    placeholderText: qsTr("proxy.example.com or 127.0.0.1")
                    onTextEdited: root.fieldsChanged()
                }

                Label { text: qsTr("Port") }
                AppTextField {
                    id: portField
                    Accessible.name: qsTr("Proxy Port")
                    Accessible.description: qsTr("Enter the proxy port number from 1 to 65535")
                    Layout.fillWidth: true
                    placeholderText: qsTr("8080")
                    inputMethodHints: Qt.ImhDigitsOnly
                    validator: IntValidator { bottom: 1; top: 65535 }
                    onTextEdited: root.fieldsChanged()
                }
            }

            AppCheckBox {
                id: authenticationCheck
                Accessible.name: qsTr("Proxy requires authentication")
                text: qsTr("Proxy requires authentication")
                onToggled: root.fieldsChanged()
            }

            GridLayout {
                Layout.fillWidth: true
                columns: root.width < 500 ? 1 : 2
                columnSpacing: 12
                rowSpacing: 10
                visible: authenticationCheck.checked

                Label { text: qsTr("Username") }
                AppTextField {
                    id: usernameField
                    Accessible.name: qsTr("Proxy Username")
                    Layout.fillWidth: true
                    onTextEdited: root.fieldsChanged()
                }

                Label { text: qsTr("Password") }
                AppTextField {
                    id: passwordField
                    Accessible.name: qsTr("Proxy Password")
                    Layout.fillWidth: true
                    echoMode: showPasswordCheck.checked ? TextInput.Normal : TextInput.Password
                    onTextEdited: root.fieldsChanged()
                }

                Item { Layout.preferredWidth: 1; Layout.preferredHeight: 1 }
                AppCheckBox {
                    id: showPasswordCheck
                    Accessible.name: qsTr("Show password")
                    text: qsTr("Show password")
                }
            }

            Label {
                Layout.fillWidth: true
                visible: schemeBox.currentText === "https"
                wrapMode: Text.Wrap
                text: qsTr("Only import a certificate from a trusted proxy operator. It applies to this HTTPS proxy only. Website trust stays unchanged.")
            }
            AppButton {
                Layout.fillWidth: true
                Layout.minimumHeight: 48
                visible: schemeBox.currentText === "https"
                enabled: root.inputValid && root.testState !== "testing"
                text: root.hasCertificate ? qsTr("Remove proxy certificate") : qsTr("Import proxy certificate…")
                onClicked: {
                    if (root.hasCertificate) {
                        backend.selectProxyCertificate(root.proxyUrl, "")
                        root.certificateProxy = root.proxyUrl
                        root.customCertificate = false
                        root.startTest(true)
                    } else {
                        certificateFile.open()
                    }
                }
            }

            Frame {
                id: resultFrame
                Layout.fillWidth: true
                padding: 14

                contentItem: ColumnLayout {
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true

                        BusyIndicator {
                            visible: root.testState === "testing"
                            running: visible
                            Layout.preferredWidth: 28
                            Layout.preferredHeight: 28
                        }

                        Label {
                            id: resultMessage
                            Layout.fillWidth: true
                            text: root.statusMessage
                            textFormat: Text.PlainText
                            wrapMode: Text.WordWrap
                            font.bold: root.testState === "success"
                            color: Theme.ink
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 7
                        visible: root.testState === "success"

                        Repeater {
                            model: [
                                [qsTr("Time to first byte"), (root.stats.responseTimeMs || 0) + " ms"],
                                [qsTr("Connection time"), (root.stats.connectionTimeMs || 0) + " ms"],
                                [qsTr("Download speed (estimate)"), root.stats.connectionSpeedMbps == null
                                    ? qsTr("Unavailable") : Number(root.stats.connectionSpeedMbps).toLocaleString(Qt.locale(), "f", 2) + " Mbps"],
                                [qsTr("Certificate checks"), !root.stats.sslVerificationEnabled ? qsTr("Verification disabled")
                                    : root.stats.sslVerified ? qsTr("Verified") : qsTr("Not verified")],
                                [qsTr("HTTP status"), root.stats.statusCode || "–"],
                                [qsTr("Proxy server IP"), root.stats.remoteIp || "–"]
                            ]
                            delegate: RowLayout {
                                required property var modelData
                                Layout.fillWidth: true
                                spacing: 12
                                Label {
                                    Layout.fillWidth: true
                                    Layout.preferredWidth: 1
                                    text: modelData[0]
                                    wrapMode: Text.Wrap
                                    color: Theme.muted
                                }
                                Label {
                                    Layout.fillWidth: true
                                    Layout.preferredWidth: 1
                                    text: modelData[1]
                                    textFormat: Text.PlainText
                                    horizontalAlignment: Text.AlignRight
                                    wrapMode: Text.Wrap
                                    font.bold: true
                                }
                            }
                        }
                    }
                }
            }

            Item { Layout.fillHeight: true }

            GridLayout {
                Layout.fillWidth: true
                columns: root.width < 500 ? 1 : 2

                AppButton {
                    objectName: "reviewCertificateWarning"
                    Layout.columnSpan: parent.columns
                    Layout.fillWidth: true
                    visible: root.testState === "sslWarning"
                    text: qsTr("Review certificate risks…")
                    onClicked: warning.open()
                }

                AppButton {
                    Layout.fillWidth: true
                    Accessible.name: qsTr("Disable proxy")
                    text: qsTr("Disable proxy")
                    onClicked: {
                        root.proxyDisabled()
                        root.close()
                    }
                }

                AppButton {
                    Layout.fillWidth: true
                    Accessible.name: qsTr("Test again")
                    text: qsTr("Test again")
                    enabled: root.inputValid && root.testState !== "testing"
                    onClicked: root.startTest(true)
                }

                AppButton {
                    objectName: "useTestedProxy"
                    Layout.columnSpan: parent.columns
                    text: root.lastTestVerifiedSsl ? qsTr("Use proxy") : qsTr("Save unverified proxy")
                    enabled: root.testState === "success" && root.lastRequestedProxy === root.proxyUrl
                    Layout.fillWidth: true
                    highlighted: true
                    onClicked: {
                        root.proxyAccepted(root.proxyUrl, root.lastTestVerifiedSsl)
                        // The backend reports a rejected save synchronously.
                        if (root.testState !== "error")
                            root.close()
                    }
                }
            }
        }
        }
    }
}
