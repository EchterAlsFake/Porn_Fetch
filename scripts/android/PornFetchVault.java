package org.kivy.android;

import android.app.Activity;
import android.hardware.biometrics.BiometricManager;
import android.hardware.biometrics.BiometricPrompt;
import android.hardware.fingerprint.FingerprintManager;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Build;
import android.os.CancellationSignal;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyInfo;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import org.json.JSONObject;

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.security.KeyStore;
import java.util.Arrays;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.GCMParameterSpec;

/** Same-UID, memory-only bridge to Android's per-use authenticated Keystore cipher. */
public final class PornFetchVault {
    private static volatile Activity owner;
    private static LocalServerSocket server;

    @SuppressWarnings("deprecation")
    private static boolean available(Activity activity) {
        if (Build.VERSION.SDK_INT >= 30)
            return activity.getSystemService(BiometricManager.class).canAuthenticate(
                BiometricManager.Authenticators.BIOMETRIC_STRONG | BiometricManager.Authenticators.DEVICE_CREDENTIAL)
                    == BiometricManager.BIOMETRIC_SUCCESS;
        if (Build.VERSION.SDK_INT == 29)
            return activity.getSystemService(BiometricManager.class).canAuthenticate() == BiometricManager.BIOMETRIC_SUCCESS;
        FingerprintManager fp = activity.getSystemService(FingerprintManager.class);
        return fp != null && fp.hasEnrolledFingerprints();
    }

    public static synchronized void install(Activity activity) {
        owner = activity;
        File endpoint = new File(activity.getFilesDir(), "pf-vault-endpoint");
        if (server != null) return;
        endpoint.delete();
        try {
            String name = "pf-vault-" + UUID.randomUUID();
            server = new LocalServerSocket(name);
            try (FileOutputStream stream = new FileOutputStream(endpoint)) {
                stream.write(name.getBytes(java.nio.charset.StandardCharsets.US_ASCII));
            }
            Thread worker = new Thread(() -> {
                while (true) {
                    try (LocalSocket socket = server.accept()) {
                        if (socket.getPeerCredentials().getUid() != android.os.Process.myUid()) continue;
                        socket.setSoTimeout(10000);
                        DataInputStream in = new DataInputStream(socket.getInputStream());
                        int length = in.readInt();
                        if (length <= 0 || length > 1024) continue;
                        byte[] bytes = new byte[length];
                        in.readFully(bytes);
                        byte[] reply;
                        try {
                            reply = process(new JSONObject(new String(bytes, java.nio.charset.StandardCharsets.UTF_8)));
                        } catch (Exception e) {
                            reply = new byte[0];
                        }
                        Arrays.fill(bytes, (byte)0);
                        DataOutputStream out = new DataOutputStream(socket.getOutputStream());
                        out.writeInt(reply.length);
                        out.write(reply);
                        Arrays.fill(reply, (byte)0);
                    } catch (Exception ignored) { }
                }
            }, "Account vault");
            worker.setDaemon(true);
            worker.start();
        } catch (Exception ignored) { endpoint.delete(); }
    }

    @SuppressWarnings("deprecation")
    private static SecretKey createHardwareKey(String name) throws Exception {
        int auth = KeyProperties.AUTH_BIOMETRIC_STRONG | KeyProperties.AUTH_DEVICE_CREDENTIAL;
        KeyGenerator generator = KeyGenerator.getInstance("AES", "AndroidKeyStore");
        KeyGenParameterSpec.Builder spec = new KeyGenParameterSpec.Builder(name,
            KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setKeySize(256).setBlockModes("GCM").setEncryptionPaddings("NoPadding")
            .setUserAuthenticationRequired(true);
        if (Build.VERSION.SDK_INT >= 30) spec.setUserAuthenticationParameters(0, auth);
        else spec.setUserAuthenticationValidityDurationSeconds(-1);
        generator.init(spec.build());
        SecretKey key = generator.generateKey();
        KeyInfo info = (KeyInfo)SecretKeyFactory.getInstance("AES", "AndroidKeyStore").getKeySpec(key, KeyInfo.class);
        if (!info.isInsideSecureHardware() || !info.isUserAuthenticationRequirementEnforcedBySecureHardware())
            throw new IllegalStateException();
        return key;
    }

    @SuppressWarnings("deprecation")
    private static byte[] process(JSONObject req) throws Exception {
        String op = req.getString("op");
        Activity activity = owner;
        String name = req.getString("name");
        if (!op.equals("available") && !name.matches("pfvault\\.[a-z0-9_]{1,48}\\.[a-f0-9]{32}")) throw new IllegalArgumentException();
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (op.equals("available")) {
            if (!available(activity)) return new byte[]{0};
            String probe = "pfvault.probe." + UUID.randomUUID();
            try {
                createHardwareKey(probe);
                return new byte[]{1};
            } finally { store.deleteEntry(probe); }
        }
        if (op.equals("forget")) { store.deleteEntry(name); return new byte[]{1}; }
        boolean create = op.equals("enroll");
        if (!create && !op.equals("unlock")) throw new IllegalArgumentException();
        byte[] data = Base64.decode(req.getString("data"), Base64.NO_WRAP);
        if (data.length != (create ? 32 : 60)) throw new IllegalArgumentException();
        CancellationSignal cancel = new CancellationSignal();
        try {
            SecretKey key;
            if (create) {
                if (store.containsAlias(name)) throw new IllegalStateException();
                key = createHardwareKey(name);
            } else key = (SecretKey)store.getKey(name, null);
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            if (create) cipher.init(Cipher.ENCRYPT_MODE, key);
            else cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, data, 0, 12));
            CompletableFuture<Cipher> result = new CompletableFuture<>();
            activity.runOnUiThread(() -> {
                try {
                    BiometricPrompt.Builder prompt = new BiometricPrompt.Builder(activity).setTitle("Porn Fetch");
                    if (Build.VERSION.SDK_INT >= 30) prompt.setAllowedAuthenticators(
                        BiometricManager.Authenticators.BIOMETRIC_STRONG | BiometricManager.Authenticators.DEVICE_CREDENTIAL);
                    else prompt.setNegativeButton(activity.getString(android.R.string.cancel), activity.getMainExecutor(),
                        (dialog, which) -> result.cancel(false));
                    prompt.build().authenticate(new BiometricPrompt.CryptoObject(cipher), cancel, activity.getMainExecutor(),
                        new BiometricPrompt.AuthenticationCallback() {
                            @Override public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult success) {
                                result.complete(success.getCryptoObject().getCipher());
                            }
                            @Override public void onAuthenticationError(int code, CharSequence text) { result.cancel(false); }
                        });
                } catch (Exception e) { result.completeExceptionally(e); }
            });
            Cipher authorized = result.get(60, TimeUnit.SECONDS);
            if (!create) return authorized.doFinal(data, 12, data.length - 12);
            byte[] iv = authorized.getIV();
            if (iv.length != 12) throw new IllegalStateException();
            byte[] output = Arrays.copyOf(iv, 60);
            authorized.doFinal(data, 0, 32, output, 12);
            return output;
        } catch (Exception e) {
            if (create) store.deleteEntry(name);
            throw e;
        } finally { cancel.cancel(); Arrays.fill(data, (byte)0); }
    }
}
