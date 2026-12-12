# Remember an account on this device

After signing in, open **Accounts → Save sign-in**. Choose an unlock method for that provider. Porn Fetch encrypts the session cookies locally. The provider password stays out of the saved session.

To connect your YouPorn account, choose **Accounts → YouPorn**. Desktop users can reuse a browser sign-in. On desktop or mobile, the manual sign-in accepts the Cookie request header from your own signed-in YouPorn page. **Favorites** and **Watch history** load videos directly. Choose **Browse** under **Collections** or **Subscriptions**, select a list or creator, then choose **Load videos**. Downloads use the public media client.

| Unlock method | What you need |
| --- | --- |
| Face ID or Touch ID | An iPhone or iPad with a device passcode and enrolled biometrics. Changing the enrolled biometrics invalidates the saved key. |
| Android device unlock | A device with hardware-enforced key authorization. Android 11 and later can use a strong biometric or the system screen lock. Earlier supported releases use biometrics. |
| PIN and system credential store | An 8–16 digit PIN and access to Windows Credential Manager, macOS Keychain or the Linux Secret Service. The vault also needs a random secret stored there. |
| PIN and TPM | A Windows or Linux PC with TPM 2.0. Choose an 8–16 digit PIN. Linux also needs the distribution’s `tpm2-tools` and access to `/dev/tpmrm0`. |
| FIDO2 security key | On desktop, connect a security key supporting user verification and the `hmac-secret` extension. Enroll a PIN or biometric on the key first. Enrollment can request two touches. |
| Passphrase | Choose a passphrase of at least 15 characters. This option also works on devices without compatible hardware. |

A compatible YubiKey can derive the encryption key when you authorize it. The stock Flipper Zero U2F app cannot perform this operation. The independent Flipper FIDO2 app lists the required features, but physical compatibility with Porn Fetch has not been verified. [Yubico PRF documentation](https://developers.yubico.com/WebAuthn/Concepts/PRF_Extension/) · [Flipper U2F](https://docs.flipper.net/zero/u2f) · [Flipper FIDO2 app](https://github.com/Dospacite/flipperzero-fido2)

Saved accounts start locked. Opening **Accounts** shows the last selected locked account or the first locked account available. Device unlock starts automatically. For a PIN or passphrase, enter it in the focused field. Each provider has its own saved session.

Choose **Can’t unlock? Use credentials instead** to sign in temporarily without changing the saved session. Providers that use cookies or tokens offer **Sign in another way**. **End temporary session** returns you to the locked account.

**Unlock account** authorizes local decryption and checks the session with the provider. **Lock account** clears the active client session. Mobile also locks remembered accounts when the OS suspends the app. A network failure leaves the saved session available to retry.

If a session expires, you lose the unlock method, or you want to change methods, choose **Manage connection → Disconnect locally**, sign in to the provider again and save the new session. Disconnecting removes the local copy. To revoke the website session everywhere, use the provider’s own session controls.

Encryption protects a copied vault file while the account is locked. Malware running with access to the unlocked app can still use its active session. Cookies in the browser you originally signed in with have their own protection.
