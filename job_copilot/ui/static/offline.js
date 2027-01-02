// Opens JobCopilot as soon as the laptop answers again.
const state = document.getElementById("state");

async function look() {
  try {
    const answer = await fetch("/static/manifest.json", { cache: "no-store" });
    if (answer.ok) { location.reload(); return true; }
  } catch { /* still away */ }
  return false;
}

document.getElementById("again").addEventListener("click", async () => {
  state.textContent = "Looking for your laptop…";
  if (!await look()) state.textContent = "Still no answer. It opens by itself once the laptop is back.";
});
setInterval(() => { if (!document.hidden) look(); }, 5000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) look(); });
