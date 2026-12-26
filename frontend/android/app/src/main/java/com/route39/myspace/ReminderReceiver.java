package com.route39.myspace;

import android.app.*;
import android.content.*;
import android.media.AudioAttributes;
import android.net.Uri;
import androidx.core.app.NotificationCompat;
import java.net.HttpURLConnection;
import java.net.URL;

/** Shift reminders as normal notifications with action buttons. */
public class ReminderReceiver extends BroadcastReceiver {
    private static final int ID = 7001;

    private static NotificationManager nm(Context c) {
        return c.getSystemService(NotificationManager.class);
    }

    static void cancel(Context c) { nm(c).cancel(ID); }

    static boolean active(Context c) {
        for (android.service.notification.StatusBarNotification s : nm(c).getActiveNotifications())
            if (s.getId() == ID) return true;
        return false;
    }

    static void show(Context c, String type) {
        boolean out = "checkout_reminder".equals(type);
        String channel = out ? "checkout_alarm" : "still_working_alarm";
        NotificationChannel ch = new NotificationChannel(channel,
                out ? "Check-out reminder" : "Still working reminder", NotificationManager.IMPORTANCE_HIGH);
        ch.setSound(Uri.parse("android.resource://" + c.getPackageName() + "/raw/" + (out ? "checkout_ta" : "overlay")),
                new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).build());
        nm(c).createNotificationChannel(ch);
        int f = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
        PendingIntent open = PendingIntent.getActivity(c, 0, new Intent(c, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK).putExtra("ops_route", "/attendance"), f);
        PendingIntent act = PendingIntent.getBroadcast(c, out ? 1 : 2,
                new Intent(c, ReminderReceiver.class).putExtra("out", out), f);
        NotificationCompat.Builder b = new NotificationCompat.Builder(c, channel)
                .setSmallIcon(c.getApplicationInfo().icon)
                .setContentTitle(out ? "Time to check out" : "Still working?")
                .setContentText(out ? "Your shift is over." : "Please answer Yes or No.")
                .setCategory(NotificationCompat.CATEGORY_REMINDER)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setAutoCancel(true).setContentIntent(open)
                .setTimeoutAfter((out ? 10 : 30) * 60000L);
        if (out) b.addAction(0, "Check Out", open).addAction(0, "Snooze 15m", act);
        else b.addAction(0, "Yes", act).addAction(0, "No", open);
        Notification n = b.build();
        n.flags |= Notification.FLAG_INSISTENT;
        nm(c).notify(ID, n);
    }

    @Override
    public void onReceive(Context c, Intent i) {
        boolean out = i.getBooleanExtra("out", false);
        if (out) cancel(c);
        PendingResult done = goAsync();
        new Thread(() -> {
            try {
                SharedPreferences p = c.getSharedPreferences(OpsOverlayPlugin.PREFS, Context.MODE_PRIVATE);
                HttpURLConnection h = (HttpURLConnection) new URL(p.getString("apiBase", "")
                        + (out ? "/reminder/checkout/snooze" : "/reminder/still-working")).openConnection();
                h.setRequestMethod("POST");
                h.setConnectTimeout(4000);
                h.setReadTimeout(4000);
                h.setDoOutput(true);
                h.setRequestProperty("X-Reminder-Token", p.getString("deviceToken", ""));
                h.setRequestProperty("Content-Type", "application/json");
                h.getOutputStream().write((out ? "{}" : "{\"answer\":\"yes\"}").getBytes("UTF-8"));
                if (h.getResponseCode() < 500) cancel(c);
                h.disconnect();
            } catch (Exception ignored) { // offline: "Still working?" stays so they can retry
            } finally {
                done.finish();
            }
        }).start();
    }
}
