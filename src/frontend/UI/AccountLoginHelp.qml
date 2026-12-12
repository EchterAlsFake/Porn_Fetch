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
        : usesCookieHeader && provider === "XNXX"
        ? qsTr("Sign in to XNXX. In Developer Tools, open Network and reload the page. Paste the Cookie header from www.xnxx.com including session_token and session_token_auth. Local lists need video links or IDs from that browser.")
        : usesCookieHeader && provider === "YouJizz"
        ? qsTr("Sign in to YouJizz and open Developer Tools. Under Application or Storage, open Cookies for www.youjizz.com. Paste token=value using the value of the token cookie. Watch history also needs yjHistory from Session Storage.")
        : usesCookieHeader && provider === "Beeg"
        ? qsTr("Sign in to Beeg. In your browser’s developer tools, open Application or Storage and select Cookies for auth.beeg.com. Paste refreshToken=value using the value of that cookie.")
        : usesCookieHeader
        ? qsTr("Sign in to %1 in your browser. Open Developer Tools, choose Network, and reload the page. Copy the Cookie request header from the %1 page and paste it here.").arg(provider)
        : usesSessionTokens
        ? qsTr("%1: sign in on the website in a browser. In Developer Tools, open Application or Storage, then Cookies. Copy session_token and session_token_auth into the matching fields. On Android, you can obtain both tokens from your desktop browser.").arg(provider)
        : usesAccountCredentials
          ? qsTr("%1: enter your account email address and password.").arg(provider)
          : ""
    readonly property string browserHelp: browserImportAvailable && provider === "XNXX"
        ? qsTr("Sign in to XNXX in Brave, Chrome, Edge, Opera or Vivaldi to read liked videos and watch history. Other browsers can supply cookies, and you can paste links for local lists.")
        : browserImportAvailable && provider === "YouJizz"
        ? qsTr("Sign in to YouJizz in your desktop browser and keep the tab open. Brave, Chrome, Edge, Opera and Vivaldi can also supply tab history. With other browsers, paste yjHistory from Session Storage after connecting.")
        : browserImportAvailable
        ? qsTr("To import cookies, first sign in to %1 in Chrome, Firefox, Edge, Brave, Opera, Vivaldi, Safari or LibreWolf. Then return here and reuse the sign-in. Your operating system may ask for keychain access. If import fails, try closing the browser. If the session expires, sign in on the website again.").arg(provider)
        : qsTr("Automatic browser-cookie import is available on desktop only.")
    helpText: [browserMethod ? browserHelp : manualHelp,
               browserImportAvailable && !browserMethod && qsTr("Alternatively, choose Reuse browser sign-in from the connection menu to use an existing browser session."),
               qsTr("If the site asks for verification, complete it in your browser and try again."),
               qsTr("Save sign-in encrypts session cookies on this device. Your provider password is never saved. Manage connection → Disconnect locally removes the local session. Use the website to revoke access elsewhere."),
               (browserMethod || usesSessionTokens || usesCookieHeader) && qsTr("Login cookies identify your signed-in session. Treat them like a password and keep them private.")]
              .filter(Boolean).join("\n\n")
}
