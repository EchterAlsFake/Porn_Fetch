package org.kivy.android;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;

/** Keep the existing Qt transfer queue active only while a download is outstanding. */
public final class PornFetchDownloadService extends Service {
    static final String MARKER = "downloads-active";
    private static final String CHANNEL = "active-downloads";
    private static final int ID = 3311;

    // Called on the activity thread on marker changes only. Never replay a
    // leftover marker after process death or start a second download worker.
    static void refresh(Context context) {
        Intent service = new Intent(context, PornFetchDownloadService.class);
        File marker = new File(context.getFilesDir(), MARKER);
        try {
            if (marker.isFile()) {
                String title = new String(Files.readAllBytes(marker.toPath()), StandardCharsets.UTF_8);
                context.startForegroundService(service.putExtra("title", title));
            } else {
                context.stopService(service);
            }
        } catch (java.io.IOException | RuntimeException error) {
            // A transfer can end, or Android can restrict starts as the app leaves the foreground.
            android.util.Log.w("PornFetch", "Download service unavailable");
        }
    }

    @Override public android.os.IBinder onBind(Intent intent) { return null; }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        try {
            String title = intent.getStringExtra("title");
            NotificationChannel channel = new NotificationChannel(CHANNEL, title, NotificationManager.IMPORTANCE_LOW);
            channel.setLockscreenVisibility(Notification.VISIBILITY_SECRET);
            channel.setSound(null, null);
            getSystemService(NotificationManager.class).createNotificationChannel(channel);
            Notification.Builder status = new Notification.Builder(this, CHANNEL)
                    .setSmallIcon(android.R.drawable.stat_sys_download)
                    .setContentTitle(title).setCategory(Notification.CATEGORY_PROGRESS)
                    .setOngoing(true).setOnlyAlertOnce(true).setVisibility(Notification.VISIBILITY_SECRET);
            Intent open = getPackageManager().getLaunchIntentForPackage(getPackageName());
            if (open != null) {
                open.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
                status.setContentIntent(PendingIntent.getActivity(this, ID, open, PendingIntent.FLAG_IMMUTABLE));
            }
            startForeground(ID, status.build());
            if (!new File(getFilesDir(), MARKER).isFile()) stopSelf(startId);
        } catch (RuntimeException error) {
            android.util.Log.w("PornFetch", "Could not promote the download service");
            stopSelf(startId);
        }
        return START_NOT_STICKY;
    }

    @Override public void onTimeout(int startId, int type) {
        // Respect Android's dataSync time limit. The queue retains its usual checkpoints.
        stopSelf();
    }
}
