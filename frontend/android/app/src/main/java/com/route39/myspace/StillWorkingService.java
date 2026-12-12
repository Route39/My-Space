package com.route39.myspace; // <-- must match your Android appId / namespace

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.BroadcastReceiver;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.content.res.AssetFileDescriptor;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.media.AudioAttributes;
import android.media.MediaPlayer;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.view.ContextThemeWrapper;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;
import androidx.core.app.NotificationCompat;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.Scanner;

/**
 * Shows the "Still working?" card over everything (display-over-other-apps), plays a looping alarm-stream sound,
 * and posts a full-screen-intent notification as the fallback. Yes -> answers and closes.
 * No -> answers and opens the app on /attendance.
 */
public class StillWorkingService extends Service {
    static volatile boolean running = false;

    private static final String CHANNEL = "still_working_alert";
    private static final int NOTIF_ID = 7001;
    private static final long MAX_MS = 30 * 60 * 1000L; // same 30 min window as the server
    private static final long POLL_MS = 15000L;

    private final Handler main = new Handler(Looper.getMainLooper());
    private WindowManager wm;
    private View overlay;
    private MediaPlayer player;
    private boolean busy = false;
    private Context ui;
    private String mode = "still_working";
    private BroadcastReceiver screenOff;

    private final Runnable stopper = this::stopSelf;
    private final Runnable poll = new Runnable() {
        @Override
        public void run() {
            new Thread(() -> {
                String r = call("GET", null);
                // answered elsewhere / expired / checked out -> close
                if (r != null && !r.contains("\"show\":true")) main.post(StillWorkingService.this::stopSelf);
            }).start();
            main.postDelayed(this, POLL_MS);
        }
    };

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (!running && intent != null && intent.getStringExtra("mode") != null) mode = intent.getStringExtra("mode");
        createChannel();
        Notification n = buildNotification();
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else {
            startForeground(NOTIF_ID, n);
        }
        if (!running) {
            running = true;
            ui = new ContextThemeWrapper(this, android.R.style.Theme_DeviceDefault_Light_NoActionBar);
            showOverlay();
            startSound();
            main.postDelayed(poll, POLL_MS);
            main.postDelayed(stopper, isCheckout() ? 10 * 60 * 1000L : MAX_MS);
            if (isCheckout()) {
                screenOff = new BroadcastReceiver() {
                    @Override
                    public void onReceive(Context c, Intent i) {
                        snooze();
                    }
                };
                registerReceiver(screenOff, new IntentFilter(Intent.ACTION_SCREEN_OFF));
            }
        }
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        main.removeCallbacksAndMessages(null);
        try {
            if (screenOff != null) unregisterReceiver(screenOff);
        } catch (Exception ignored) {
        }
        screenOff = null;
        removeOverlay();
        stopSound();
        super.onDestroy();
    }

    // ---------- notification (fallback when "display over other apps" is off, and lock-screen wake) ----------
    private void createChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel ch = new NotificationChannel(CHANNEL, "Still working reminder",
                    NotificationManager.IMPORTANCE_HIGH);
            ch.setSound(null, null); // the service plays the sound itself (alarm stream)
            ch.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
            getSystemService(NotificationManager.class).createNotificationChannel(ch);
        }
    }

    private Intent openAppIntent() {
        Intent i = getPackageManager().getLaunchIntentForPackage(getPackageName());
        if (i == null) i = new Intent();
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP
                | Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED);
        i.putExtra("ops_route", "/attendance");
        return i;
    }

    private Notification buildNotification() {
        PendingIntent pi = PendingIntent.getActivity(this, 0, openAppIntent(),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        int icon = getApplicationInfo().icon != 0 ? getApplicationInfo().icon : android.R.drawable.ic_dialog_info;
        return new NotificationCompat.Builder(this, CHANNEL)
                .setSmallIcon(icon)
                .setContentTitle(isCheckout() ? "Time to check out" : "Still working?")
                .setContentText(isCheckout() ? "Your shift is over. Tap to check out." : "Tap to answer Yes or No")
                .setCategory(NotificationCompat.CATEGORY_CALL)
                .setPriority(NotificationCompat.PRIORITY_MAX)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .setOngoing(true)
                .setAutoCancel(true)
                .setContentIntent(pi)
                .setFullScreenIntent(pi, true)
                .build();
    }

    // ---------- overlay card ----------
    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private void showOverlay() {
        if (Build.VERSION.SDK_INT >= 23 && !Settings.canDrawOverlays(this)) return;
        try {
            wm = (WindowManager) getSystemService(Context.WINDOW_SERVICE);
            overlay = buildView();
            int type = Build.VERSION.SDK_INT >= 26
                    ? WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
                    : WindowManager.LayoutParams.TYPE_PHONE;
            WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT, type,
                    WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON,
                    PixelFormat.TRANSLUCENT);
            wm.addView(overlay, lp);
        } catch (Exception e) {
            overlay = null;
        }
    }

    private void removeOverlay() {
        try {
            if (wm != null && overlay != null) wm.removeView(overlay);
        } catch (Exception ignored) {
        }
        overlay = null;
    }

    private View buildView() {
        FrameLayout root = new FrameLayout(ui) {
            @Override
            public boolean dispatchKeyEvent(KeyEvent e) {
                int k = e.getKeyCode();
                if (isCheckout() && (k == KeyEvent.KEYCODE_VOLUME_UP || k == KeyEvent.KEYCODE_VOLUME_DOWN)) {
                    if (e.getAction() == KeyEvent.ACTION_UP) snooze();
                    return true;
                }
                return super.dispatchKeyEvent(e);
            }
        };
        root.setBackgroundColor(Color.argb(140, 0, 0, 0));
        root.setClickable(true); // swallow touches behind the card

        LinearLayout card = new LinearLayout(ui);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setGravity(Gravity.CENTER_HORIZONTAL);
        card.setPadding(dp(24), dp(32), dp(24), dp(28));
        GradientDrawable cardBg = new GradientDrawable();
        cardBg.setColor(Color.WHITE);
        cardBg.setCornerRadius(dp(28));
        card.setBackground(cardBg);
        FrameLayout.LayoutParams cardLp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER);
        cardLp.setMargins(dp(28), 0, dp(28), 0);
        root.addView(card, cardLp);

        TextView icon = new TextView(ui);
        icon.setText("\uD83D\uDD56"); // clock
        icon.setTextSize(34);
        icon.setGravity(Gravity.CENTER);
        GradientDrawable circle = new GradientDrawable();
        circle.setShape(GradientDrawable.OVAL);
        circle.setColor(Color.parseColor("#E8F5EE"));
        icon.setBackground(circle);
        card.addView(icon, new LinearLayout.LayoutParams(dp(80), dp(80)));

        TextView title = new TextView(ui);
        title.setText(isCheckout() ? "Time to check out" : "Still working?");
        title.setTextSize(28);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setTextColor(Color.parseColor("#0F172A"));
        title.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        titleLp.setMargins(0, dp(20), 0, dp(12));
        card.addView(title, titleLp);

        if (isCheckout()) {
            TextView sub = new TextView(ui);
            sub.setText("Your shift is over. Press a side button to snooze for 15 minutes.");
            sub.setTextSize(15);
            sub.setTextColor(Color.parseColor("#475569"));
            sub.setGravity(Gravity.CENTER);
            card.addView(sub);
            card.addView(button("Check Out", v -> openCheckout()), btnLp());
            card.addView(button("Snooze 15m", v -> snooze()), btnLp());
        } else {
            card.addView(button("Yes", v -> answer("yes", false)), btnLp());
            card.addView(button("No", v -> answer("no", true)), btnLp());
        }
        return root;
    }

    private LinearLayout.LayoutParams btnLp() {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(56));
        lp.setMargins(0, dp(12), 0, 0);
        return lp;
    }

    private Button button(String text, View.OnClickListener l) {
        Button b = new Button(ui);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(18);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setTextColor(Color.parseColor("#0F172A"));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.WHITE);
        bg.setCornerRadius(dp(14));
        bg.setStroke(dp(1), Color.parseColor("#CBD5E1"));
        b.setBackground(bg);
        b.setOnClickListener(l);
        return b;
    }

    private void answer(String ans, boolean openApp) {
        if (busy) return;
        busy = true;
        new Thread(() -> {
            String r = call("POST", "{\"answer\":\"" + ans + "\"}");
            main.post(() -> {
                if (r == null) { // no network: keep the card so they can retry
                    busy = false;
                    Toast.makeText(this, "No connection. Please try again.", Toast.LENGTH_SHORT).show();
                    return;
                }
                if (openApp) {
                    try {
                        startActivity(openAppIntent());
                    } catch (Exception ignored) {
                    }
                }
                stopSelf();
            });
        }).start();
    }

    // ---------- checkout reminder ----------
    private boolean isCheckout() {
        return "checkout_reminder".equals(mode);
    }

    private void snooze() {
        if (busy) return;
        busy = true;
        stopSound();
        removeOverlay();
        new Thread(() -> {
            call("POST", "/reminder/checkout/snooze", "{}");
            main.post(this::stopSelf);
        }).start();
    }

    private void openCheckout() {
        try {
            startActivity(openAppIntent());
        } catch (Exception ignored) {
        }
        stopSelf();
    }

    // ---------- sound (alarm stream, loops until answered) ----------
    private void startSound() {
        try {
            int id = getResources().getIdentifier(isCheckout() ? "checkout_ta" : "overlay", "raw", getPackageName());
            if (id == 0) return;
            player = new MediaPlayer();
            player.setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build());
            player.setWakeMode(getApplicationContext(), PowerManager.PARTIAL_WAKE_LOCK);
            AssetFileDescriptor afd = getResources().openRawResourceFd(id);
            player.setDataSource(afd.getFileDescriptor(), afd.getStartOffset(), afd.getLength());
            afd.close();
            player.setLooping(true);
            player.prepare();
            player.start();
        } catch (Exception e) {
            stopSound();
        }
    }

    private void stopSound() {
        try {
            if (player != null) {
                player.stop();
                player.release();
            }
        } catch (Exception ignored) {
        }
        player = null;
    }

    // ---------- backend (existing /reminder/still-working endpoints, no login needed) ----------
    /** Returns the body on success, "{}" for 4xx (expired / already answered / key invalid), null if offline or 5xx. */
    private String call(String method, String json) {
        return call(method, isCheckout() ? "/reminder/checkout" : "/reminder/still-working", json);
    }

    private String call(String method, String path, String json) {
        SharedPreferences p = getSharedPreferences(OpsOverlayPlugin.PREFS, MODE_PRIVATE);
        String base = p.getString("apiBase", "");
        String tok = p.getString("deviceToken", "");
        if (base.isEmpty() || tok.isEmpty()) return null;
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(base + path).openConnection();
            c.setRequestMethod(method);
            c.setConnectTimeout(8000);
            c.setReadTimeout(8000);
            c.setRequestProperty("X-Reminder-Token", tok);
            if (json != null) {
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json");
                try (OutputStream os = c.getOutputStream()) {
                    os.write(json.getBytes("UTF-8"));
                }
            }
            int code = c.getResponseCode();
            if (code >= 400 && code < 500) return "{}";
            if (code < 200 || code >= 300) return null;
            try (Scanner s = new Scanner(c.getInputStream(), "UTF-8").useDelimiter("\\A")) {
                return s.hasNext() ? s.next() : "";
            }
        } catch (Exception e) {
            return null;
        } finally {
            if (c != null) c.disconnect();
        }
    }
}
