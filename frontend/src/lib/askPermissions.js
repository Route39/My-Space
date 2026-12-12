import api from "@/lib/api";

const native = () => window.Capacitor?.isNativePlatform?.();

// Location: everyone, on app open
const askLocation = () => {
  navigator.geolocation?.getCurrentPosition(() => {}, () => {}, { timeout: 10000 });
};

// Camera: only Operations staff (not admins), once per app launch after login
let camDone = false;
const askCameraIfOps = async () => {
  if (camDone || !localStorage.getItem("attendy_token")) return;
  try {
    const { data: me } = await api.get("/auth/me");
    camDone = true;
    if (["admin", "super_admin"].includes(me?.user?.role)) return;
    const { data } = await api.get("/checkin/stamp-info");
    if (!data?.is_ops) return;
    const s = await navigator.mediaDevices?.getUserMedia({ video: true });
    s?.getTracks().forEach((t) => t.stop());
  } catch (_) {}
};

if (native()) {
  setTimeout(askLocation, 1500);
  const timer = setInterval(() => (camDone ? clearInterval(timer) : askCameraIfOps()), 4000);
}
