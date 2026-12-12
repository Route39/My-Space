package com.route39.myspace; // <-- must match your Android appId / namespace

import android.content.Intent;
import androidx.annotation.NonNull;
import androidx.core.content.ContextCompat;
import com.google.firebase.messaging.FirebaseMessagingService;
import com.google.firebase.messaging.RemoteMessage;

/**
 * Receives the 7 PM "still_working" data push from the server, even when the app was swiped away,
 * and starts the overlay service (same idea as the driver app's background FCM handler).
 */
public class StillWorkingMessagingService extends FirebaseMessagingService {
    @Override
    public void onMessageReceived(@NonNull RemoteMessage message) {
        String type = message.getData().get("type");
        if ("still_working".equals(type) || "checkout_reminder".equals(type)) {
            Intent i = new Intent(this, StillWorkingService.class);
            i.putExtra("mode", type);
            ContextCompat.startForegroundService(this, i);
        }
    }
}
