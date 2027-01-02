// Lets this phone in with the code that the laptop shows. The code is the part after the "#".
const [form, name, how, problem] = ["connect", "name", "how", "problem"].map((id) => document.getElementById(id));
let code;
function takeCode() {
  code = location.hash.slice(1);
  history.replaceState(null, "", "/pair"); // it works once, and nobody else should find it
  form.hidden = !code;
  how.hidden = Boolean(code);
  problem.hidden = true;
}
takeCode();
addEventListener("hashchange", takeCode); // scanned while this page was open already
name.value = (await navigator.userAgentData?.getHighEntropyValues(["model"]).catch(() => null))?.model || "My phone";

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = form.querySelector("button");
  button.disabled = true;
  problem.hidden = true;
  try {
    const response = await fetch("/api/pair", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code, name: name.value }) });
    if (response.ok) { location.replace("/#phone"); return; }
    problem.textContent = (await response.json()).detail;
    form.hidden = true;
  } catch {
    problem.textContent = "Your laptop did not answer. Is it on, and is JobCopilot running there?";
  }
  problem.hidden = false;
  button.disabled = false;
});
