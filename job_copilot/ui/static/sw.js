// Runs on the phone. Shows a page of its own while the laptop cannot be reached.
// It keeps only these files: no jobs, no answers, nothing about the user.
const KEPT = "jobcopilot-1";
const OFFLINE = "/static/offline.html";
const FILES = [OFFLINE, "/static/offline.js", "/static/app.css", "/static/icon.svg"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(KEPT).then((kept) => kept.addAll(FILES)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys()
    .then((names) => Promise.all(names.filter((name) => name !== KEPT).map((name) => caches.delete(name))))
    .then(() => self.clients.claim()));
});

self.addEventListener("push", (event) => {
  let about = {};
  try { about = event.data.json(); } catch { /* something must be shown in any case */ }
  event.waitUntil(self.registration.showNotification(about.title || "JobCopilot", {
    body: about.text || "Open JobCopilot to see what is new.",
    tag: about.tag || undefined, renotify: Boolean(about.tag),
    icon: "/static/icon-192.png", badge: "/static/badge.png", data: { page: about.page || "today" },
  }));
});

/** Opens JobCopilot where it has to do with the notification. */
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(show(`/#${event.notification.data?.page || "today"}`));
});

async function show(address) {
  const [open] = await self.clients.matchAll({ type: "window" });
  if (!open) return self.clients.openWindow(address);
  await open.focus();
  open.postMessage({ address }); // the page goes there itself, without loading again
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  const path = new URL(request.url).pathname;
  if (request.mode === "navigate" && !path.startsWith("/api/")) event.respondWith(open(request));
  else if (FILES.includes(path)) event.respondWith(newest(request, path));
});

/** 502 to 504 come from Tailscale: the laptop is on, but JobCopilot does not run there. */
async function open(request) {
  try {
    const answer = await fetch(request);
    if (answer.status < 502) return answer;
  } catch { /* the laptop is away */ }
  return caches.match(OFFLINE);
}

async function newest(request, path) {
  try {
    const answer = await fetch(request);
    if (answer.ok) {
      const kept = await caches.open(KEPT);
      await kept.put(path, answer.clone());
      return answer;
    }
  } catch { /* the laptop is away */ }
  return caches.match(path);
}
