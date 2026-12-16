// 앱 껍데기만 저장해 둡니다 (대화·메모는 저장하지 않음).
const CACHE = "claude-shell-v13";
const SHELL = ["/", "/static/app.css", "/static/app.js", "/static/icon-192.png", "/manifest.webmanifest",
               "/power", "/static/power.css", "/static/power.js", "/static/apple-touch-icon.png", "/power.webmanifest"];
self.addEventListener("install", (e) => { e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL))); self.skipWaiting(); });
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))));
  self.clients.claim();
});
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.pathname.startsWith("/api/") || u.pathname === "/ws") return;
  // 새 버전 먼저, 안 되면 저장본
  if (u.origin !== self.location.origin) return;
  e.respondWith(fetch(e.request).then((r) => {
    // 제대로 받은 것만 저장 (서버가 잠깐 오류를 내도 저장본이 망가지지 않게)
    if (r.ok) { const copy = r.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); }
    return r;
  }).catch(() => caches.match(e.request)));
});

// 앱이 닫혀 있을 때 온 알림 (서버가 보낸 알림·타이머)
self.addEventListener("push", (e) => {
  let d = { title: "클로드", body: "" };
  try { d = Object.assign(d, e.data ? e.data.json() : {}); } catch (_) { d.body = e.data ? e.data.text() : ""; }
  e.waitUntil(self.registration.showNotification(d.title, {
    body: d.body, icon: "/static/icon-192.png", badge: "/static/icon-192.png", tag: "claude-alert", renotify: true,
  }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((cs) => {
    for (const c of cs) if ("focus" in c) return c.focus();
    return self.clients.openWindow("/");
  }));
});
