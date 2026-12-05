package com.route39.myspace;

import android.content.Intent;
import android.os.Build;
import android.os.Bundle;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {
    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(OpsOverlayPlugin.class);
        super.onCreate(savedInstanceState);
        showOverLockIfFromReminder();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        showOverLockIfFromReminder();
    }

    // Only when opened from the 7 PM reminder: wake the screen and show over the lock screen
    private void showOverLockIfFromReminder() {
        if (getIntent() != null && getIntent().hasExtra("ops_route") && Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true);
            setTurnScreenOn(true);
        }
    }
}