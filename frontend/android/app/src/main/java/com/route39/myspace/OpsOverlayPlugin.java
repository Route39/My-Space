package com.route39.myspace; // <-- must match your Android appId / namespace

import android.app.NotificationManager;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/** Bridge between the React app and the native overlay service. */
@CapacitorPlugin(name = "OpsOverlay")
public class OpsOverlayPlugin extends Plugin {
    static final String PREFS = "ops_overlay";

    /** Saves the API url + this phone's reminder key so the overlay can answer Yes/No without opening the app. */
    @PluginMethod
    public void setConfig(PluginCall call) {
        getContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                .putString("apiBase", call.getString("apiBase", ""))
                .putString("deviceToken", call.getString("deviceToken", ""))
                .apply();
        call.resolve();
    }

    private boolean canDraw() {
        return Build.VERSION.SDK_INT < 23 || Settings.canDrawOverlays(getContext());
    }

    private boolean canFullScreen() {
        if (Build.VERSION.SDK_INT < 34) return true;
        NotificationManager nm = (NotificationManager) getContext().getSystemService(Context.NOTIFICATION_SERVICE);
        return nm.canUseFullScreenIntent();
    }

    @PluginMethod
    public void getStatus(PluginCall call) {
        JSObject o = new JSObject();
        o.put("overlay", canDraw());
        o.put("fullScreen", canFullScreen());
        call.resolve(o);
    }

    /** Opens "Display over other apps" for this app. */
    @PluginMethod
    public void requestOverlayPermission(PluginCall call) {
        Intent i = new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                Uri.parse("package:" + getContext().getPackageName()));
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        getContext().startActivity(i);
        call.resolve();
    }

    /** Android 14+: opens "Full-screen notifications" for this app. */
    @PluginMethod
    public void requestFullScreenPermission(PluginCall call) {
        if (Build.VERSION.SDK_INT >= 34) {
            Intent i = new Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT,
                    Uri.parse("package:" + getContext().getPackageName()));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            getContext().startActivity(i);
        }
        call.resolve();
    }

    /** Route the app was opened with from the overlay's "No" button / notification (e.g. "/attendance"). */
    @PluginMethod
    public void consumeLaunchRoute(PluginCall call) {
        JSObject o = new JSObject();
        if (getActivity() != null) {
            Intent in = getActivity().getIntent();
            String route = in == null ? null : in.getStringExtra("ops_route");
            if (route != null) {
                in.removeExtra("ops_route");
                o.put("route", route);
            }
        }
        call.resolve(o);
    }

    @PluginMethod
    public void isActive(PluginCall call) {
        JSObject o = new JSObject();
        o.put("active", StillWorkingService.running);
        call.resolve(o);
    }

    /** Stops the overlay + sound (used when the question is answered inside the app). */
    @PluginMethod
    public void stop(PluginCall call) {
        getContext().stopService(new Intent(getContext(), StillWorkingService.class));
        call.resolve();
    }
}
