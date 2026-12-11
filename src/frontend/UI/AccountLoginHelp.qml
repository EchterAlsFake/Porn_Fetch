import QtQuick
import QtQuick.Controls

HelpButton {
    property string provider: ""
    property bool usesCookieHeader: false
    property bool usesSessionTokens: false
    property bool usesAccountCredentials: false
    property bool browserImportAvailable: false

    property bool browserMethod: false
    text: qsTr("Sign-in help")
    Accessible.name: text

    readonly property string manualHelp: usesCookieHeader && provider === "RedGIFs"
        ? qsTr("Sign in to RedGIFs. In your browser’s developer tools, open Storage or Application, then Cookies for auth2.redgifs.com. Paste refresh_token=value using the value from that cookie.")
        : usesCookieHeader
        ? qsTr("Sign in to %1 in your browser. Open Developer Tools, choose Network, and reload the page. Copy the Cookie request header from the %1 page and paste it here.").arg(provider)
        : usesSessionTokens
        ? qsTr("%1: sign in on the website in a browser. In Developer Tools, open Application or Storage, then Cookies. Copy session_token and session_token_auth into the matching fields. On Android, you can obtain both tokens from your desktop browser.").arg(provider)
        : usesAccountCredentials
          ? qsTr("%1: enter your account email address and password.").arg(provider)
          : ""
    readonly property string browserHelp: browserImportAvailable
        ? qsTr("To import cookies, first sign in to %1 in Chrome, Firefox, Edge, Brave, Opera, Vivaldi, Safari or LibreWolf. Then return here and reuse the sign-in. Your operating system may ask for keychain access. If import fails, try closing the browser. If the session expires, sign in on the website again.").arg(provider)
        : qsTr("Automatic browser-cookie import is available on desktop only.")
    helpText: [browserMethod ? browserHelp : manualHelp,
               (browserMethod || usesSessionTokens || usesCookieHeader) && qsTr("Login cookies identify your signed-in session. Treat them like a password and keep them private.")]
              .filter(Boolean).join("\n\n")
}
