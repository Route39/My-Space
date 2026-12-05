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

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((list) =>
      list.length ? list[0].focus() : self.clients.openWindow("/attendance"))
  );
});