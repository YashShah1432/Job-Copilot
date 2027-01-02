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
