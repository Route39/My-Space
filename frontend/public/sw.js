// Shows the 7 PM "Still Working?" notification, even when the home-screen app is closed.
self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data.json(); } catch (_) { /* use defaults */ }
  event.waitUntil(self.registration.showNotification(data.title || "Still Working?", {
    body: data.body || "Tap to answer Yes or No",
    icon: "/favicon1.png",
    tag: "still-working",
  }));
});

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil((async () => {
    const list = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    if (!list.length) return self.clients.openWindow("/attendance");
    const win = await list[0].focus();
    if (new URL(win.url).pathname !== "/attendance") {
      await win.navigate("/attendance").catch(() => self.clients.openWindow("/attendance"));
    }
  })());
});