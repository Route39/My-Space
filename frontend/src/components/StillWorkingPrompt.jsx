import { toast } from "sonner";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Clock } from "lucide-react";
import api from "@/lib/api";
import { useAuth } from "@/context/AuthContext";
import { isAndroidApp, setupOpsOverlay, OpsOverlay } from "@/lib/opsOverlay";

// Web push is for iPhone "Add to Home Screen" only; Android uses the reminder app.
const canUsePush = () =>
  /iPhone|iPad|iPod/.test(navigator.userAgent) &&
  (window.navigator.standalone || window.matchMedia("(display-mode: standalone)").matches) &&
  "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

const toKey = (base64) => {
  const raw = window.atob((base64 + "=".repeat((4 - (base64.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
};

async function subscribePush() {
  const { data } = await api.get("/push/public-key");
  if (!data?.key) throw new Error("Push keys are not set on the server");
  await navigator.serviceWorker.register("/sw.js");
  const reg = await navigator.serviceWorker.ready;
  const sub = (await reg.pushManager.getSubscription()) ||
    (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: toKey(data.key) }));
  await api.post("/push/subscribe", { subscription: sub.toJSON() });
}

// Alarm reminders need "display over other apps" (+ full-screen on Android 14+). Ask at most once a day.
async function refreshOverlayPerm() {
  try {
    const last = Number(localStorage.getItem("alarm_perm_asked") || 0);
    if (Date.now() - last < 24 * 60 * 60 * 1000) return;
    const st = await OpsOverlay.getStatus();
    const ask = (title, open) => {
      localStorage.setItem("alarm_perm_asked", String(Date.now()));
      toast(title, {
        description: "Needed so the check-out alarm can show and snooze with the side buttons.",
        duration: 15000,
        action: { label: "Allow", onClick: () => open().catch(() => {}) },
      });
    };
    if (!st.overlay) ask("Allow My-Space to display over other apps", () => OpsOverlay.requestOverlayPermission());
    else if (st.fullScreen === false) ask("Allow full-screen alerts", () => OpsOverlay.requestFullScreenPermission());
  } catch (_) { /* ignore */ }
}

export default function StillWorkingPrompt() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const audioRef = useRef(null);
  // iPhone: register Operations staff for the 7 PM notification.
  // iOS only allows the permission question after a tap, so ask on the person's first tap in the app.
  useEffect(() => {
    if (!user?.id || !canUsePush()) return;
    let cleanup = () => {};
    api.get("/checkin/stamp-info").then(({ data }) => {
      if (Notification.permission === "granted") { subscribePush().catch(() => {}); return; }
      if (Notification.permission !== "default") return; // blocked: only the person can change it in iPhone Settings
      const ask = async () => {
        try {
          if ((await Notification.requestPermission()) === "granted") await subscribePush();
        } catch (_) { /* try again next launch */ }
      };
      document.addEventListener("click", ask, { once: true });
      cleanup = () => document.removeEventListener("click", ask);
    }).catch(() => {});
    return () => cleanup();
  }, [user?.id]);

  // Android app: register this phone for the 7 PM native overlay (Operations only)
  const opsRef = useRef(false);
  useEffect(() => {
    if (!user?.id || !isAndroidApp()) return;
    (async () => {
      try {
        const { data } = await api.get("/checkin/stamp-info");
        opsRef.current = !!data?.is_ops;
        await setupOpsOverlay();
      } catch (_) { /* try again next launch */ }
    })();
  }, [user?.id]);

  // Opened from the overlay's "No" or the notification -> go to Attendance; re-check permissions when back from Settings
  useEffect(() => {
    if (!user?.id || !isAndroidApp()) return;
    const onVisible = async () => {
      if (document.visibilityState === "hidden") return;
      try {
        const { route } = await OpsOverlay.consumeLaunchRoute();
        if (route) navigate(route);
      } catch (_) { /* ignore */ }
      refreshOverlayPerm();
    };
    onVisible();
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [user?.id]);

  useEffect(() => {
    if (!user?.id) { setShow(false); return; }
    const check = async () => {
      try {
        const { data } = await api.get("/attendance/still-working");
        setShow(!!data?.show);
      } catch (_) { /* try again on the next tick */ }
    };
    check();
    const t = setInterval(check, 30000);
    document.addEventListener("visibilitychange", check);
    return () => {
      clearInterval(t);
      document.removeEventListener("visibilitychange", check);
    };
  }, [user?.id]);

  // Repeat the sound until answered. If the phone blocks autoplay, start on the first touch.
  useEffect(() => {
    if (!show) return;
    const audio = new Audio("/ringtone/overlay.mp3");
    audio.loop = true;
    audioRef.current = audio;
    const play = async () => {
      // the native overlay is already playing the alarm sound: don't double it
      if (isAndroidApp()) { try { if ((await OpsOverlay.isActive()).active) return; } catch (_) { /* ignore */ } }
      audio.play().catch(() => {});
    };
    play();
    document.addEventListener("pointerdown", play, { once: true });
    return () => {
      document.removeEventListener("pointerdown", play);
      audio.pause();
    };
  }, [show]);

  const answer = async (value) => {
    audioRef.current?.pause();
    if (isAndroidApp()) OpsOverlay.stop().catch(() => {});
    setBusy(true);
    setErr("");
    try {
      await api.post("/attendance/still-working", { answer: value });
      setShow(false);
      if (value === "no") navigate("/attendance");
    } catch (e) {
      if (e.response?.status === 400) setShow(false);
      else setErr("Could not save your answer. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  if (!user) return null;
//   if (!show && needOverlayPerm) {
//     return (
//       <button onClick={enableOverlayPerm}
//         className="fixed left-4 right-4 bottom-24 z-[80] py-3 rounded-2xl bg-slate-900 text-white font-semibold shadow-xl">
//         Allow 7:00 PM reminder overlay
//       </button>
//     );
//   }
  if (!show) return null;
  return (
    <div className="fixed inset-0 z-[90] bg-black/50 flex items-center justify-center p-6">
      <div className="w-full max-w-sm bg-white text-slate-900 rounded-3xl shadow-2xl px-6 py-8 flex flex-col items-center">
        <div className="w-20 h-20 rounded-full bg-emerald-50 flex items-center justify-center">
          <Clock className="w-10 h-10 text-emerald-600" />
        </div>
        <p className="font-heading font-bold text-3xl mt-5 mb-6">Still working?</p>
        {err && <p className="text-sm text-red-600 mb-3 text-center">{err}</p>}
        <div className="flex flex-col gap-3 w-full">
          <button onClick={() => answer("yes")} disabled={busy}
            className="w-full py-4 rounded-xl bg-white border border-slate-200 text-slate-900 font-semibold text-lg hover:bg-emerald-50 active:scale-[.99] transition disabled:opacity-60">Yes</button>
          <button onClick={() => answer("no")} disabled={busy}
            className="w-full py-4 rounded-xl bg-white border border-slate-200 text-slate-900 font-semibold text-lg hover:bg-slate-50 active:scale-[.99] transition disabled:opacity-60">No</button>
        </div>
      </div>
    </div>
  );
}