import QtQuick

ProxyWindow {
    id: dialog
    objectName: "proxyWindow"
    onProxyTestRequested: (proxyUrl, verifySsl) => backend.testProxy(proxyUrl, verifySsl)
    onProxyAccepted: (proxyUrl, verifySsl) => backend.applyProxy(proxyUrl, verifySsl)
    onProxyDisabled: backend.applyProxy("", true)

    Connections {
        target: backend
        function onProxyTestSucceeded(proxyUrl, stats) { dialog.showTestSuccess(proxyUrl, stats) }
        function onProxyTestFailed(proxyUrl, message) { dialog.showTestFailure(proxyUrl, message) }
        function onProxySslError(proxyUrl, message) { dialog.showSslWarning(proxyUrl, message) }
    }
}
