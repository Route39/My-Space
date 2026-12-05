import { Capacitor, registerPlugin } from "@capacitor/core";
import { PushNotifications } from "@capacitor/push-notifications";
import api from "@/lib/api";

// Native Android bridge (OpsOverlayPlugin.java). Only used inside the Android app.
export const OpsOverlay = registerPlugin("OpsOverlay");
export const isAndroidApp = () => Capacitor.getPlatform() === "android";

async function getFcmToken() {
  let perm = await PushNotifications.checkPermissions();
  if (perm.receive !== "granted") perm = await PushNotifications.requestPermissions();
  if (perm.receive !== "granted") throw new Error("Notifications are blocked for this app");
  return new Promise((resolve, reject) => {
    let regH, errH;
    const done = (fn, v) => {
      clearTimeout(timer);
      regH && regH.remove();
      errH && errH.remove();
      fn(v);
    };
    const timer = setTimeout(() => done(reject, new Error("Timed out getting the push token")), 20000);
    Promise.all([
      PushNotifications.addListener("registration", (t) => done(resolve, t.value)),
      PushNotifications.addListener("registrationError", (e) => done(reject, new Error((e && e.error) || "Push registration failed"))),
    ])
      .then(([a, b]) => { regH = a; errH = b; return PushNotifications.register(); })
      .catch((e) => done(reject, e));
  });
}

// Registers this phone with the server (FCM token -> reminder key) and hands the key to the native overlay.
// Call for Operations members only. Runs on every app launch so the key never goes stale.
export async function setupOpsOverlay() {
  const token = await getFcmToken();
  const { data } = await api.post("/fcm/register", { token });
  await OpsOverlay.setConfig({ apiBase: api.defaults.baseURL, deviceToken: data.device_token });
  return OpsOverlay.getStatus();
}
