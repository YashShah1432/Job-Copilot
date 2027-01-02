// Every text is added as text, never as HTML: job descriptions come from strangers.
const view = document.getElementById("view");
const isPhone = document.documentElement.dataset.device === "phone";
const PORTALS = {
  linkedin: "LinkedIn", naukri: "Naukri", indeed: "Indeed", hirist: "Hirist", instahyre: "Instahyre",
  cutshort: "Cutshort", weekday: "Weekday", wellfound: "Wellfound", glassdoor: "Glassdoor", foundit: "FoundIt",
  internshala: "Internshala", unstop: "Unstop", ycombinator: "Y Combinator",
  greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby", smartrecruiters: "SmartRecruiters", workday: "Workday",
  keka: "Keka", icims: "iCIMS", taleo: "Taleo", other: "Company site",
};
const STATUSES = {
  DISCOVERED: "Found", READY: "Checked, suits you", AWAITING_REVIEW: "To confirm",
  FAILED: "Closed or failed", SKIPPED_FILTER: "Does not suit you", SKIPPED_BY_USER: "You skipped it",
  APPLIED: "Applied",
};
const REASONS = {
  BLACKLISTED_COMPANY: "Company you excluded", SENIORITY_TAG: "Senior role", TITLE_MISMATCH: "Different role",
  TOO_OLD: "Posted too long ago", EXCLUDED_KEYWORD: "Has a word you excluded", EXPERIENCE_MISMATCH: "Experience",
  EDUCATION_MISMATCH: "Education", WORK_MODE_MISMATCH: "Work mode", LOCATION_MISMATCH: "Location",
  AUTHORISATION_MISMATCH: "Work permit", NOTICE_MISMATCH: "Notice period", PAY_MISMATCH: "Pay too low", JOB_TYPE_MISMATCH: "Other kind of job", SKILLS_MISMATCH: "Missing skills",
  NO_DESCRIPTION: "No description", NOTHING_STATED: "Says nothing about what it needs", LOW_MATCH: "Match too low", CLOSED: "Closed",
};
const STANDINGS = {
  RECEIVED: "They received it", OTHER: "They wrote to you", TEST: "Test to do", INTERVIEW: "Interview", OFFER: "Offer",
  REJECTED: "Rejected", NONE: "No answer",
};
const TASKS = {
  search: "Looking for new jobs", check: "Reading what the jobs ask for", prepare: "Checking jobs and making resumes", replies: "Looking for answers in your Gmail", next: "Going through your jobs", apply: "Working on your link",
  login: "Waiting for you to log in", practice: "Practice form",
};
const CHOICES = { yes: "Yes", no: "No", stop: "Stop here", email: "Prepare the email", form: "I opened the form", continue: "Continue", skip: "Leave this site for later", always: "Yes, for every job", unwanted: "I don't want this job" };

function h(tag, props = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === undefined || value === false || value === null) continue;
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (name === "value" || name === "checked" || name === "disabled") element[name] = value;
    else element.setAttribute(name, value === true ? "" : value);
  }
  return fill(element, ...children);
}

/** Replaces what is inside. Lists may be nested, and null or false adds nothing. */
function fill(element, ...children) {
  element.replaceChildren(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false));
  return element;
}

/** The same for a drawing. */
function draw2d(tag, props = {}, ...children) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
  Object.entries(props).forEach(([name, value]) => element.setAttribute(name, value));
  element.append(...children);
  return element;
}

const isStill = matchMedia("(prefers-reduced-motion: reduce)");

/** Counts up or down to a number. In a hidden window nothing moves, so the number is there at once. */
function roll(element, to, { from = 0, write = String } = {}) {
  element.textContent = write(to);
  if (isStill.matches || from === to) return element;
  let begin;
  const step = (now) => {
    begin ??= now;
    const part = Math.min(1, (now - begin) / 900);
    element.textContent = part < 1 ? write(from + (to - from) * (1 - (1 - part) ** 4)) : write(to);
    if (part < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
  return element;
}
const whole = (value) => String(Math.round(value));

/** The drop of glass behind what is chosen in a row of links or buttons. It slides to the next choice. */
function drop(row, chosen) {
  const element = h("span", { class: "drop", "aria-hidden": "true" });
  row.prepend(element);
  let at;
  function move(slide = true) {
    const target = row.querySelector(chosen);
    element.style.opacity = target?.offsetWidth ? 1 : 0;
    if (!target?.offsetWidth) { at = undefined; return; }
    const was = at;
    at = { left: target.offsetLeft, top: target.offsetTop, width: target.offsetWidth, height: target.offsetHeight };
    const place = ({ left, top, width, height }) => ({ transform: `translate(${left}px, ${top}px)`, width: `${width}px`, height: `${height}px` });
    Object.assign(element.style, place(at));
    if (!slide || !was || isStill.matches || (was.left === at.left && was.top === at.top)) return;
    element.animate([place(was), place(at)], { duration: 650, easing: getComputedStyle(element).getPropertyValue("--spring") });
  }
  new ResizeObserver(() => move(false)).observe(row);
  return move;
}

let lensCount = 0;
/** Bends what lies behind an element towards its rim, as thick glass does, with a little colour at the edge. */
function bend(element, { rim = 20, pull = 46 } = {}) {
  if (isPhone) return; // it would make scrolling stutter
  // Only Chromium bends what lies behind. Anything else keeps the frosted glass of the stylesheet.
  if (!navigator.userAgentData?.brands.some(({ brand }) => brand === "Chromium")) return;
  if (matchMedia("(prefers-reduced-transparency: reduce)").matches) return;
  const id = `lens-${++lensCount}`;
  const image = draw2d("feImage", { x: 0, y: 0, width: "100%", height: "100%", preserveAspectRatio: "none", result: "map" });
  const colours = [["1 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 1 0", pull], ["0 0 0 0 0  0 1 0 0 0  0 0 0 0 0  0 0 0 1 0", pull * 0.9], ["0 0 0 0 0  0 0 0 0 0  0 0 1 0 0  0 0 0 1 0", pull * 0.8]];
  document.getElementById("lenses").append(draw2d("filter", { id, x: 0, y: 0, width: "100%", height: "100%", "color-interpolation-filters": "sRGB" }, image,
    ...colours.flatMap(([values, scale], n) => [
      draw2d("feDisplacementMap", { in: "SourceGraphic", in2: "map", scale, xChannelSelector: "R", yChannelSelector: "G", result: `moved${n}` }),
      draw2d("feColorMatrix", { in: `moved${n}`, type: "matrix", values, result: `colour${n}` })]),
    draw2d("feBlend", { in: "colour0", in2: "colour1", mode: "screen", result: "two" }), draw2d("feBlend", { in: "two", in2: "colour2", mode: "screen" })));

  /** Red says how far to look sideways, green how far up or down. Grey in the middle changes nothing. */
  function shape() {
    const [width, height] = [element.offsetWidth, element.offsetHeight];
    if (!width || !height) return;
    const canvas = h("canvas");
    Object.assign(canvas, { width, height });
    const context = canvas.getContext("2d");
    const pixels = context.createImageData(width, height);
    const radius = Math.min(parseFloat(getComputedStyle(element).borderRadius) || 0, width / 2, height / 2);
    for (let y = 0, at = 0; y < height; y += 1) {
      for (let x = 0; x < width; x += 1, at += 4) {
        const [dx, dy] = [x + 0.5 - width / 2, y + 0.5 - height / 2];
        const [cx, cy] = [Math.abs(dx) - width / 2 + radius, Math.abs(dy) - height / 2 + radius];
        const corner = Math.hypot(Math.max(cx, 0), Math.max(cy, 0));
        const inside = radius - corner - Math.min(Math.max(cx, cy), 0);
        const bent = inside < rim ? 1 - Math.sqrt(1 - (1 - Math.max(inside, 0) / rim) ** 2) : 0;
        const [nx, ny] = corner ? [Math.max(cx, 0) / corner, Math.max(cy, 0) / corner] : cx > cy ? [1, 0] : [0, 1];
        pixels.data[at] = 128 - 127 * bent * nx * Math.sign(dx);
        pixels.data[at + 1] = 128 - 127 * bent * ny * Math.sign(dy);
        pixels.data[at + 2] = 128;
        pixels.data[at + 3] = 255;
      }
    }
    context.putImageData(pixels, 0, 0);
    image.setAttribute("href", canvas.toDataURL());
    element.style.backdropFilter = `blur(5px) url(#${id}) saturate(1.7)`;
  }
  let waiting;
  new ResizeObserver(() => { clearTimeout(waiting); waiting = setTimeout(shape, 60); }).observe(element);
  shape();
}

let toastTimer;
function toast(text, bad = false) {
  const box = document.getElementById("toast");
  box.textContent = text;
  box.className = bad ? "on bad" : "on";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.className = bad ? "bad" : ""; }, bad ? 7000 : 3500);
}

async function api(method, path, body) {
  let response;
  try {
    response = await fetch(`/api${path}`, {
      method, body: body && JSON.stringify(body),
      headers: body && { "Content-Type": "application/json" },
    });
  } catch {
    throw new Error(isPhone ? "Your laptop does not answer. Is it on, and is Tailscale on here?" : "JobCopilot is not running. Start it again.");
  }
  if (response.status === 401 && isPhone) { location.reload(); return new Promise(() => {}); } // it was removed on the laptop
  if (response.status === 423) { await unlock(); return api(method, path, body); }
  // What this page changed itself is no news to it, unless the other device changed something too.
  const changes = Number(response.headers.get("X-Changes") ?? NaN);
  if (changes === run.changes + 1) run.changes = changes;
  if (response.ok) return response.json();
  const problem = await response.json().catch(() => ({}));
  throw new Error(typeof problem.detail === "string" ? problem.detail : "That did not work.");
}

/** Inside this page, because links to new tabs open in a browser that may not be let in. */
function showPdf(title, href) {
  if (isPhone) { window.open(href, "_blank"); return; } // Chrome on a phone shows none inside a page
  const box = h("dialog", { class: "pdf", "aria-label": title, onclose: () => box.remove() },
    h("div", { class: "row spread" }, h("h2", {}, title), button("Close", () => box.close())),
    h("iframe", { src: `${href}#view=FitH`, title }));
  document.body.append(box);
  box.showModal();
}

/** Runs an action for a button: no double presses, and problems are shown. */
function press(action) {
  return async (event) => {
    const button = event.currentTarget;
    event.preventDefault?.();
    if (button instanceof HTMLButtonElement) button.disabled = true;
    try { await action(event); } catch (error) { toast(error.message, true); }
    if (button instanceof HTMLButtonElement) button.disabled = false;
  };
}

/** The server refuses these from a phone, so that a stolen one cannot change them. */
const secret = (form) => isPhone ? h("p", { class: "hint" }, "For safety, this can only be changed on the laptop.") : form;
const isNarrow = matchMedia("(max-width: 640px)");

const button = (label, action, kind) => h("button", { type: "button", class: kind, onclick: press(action) }, label);
const head = (title, text, ...actions) => h("div", { class: "head" },
  h("div", {}, h("h1", {}, title), text && h("p", {}, text)), h("div", { class: "row" }, actions));
const matchText = (match) => `${match.estimate ? "About " : ""}${match.percent}% match`;
/** How well a job matches, as a dial. */
function dial(match, size = "") {
  const element = h("span", { class: `dial num ${size} ${match.estimate ? "rough" : ""}`, role: "img", "aria-label": matchText(match), title: matchText(match) }, match.percent);
  element.style.setProperty("--part", `${match.percent}%`);
  return element;
}
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
const portal = (key) => PORTALS[key] ?? key;

function ago(moment) {
  if (!moment) return "date not shown";
  const hours = (Date.now() - new Date(moment)) / 3600000;
  if (hours < 1) return "just now";
  return hours < 24 ? `${plural(Math.floor(hours), "hour")} ago` : `${plural(Math.floor(hours / 24), "day")} ago`;
}

function webLink(url) {
  try { return ["http:", "https:"].includes(new URL(url).protocol) ? url : null; } catch { return null; }
}

/** What a form in the laptop's browser still asks. What was typed here outlives a change of the questions. */
function openFields(send) {
  const box = h("form", { class: "open-fields stack" });
  const typed = new Map();
  let about = null;
  const nameOf = (item) => JSON.stringify([item.form, item.question]);

  function control(item, n, id) {
    const name = nameOf(item);
    const before = typed.get(name) ?? "";
    const keep = ({ target }) => { typed.set(name, target.type === "checkbox" ? (target.checked ? "yes" : "") : target.value); };
    const common = { id, oninput: keep, "aria-describedby": item.note ? `${id}-note` : undefined };
    if (item.kind === "checkbox") return h("label", { class: "check" }, h("input", { ...common, type: "checkbox", checked: before === "yes" }), item.question);
    if (item.kind === "long_text") return h("textarea", { ...common, rows: "3", value: before });
    if (item.kind !== "choice") return h("input", { ...common, type: "text", inputmode: item.number ? "decimal" : undefined, autocomplete: "off", value: before });
    if (item.options.length <= 5) {
      return h("div", { class: "pills", role: "radiogroup", "aria-labelledby": `${id}-label` }, item.options.map((option) =>
        h("label", { class: "check" }, h("input", { type: "radio", name: `open-${n}`, value: option, checked: before === option, oninput: keep }), option)));
    }
    const options = [h("option", { value: "" }, "Choose"), ...item.options.map((option) => h("option", { value: option }, option))];
    return h("select", { ...common, value: undefined }, options.map((option) => { option.selected = option.value === before; return option; }));
  }

  function row(item, n) {
    const id = `open-${n}`;
    const isPlain = ["checkbox", "file"].includes(item.kind) || (item.kind === "choice" && item.options.length <= 5);
    const needed = item.required && h("span", { class: "soft small" }, " needed");
    return h("div", { class: "open-field" },
      item.kind === "checkbox" ? null : h(isPlain ? "p" : "label", { id: `${id}-label`, for: isPlain ? undefined : id }, h("b", {}, item.question), needed),
      item.kind !== "file" && control(item, n, id),
      item.note && h("p", { class: "hint", id: `${id}-note`, role: "status" }, item.note));
  }

  box.addEventListener("submit", (event) => event.preventDefault());
  box.show = (question) => {
    if (about !== question.id) { about = question.id; typed.clear(); }
    const { fields } = question;
    box.hidden = !fields.length;
    const canType = fields.some((item) => item.kind !== "file");
    const enter = button(question.is_entering ? "Typing it into the form" : "Put these into the form", async () => {
      const answers = Object.fromEntries(fields.map((item, n) => [n, (typed.get(nameOf(item)) ?? "").trim()]).filter(([, text]) => text));
      if (!Object.keys(answers).length) throw new Error("Answer at least one of them first.");
      await send(answers);
    }, "go");
    let form = "";
    fill(box, h("h3", {}, "Still open in the form"),
      fields.map((item, n) => [item.form !== form && h("h4", {}, form = item.form), row(item, n)]),
      canType && h("div", { class: "row" }, enter),
      canType && h("p", { class: "soft small" }, "JobCopilot types them into the form on your laptop and remembers them. It does not send the form."));
    if (question.is_entering) box.querySelectorAll("input, textarea, select, button").forEach((part) => { part.disabled = true; });
  };
  return box;
}

/** What cannot be done from the phone yet. */
const ON_LAPTOP = {
  login: "This has to be done in the browser window on your laptop.",
  application: "The form is open in the browser window on your laptop. It has to be checked and sent there. If you leave it for later, it stays under Jobs, in To confirm.",
};

// The run: one piece of work at a time, asked about every second while it is active.

const run = { state: "IDLE", lines: [], next: 0, question: null, task: "", changes: null, listeners: new Set() };

let asked = Promise.resolve();
/** One request at a time, so that no line is added twice. */
function refreshRun() {
  asked = asked.catch(() => {}).then(readRun);
  return asked;
}

async function readRun() {
  const was = run.state;
  const now = await api("GET", `/run?after=${run.next}`);
  if (now.first >= run.next) run.lines = []; // a new run
  run.lines.push(...now.lines);
  const isNews = run.changes !== null && now.changes !== run.changes;
  run.changes = now.changes;
  Object.assign(run, { state: now.state, next: now.next, question: now.question, task: now.task, stopping: now.stopping });
  const turn = document.getElementById("turn");
  turn.hidden = run.state !== "WAITING";
  document.body.dataset.run = run.state;
  if (isPhone && !run.question) clearNotifications().catch(() => {});
  document.title = run.state === "WAITING" ? "Your turn - JobCopilot" : "JobCopilot";
  const hasEnded = was !== "IDLE" && run.state === "IDLE";
  run.listeners.forEach((listener) => listener(hasEnded));
  if (isNews || hasEnded) renew().catch(() => {});
}

let missed = 0;
async function follow() {
  // A phone in the pocket asks nothing, which would empty its battery.
  if (isPhone && document.hidden) await new Promise((shown) => document.addEventListener("visibilitychange", shown, { once: true }));
  try {
    await refreshRun();
    missed = 0;
  } catch { missed += 1; }
  showConnection();
  setTimeout(follow, missed ? 4000 : run.state === "IDLE" ? 3000 : 1000);
}

/** Says so if what the page shows may be old. */
function showConnection() {
  const box = document.getElementById("offline");
  if (missed < 2) { box.hidden = true; return; }
  if (!box.hidden) return;
  const since = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  fill(box, h("p", {}, h("b", {}, isPhone ? "Your laptop does not answer. " : "JobCopilot does not answer. "),
    isPhone ? `It may be asleep, off or without internet, or Tailscale is off. This page shows how it was at ${since}.` : "Start it again. This page shows how it was before."));
  box.hidden = false;
}

// Laptop and phone show the same. What one of them changes, the other shows within seconds.

let touched = false; // whether something was typed here that is not saved
let renewPage; // how the open page gets its news without being built again
async function renew() {
  const box = document.getElementById("other");
  if (view.ariaBusy === "true") return;
  if (touched) {
    fill(box, h("p", {}, "This was changed on your other device, or by JobCopilot."), button("Show the changes", () => draw({ quietly: true })));
    box.hidden = false;
    return;
  }
  if (renewPage) await renewPage(); else await draw({ quietly: true });
  showLook((await api("GET", "/config")).look);
}

async function start(task, target = "") {
  await api("POST", "/run", { task, target });
  run.state = "RUNNING"; // so that even a very short run is seen to end
  await refreshRun();
  location.hash = "#today";
}

// Pages. Each returns a function that ends it, if it has something to end.

// Where the dots stand, from the first to the last step.
const HEIGHTS = [0.8, 0.7, 0.56, 0.38, 0.15];

/** The way of the jobs from found to applied. It is drawn again when its width changes. */
function flightPath() {
  const sky = draw2d("svg", { "aria-hidden": "true" });
  const stops = h("div", { role: "list" });
  const element = h("div", { class: "path first" }, sky, stops);
  let steps = [], next = -1, active = -1, before = [];

  function draw() {
    const width = element.clientWidth, height = element.clientHeight - 28;
    if (!width) return;
    const points = [[0, height * 0.84], ...HEIGHTS.map((part, n) => [(n + 0.5) * width / 5, height * part]), [width, 0]];
    const at = (n) => points[Math.max(0, Math.min(points.length - 1, n))];
    const piece = (n) => { // from point n to the one after it, without a corner at either
      const [[ax, ay], [bx, by], [cx, cy], [dx, dy]] = [at(n - 1), at(n), at(n + 1), at(n + 2)];
      return `C${bx + (cx - ax) / 6} ${by + (cy - ay) / 6} ${cx - (dx - bx) / 6} ${cy - (dy - by) / 6} ${cx} ${cy}`;
    };
    const line = (from, to) => `M${at(from).join(" ")}${Array.from({ length: to - from }, (_, n) => piece(from + n)).join("")}`;
    const parts = [
      draw2d("defs", {}, draw2d("linearGradient", { id: "dawn", gradientUnits: "userSpaceOnUse", x1: 0, x2: at(Math.max(1, next + 1))[0], y1: 0, y2: 0 },
        draw2d("stop", { offset: 0, "stop-color": "#5aa2ff", "stop-opacity": 0.1 }), draw2d("stop", { offset: 0.55, "stop-color": "#4fd8e6" }), draw2d("stop", { offset: 1, "stop-color": "#ff9a63" }))),
      draw2d("path", { class: "track", d: line(0, 6) }),
    ];
    if (next >= 0) parts.push(draw2d("path", { class: "halo", stroke: "url(#dawn)", d: line(0, next + 1) }), draw2d("path", { class: "flown", stroke: "url(#dawn)", d: line(0, next + 1) }));
    if (active >= 0) parts.push(draw2d("circle", { class: "craft", r: 7 }));
    sky.replaceChildren(...parts);
    sky.querySelectorAll(".flown, .halo").forEach((flown) => {
      const length = flown.getTotalLength();
      flown.style.strokeDasharray = length;
      flown.style.setProperty("--length", length);
    });
    const craft = sky.querySelector(".craft");
    if (craft) craft.style.offsetPath = `path("${line(active, active + 1)}")`;
    fill(stops, steps.map(({ label, count, view }, n) => {
      const stop = h("a", { href: `#jobs/${view}`, class: `${count ? "has" : "none"} ${n === next ? "next" : ""}` }, roll(h("b", { class: "num" }), count, { from: before[n], write: whole }), h("span", {}, label));
      stop.style.left = `${n * 20}%`;
      stop.style.setProperty("--n", n);
      return h("div", { role: "listitem" }, stop);
    }));
    stops.querySelectorAll("a").forEach((stop, n) => { stop.style.top = `${height * HEIGHTS[n] - stop.firstChild.offsetHeight / 2}px`; });
    before = steps.map(({ count }) => count);
  }
  const watch = new ResizeObserver(draw);
  watch.observe(element);
  return {
    element, end: () => watch.disconnect(),
    /** `next` is the step where the user goes on, `active` the one JobCopilot works towards. */
    show(...now) {
      [steps, next, active] = now;
      if (sky.childElementCount) element.classList.remove("first");
      draw();
    },
  };
}

const WORKS_TOWARDS = { search: 0, check: 1, prepare: 2, next: 3, apply: 3, replies: 5 };

async function todayPage() {
  let [info, daily, replies] = await Promise.all([api("GET", "/overview"), api("GET", "/daily"), api("GET", "/replies")]);
  const now = h("section", { class: "now" });
  const top = h("div", { class: "stack", "aria-live": "polite" });
  const path = flightPath();
  const log = h("pre", { class: "log", tabindex: "0", "aria-label": "What JobCopilot did" });
  const history = h("details", {}, h("summary", {}), log);
  const latest = h("p", { class: "latest" });
  const setup = h("section", { class: "card stack" });
  const kinds = h("section", { class: "card" });
  const news = h("div", { class: "stack" });
  const side = h("div", { class: "stack" });
  const link = h("input", { type: "url", placeholder: "https://", "aria-label": "Link of a job", required: true });
  const one = h("form", { class: "card stack", onsubmit: press(() => start("apply", link.value)) }, h("h2", {}, "Have a link already?"),
    h("p", { class: "soft" }, "Paste the link of one job, and JobCopilot goes straight to it."),
    h("div", { class: "paste" }, link, h("button", {}, "Open")));
  const more = h("div", { class: "today" }, h("div", { class: "stack" }, kinds, one), news, side);
  fill(now, top, path.element, latest, history);
  fill(view, now, setup, more);
  let shown = "";

  function drawIdle() {
    const ready = info.waiting > 0;
    const later = info.unchecked > 0;
    const name = info.name.split(" ")[0];
    const find = () => start("search");
    const check = () => start("check");
    const leftOut = info.counts.SKIPPED_FILTER ?? 0;
    const amount = (count) => h("span", { class: "num" }, count);
    fill(top,
      h("div", {}, h("h1", {}, ready ? [amount(info.waiting), ` new job${info.waiting === 1 ? " is" : "s are"} waiting for you`]
        : later ? [amount(info.unchecked), ` new job${info.unchecked === 1 ? "" : "s"} to check`] : `Ready when you are${name ? `, ${name}` : ""}`),
      h("p", { class: "soft" }, ready ? "JobCopilot starts with the best match and fills in the forms. You check each one and press the final submit button yourself."
        : later ? "JobCopilot reads what they ask for, then shows you only the ones that suit you."
          : "Look for new jobs that fit your roles, cities and age limit.",
      leftOut > 0 && [` It left out ${plural(leftOut, "job")} that ${leftOut === 1 ? "does" : "do"} not suit you. `, h("a", { href: "#jobs/skipped" }, "See why")])),
      h("div", { class: "row choices" }, ready
        ? [button("Start applying", () => start("next"), "go"), button("Find new jobs", find),
          info.prepared < info.waiting && button("Prepare resumes", () => start("prepare"), "quiet"), later && button("Check the others", check, "quiet")]
        : [later && button("Check them now", check, "go"), button("Find new jobs", find, later ? "" : "go")]));
  }

  function drawKinds() {
    fill(kinds, h("fieldset", { class: "types" }, h("legend", {}, "Kinds of jobs"),
      h("div", { class: "row pills" }, info.job_types.map(({ name, chosen }) => h("label", { class: "check" },
        h("input", { type: "checkbox", value: name, checked: chosen, onchange: press(chooseKinds) }), name))),
      h("p", { class: "soft small" }, info.job_types.some((kind) => kind.chosen)
        ? "Only these are searched for and listed. Your choice is kept for the next time." : "Nothing is ticked, so every kind is searched for and listed.")));
  }

  /** Also decides which of the jobs found before are listed. */
  async function chooseKinds(event) {
    const { value } = event.target;
    const boxes = [...kinds.querySelectorAll("input")];
    const types = boxes.filter((box) => box.checked).map((box) => box.value);
    boxes.forEach((box) => { box.disabled = true; });
    try { info = await api("PUT", "/job-types", { types }); } finally { drawKinds(); drawSide(); draw(); }
    kinds.querySelector(`input[value="${value}"]`).focus();
  }

  const open = openFields(async (answers) => {
    await api("POST", "/run/fields", { question: run.question.id, answers });
    await refreshRun();
  });

  function drawBusy() {
    const { question } = run;
    if (question) open.show(question);
    const answer = (text) => async () => {
      await api("POST", "/run/answer", { question: question.id, answer: text });
      await refreshRun();
    };
    const stop = button(run.stopping ? "Stopping" : "Stop", async () => { await api("POST", "/run/stop"); await refreshRun(); });
    if (run.stopping) stop.disabled = true;
    fill(top, h("div", { class: "row spread" }, h("h1", {}, question ? "Your turn" : TASKS[run.task]), stop),
      question ? h("div", { class: "ask" }, question.job && h("p", { class: "soft" }, question.job), h("p", { class: "question" }, question.text),
        isPhone && ON_LAPTOP[question.kind] && h("p", { class: "soft" }, ON_LAPTOP[question.kind]), open,
        h("div", { class: "row choices" }, question.choices.length
          ? question.choices.map((choice, n) => button(CHOICES[choice] ?? choice, answer(choice), n ? "" : "go"))
          : button("Done, continue", answer(""), question.fields.length ? "" : "go")))
        : h("p", { class: "soft" }, run.task === "replies" ? "This takes some seconds. Nothing in your mail is changed."
          : "Leave the browser window open. You will be asked here when you are needed."));
  }

  function draw() {
    const { counts } = info;
    const review = counts.AWAITING_REVIEW ?? 0;
    const isIdle = run.state === "IDLE";
    const key = JSON.stringify([run.state, run.question?.id, run.question?.round, run.stopping, run.task, info.waiting, info.unchecked, info.prepared, counts]);
    setup.hidden = !isIdle || setup.children.length < 2;
    more.hidden = !isIdle;
    if (key !== shown) { // the buttons must not be replaced while somebody presses them
      shown = key;
      now.className = run.question ? "now waiting" : isIdle ? "now" : "now busy";
      isIdle ? drawIdle() : drawBusy();
      const next = info.waiting ? (info.prepared ? 2 : 1) : info.unchecked ? 0 : review ? 3 : -1;
      path.show([
        { label: "To check", count: info.unchecked, view: "unchecked" }, { label: "Suit you", count: info.waiting, view: "waiting" },
        { label: "Resume ready", count: info.prepared, view: "waiting" }, { label: "To confirm", count: review, view: "review" },
        { label: "Applied", count: counts.APPLIED ?? 0, view: "applied" },
      ], isIdle ? next : -1, run.state === "RUNNING" ? WORKS_TOWARDS[run.task] ?? -1 : -1);
      history.firstChild.textContent = isIdle ? "What the last run did" : "Everything it did so far";
      history.open = Boolean(run.question); // what was said before helps to answer
    }
    const lines = run.lines.join("\n").trim();
    history.hidden = !lines;
    latest.hidden = isIdle || Boolean(run.question);
    const last = lines.split("\n").pop().trim() || "Starting";
    if (latest.textContent !== last) latest.textContent = last;
    const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
    if (log.textContent !== lines) log.textContent = lines;
    if (atEnd) log.scrollTop = log.scrollHeight;
  }

  function drawNews() {
    fill(news,
    (info.counts.APPLIED || replies.latest.length > 0) && h("section", { class: "card stack" }, h("h2", {}, "News from companies"),
      replies.latest.slice(0, 5).map((reply) => h("p", { class: "small" },
        h("span", { class: `badge ${standingClass(reply.kind)}` }, STANDINGS[reply.kind]), ` ${reply.company}, ${reply.title}, ${ago(reply.received_at)}`)),
      !replies.latest.length && h("p", { class: "soft small" }, "Nobody has answered yet, as far as JobCopilot knows."),
      h("div", {}, info.gmail ? button("Check my mail", () => start("replies")) : h("a", { class: "button", href: "#accounts" }, "Connect Gmail")),
      !info.gmail && h("p", { class: "soft small" }, "Then JobCopilot can look for interview calls and rejections.")),
    replies.silent.length > 0 && h("section", { class: "card stack" }, h("h2", {}, "Ask for news?"),
      h("p", { class: "soft small" }, "Nobody answered these applications for a while. JobCopilot can write a short reminder, and you send it."),
      replies.silent.slice(0, 5).map((job) => h("div", {}, h("p", {}, h("b", {}, job.company), `, ${job.title}, applied ${ago(job.applied_at)}`),
        h("div", { class: "row" }, button("Write a reminder", () => remind(job.job_id, refresh)),
          button("Not needed", async () => { await api("POST", `/jobs/${job.job_id}/reminder`, { decision: "dismiss" }); await refresh(); }, "quiet"))))));
  }

  function drawSide() {
    const sites = info.portals.filter((p) => p.enabled);
    const started = sites.filter((site) => site.started_today > 0);
    const total = started.reduce((sum, site) => sum + site.started_today, 0);
    const meter = (name, text, part) => h("div", {}, h("div", { class: "row spread num" }, h("span", {}, name), h("span", { class: "soft" }, text)),
      h("div", { class: "meter" }, part > 0 && bar(Math.min(100, 100 * part))));
    const ofLimit = (site) => meter(portal(site.key), `${site.started_today} of ${site.daily_limit}`, site.daily_limit ? site.started_today / site.daily_limit : 0);
    const others = sites.filter((site) => !site.started_today);
    fill(side,
      h("section", { class: "card stack" }, h("h2", {}, "Today"),
        h("div", { class: "row" }, roll(h("span", { class: "big num" }), total, { write: whole }), h("span", { class: "soft" }, total === 1 ? "application started" : "applications started")),
        started.length > 0 && h("div", { class: "seats" }, started.map(ofLimit)),
        h("a", { class: "plainlink", href: "#costs", title: "Show the whole month" }, meter("AI cost", `$${info.ai_spent.toFixed(3)} of $${info.ai_limit.toFixed(2)}`, info.ai_limit ? info.ai_spent / info.ai_limit : 1)),
        others.length > 0 && h("details", {}, h("summary", {}, "Daily limits"), h("dl", { class: "facts num stack" }, others.map((site) => [h("dt", {}, portal(site.key)), h("dd", {}, `up to ${site.daily_limit}`)])),
          h("p", { class: "hint" }, "Spread them over the day. Many in a few minutes can get an account paused."))),
      (daily.time || daily.last) && h("section", { class: "card stack" }, h("h2", {}, "Daily search"),
        h("p", {}, daily.time ? `Every day at ${daily.time}.` : "Turned off."),
        daily.last && h("details", {}, h("summary", {}, `${daily.last.title}, ${ago(daily.last.ended_at)}`),
          h("pre", { class: "log" }, daily.last.lines.join("\n").trim())),
        daily.last?.has_problems && h("p", { class: "soft small" }, "Something needs you, for example a site where you must log in again. The report shows it.")),
      h("section", { class: "card stack" }, h("h2", {}, "New here?"),
        h("p", { class: "soft small" }, "See how forms are filled, on a made-up application. Nothing is sent."),
        h("div", {}, button("Open the practice form", () => start("practice")))));
  }

  function drawSetup() {
    const todo = (title, text, label, hash) => h("div", { class: "todo" }, h("h3", {}, title),
      h("a", { class: "button", href: hash }, label), h("p", { class: "soft small" }, text));
    const steps = [
      !info.has_resume && todo("Add your resume", "Without it, no application can be made.", "Show how", "#resume"),
      !info.has_titles && todo("Choose the roles you want", "The search needs at least one job title.", "Choose", "#settings"),
      !info.ai_ready && todo("Add an AI key", "It is needed to read job descriptions.", "Add it", "#accounts"),
      info.unconfirmed.length > 0 && todo("Check your resume points",
        `Some points for ${info.unconfirmed.join(" and ")} were drafted for you. Applying starts once you confirm them.`, "Check them", "#resume"),
      info.new_versions > 0 && todo("Check the texts for different jobs",
        "They let your resume sound like each job. They are used once you confirm them.", "Check them", "#resume"),
      !info.portals.some((p) => p.enabled && p.logged_in)
        && todo("Log in to your job sites", "Once per site. You log in yourself, in a browser window.", "Log in", "#accounts"),
    ].filter(Boolean);
    fill(setup, h("h2", {}, "Before you can apply"), ...steps);
  }

  const refresh = async () => {
    [info, daily, replies] = await Promise.all([api("GET", "/overview"), api("GET", "/daily"), api("GET", "/replies")]);
    drawSide(); drawNews();
  };
  const update = async (ended) => {
    if (!ended) draw(); // the page gets its news then
  };
  // The daily search works outside this window, so look again when the user comes back.
  const lookAgain = async () => {
    if (run.state !== "IDLE") return;
    try {
      await refresh();
      draw();
    } catch { /* shown when the user does something */ }
  };
  drawSetup(); drawKinds(); drawSide(); drawNews(); draw();
  run.listeners.add(update);
  renewPage = async () => { await refresh(); drawSetup(); drawKinds(); draw(); };
  window.addEventListener("focus", lookAgain);
  return () => { path.end(); run.listeners.delete(update); window.removeEventListener("focus", lookAgain); };
}

function bar(percent) {
  const element = h("i");
  element.style.width = `${percent}%`;
  return element;
}

const standingClass = (kind) => (kind === "REJECTED" ? "no" : ["TEST", "INTERVIEW", "OFFER"].includes(kind) ? "wait" : "");

/** An email that asks for news. The user checks it, adds an address if needed, and sends it. */
async function remind(id, again) {
  const written = await api("POST", `/jobs/${id}/reminder`, { decision: "draft" });
  const place = written.in_gmail ? "It is in your Gmail drafts" : `It is saved as ${written.path}`;
  toast(`${place}. ${written.to ? "Check it and send it." : "Add the recruiter's address, then send it."}`);
  await again();
}

const VIEWS = { waiting: "Waiting", unchecked: "Not checked", review: "To confirm", applied: "Applied", skipped: "Skipped", failed: "Closed or failed", all: "All" };

async function jobsPage(chosen) {
  let kind = VIEWS[chosen] ? chosen : "waiting";
  let page = 1;
  let current = null;
  let asked = 0; // counts what was opened, since answers can come in another order
  const search = h("input", { type: "search", placeholder: "Company, role or city", "aria-label": "Search jobs" });
  const tabs = h("div", { class: "tabs" }, Object.entries(VIEWS).map(([key, label]) => h("button", {
    type: "button", "data-view": key, "aria-pressed": "false", onclick: press(() => { kind = key; page = 1; current = null; return load(); }),
  }, label)));
  const list = h("div", { class: "list" });
  const detail = h("section", { class: "detail", "aria-live": "polite" });
  const back = h("button", { type: "button", class: "quiet back", onclick: () => history.back() }, "Back to the list");
  const panes = h("div", { class: "jobs" }, h("div", { class: "card pane" }, list), h("div", { class: "card pane" }, back, detail));
  let place = 0; // where the list was before a job covered it

  /** On a phone there is room for one of them. The phone's own way back leads to the list too. */
  function cover() {
    if (!isNarrow.matches || panes.classList.contains("open")) return;
    place = document.body.scrollTop;
    history.pushState({ job: true }, "");
    view.classList.add("covered-by-job");
    panes.classList.add("open");
    document.body.scrollTo(0, 0);
  }
  function uncover() {
    if (!panes.classList.contains("open")) return;
    view.classList.remove("covered-by-job");
    panes.classList.remove("open");
    document.body.scrollTo(0, place);
  }
  fill(view, 
    head("Jobs", null, h("a", { class: "button", href: "/api/jobs/export", download: "jobs.csv" }, "Download as CSV")),
    h("div", { class: "row spread" }, tabs, h("div", { class: "find" }, search)),
    panes);
  const slide = drop(tabs, "[aria-pressed=true]");

  async function load() {
    tabs.querySelectorAll("button").forEach((tab) => tab.setAttribute("aria-pressed", String(tab.dataset.view === kind)));
    slide();
    const query = new URLSearchParams({ view: kind, q: search.value, page });
    const found = await api("GET", `/jobs?${query}`);
    const doubts = found.doubts > 0 && h("div", { class: "card stack" },
      h("p", {}, `${found.doubts} of these jobs ${found.doubts === 1 ? "does" : "do"} not suit you, by your settings. The reason is below each one.`),
      h("div", {}, button("Move them to Skipped", async () => {
        if (!confirm("Move them to Skipped? If you did submit one of them, first press “I submitted it” there.")) return;
        const { moved } = await api("POST", "/jobs/unsuitable");
        toast(`${plural(moved, "job")} moved to Skipped.`); page = 1; current = null; await load();
      })));
    const unread = kind === "unchecked" && found.total > 0 && h("div", { class: "card stack" },
      h("p", {}, "Only the title and place of these are known. JobCopilot reads what they ask for, also on the company's own page, and keeps the ones that suit you."),
      h("div", {}, button("Check them now", () => start("check"), "go")));
    fill(list, doubts, unread, ...found.jobs.map(item), ...(found.total ? [pager(found)] : [empty()]));
    if (!found.jobs.some((job) => job.id === current)) current = null;
    if (current === null && found.jobs.length) await show(found.jobs[0].id);
    else if (current === null) fill(detail, h("p", { class: "soft" }, "Choose a job to see its details."));
  }

  const item = (job) => h("button", {
    type: "button", class: job.match ? "job matched" : "job", "data-id": job.id, "aria-current": String(job.id === current), onclick: press(async () => { await show(job.id); cover(); }),
  },
  job.match && dial(job.match),
  h("span", {}, h("b", {}, job.title || "Job without a title"),
  h("span", {}, [job.company, job.location].filter(Boolean).join(", ") || "Company not shown"),
  h("span", { class: "small soft" }, [
    job.job_type, job.needs, job.portals.map(portal).join(", "),
    ["waiting", "unchecked"].includes(kind) ? ago(job.posted_at) : (STANDINGS[job.standing] ?? REASONS[job.reason_code] ?? STATUSES[job.status]),
  ].filter(Boolean).join(" · ")),
  job.doubt && h("span", { class: "small doubt" }, `Does not suit you: ${job.doubt.split(/(?<=\.) /)[0]}`)));

  const pager = (found) => h("div", { class: "row spread small soft pager" },
    h("span", { class: "num" }, plural(found.total, "job")),
    found.pages > 1 && h("div", { class: "row" },
      page > 1 && button("Previous", () => { page -= 1; return load(); }),
      h("span", { class: "num" }, `${page} of ${found.pages}`),
      page < found.pages && button("Next", () => { page += 1; return load(); })));

  const empty = () => h("div", { class: "empty" }, h("h2", {}, search.value ? "No job matches your search" : "Nothing here yet"),
    kind === "waiting" && !search.value && h("p", {}, "Jobs appear here once their description was read and suits you."),
    kind === "waiting" && !search.value && h("div", { class: "row choices" }, button("Find new jobs", () => start("search"), "go"),
      button("See those not checked yet", () => { kind = "unchecked"; return load(); })));

  /** `part` is what to open, such as the letter that was just written. */
  async function show(id, part) {
    const mine = ++asked;
    const job = await api("GET", `/jobs/${id}`);
    if (mine !== asked) return; // another job was opened meanwhile
    current = id;
    list.querySelectorAll(".job").forEach((row) => row.setAttribute("aria-current", String(Number(row.dataset.id) === id)));
    const decide = (decision, question) => async () => {
      if (question && !confirm(question)) return;
      await api("POST", `/jobs/${id}/decision`, { decision });
      current = null;
      if (panes.classList.contains("open")) history.back();
      await load();
    };
    const link = webLink(job.url);
    const applied = job.status === "APPLIED";
    const needs = job.requirements;
    const facts = needs && Object.entries({
      Skills: needs.required_skills.map((group) => group.any_of.join(" or ")).join(", "),
      Experience: needs.experience.quote, Education: needs.education.quote, Notice: needs.notice.quote,
    }).map(([name, text]) => [h("dt", {}, name), h("dd", {}, text || "Not mentioned")]);
    fill(detail, 
      h("div", { class: "title" }, !applied && dial(job.match, "large"), h("div", {}, h("h2", {}, job.title || "Job without a title"),
        h("p", {}, [job.company, job.location, job.work_mode, job.job_type].filter(Boolean).join(", ")))),
      h("div", { class: "row" },
        h("span", { class: `badge ${applied || job.status === "READY" ? "" : job.status === "AWAITING_REVIEW" ? "wait" : "no"}` }, STATUSES[job.status]),
        job.standing && h("span", { class: `badge ${standingClass(job.standing)}` }, STANDINGS[job.standing]),
        h("span", { class: "small soft" }, `Posted ${ago(job.posted_at)}`)),
      !applied && !job.reason_code && !job.doubt && h("p", { class: "soft" }, job.match.why.join(" ")),
      job.reason_code && h("p", { class: "why" }, h("b", {}, `${REASONS[job.reason_code] ?? job.reason_code}. `), job.reason_detail ?? ""),
      job.doubt && h("p", { class: "why" }, h("b", {}, "Does not suit you. "), job.doubt),
      !job.reason_code && job.status === "FAILED" && job.reason_detail && h("p", { class: "why" }, job.reason_detail),
      h("div", { class: "row" },
        !applied && link && button(job.status === "AWAITING_REVIEW" ? "Continue applying" : "Apply", () => start("apply", link), "go"),
        job.status === "AWAITING_REVIEW" && button("I submitted it", decide("applied")),
        link && h("a", { class: "button", href: link, target: "_blank", rel: "noopener noreferrer" }, "Open the posting"),
        job.resumes[0] && button("See the resume", () => showPdf(`Resume for ${job.company || job.title}`, `/api/resumes/${job.resumes[0].id}.pdf`)),
        ["DISCOVERED", "READY", "AWAITING_REVIEW"].includes(job.status) && button("Skip", decide("skip"), "quiet"),
        !applied && job.status !== "AWAITING_REVIEW" && button("I already applied", decide("applied", "Mark this job as applied?"), "quiet"),
        applied && button("I did not apply", decide("undo"), "quiet"),
        ["SKIPPED_BY_USER", "FAILED"].includes(job.status) && button("Put back in the list", decide("retry"), "quiet")),
      applied && answers(job, () => show(id)),
      facts && h("dl", { class: "facts" }, facts),
      job.notes.length > 0 && h("div", {}, h("h3", {}, "Worth knowing"), job.notes.map((note) => h("p", { class: "soft" }, note))),
      job.jd_text && letterPart(job), job.jd_text && interviewPart(job),
      job.jd_text ? h("details", {}, h("summary", {}, "Full description"), h("p", { class: "jd" }, job.jd_text))
        : h("p", { class: "soft small" }, "The description is read when the job is opened."),
      h("details", {}, h("summary", {}, "History"), h("dl", { class: "facts small" }, job.events.map((event) => [
        h("dt", { class: "num" }, new Date(event.created_at).toLocaleString()), h("dd", {}, STATUSES[event.status] ?? event.status)]))));
    detail.scrollTop = 0;
    const opened = part && detail.querySelector(`[data-part=${part}]`);
    if (opened) { opened.open = true; opened.scrollIntoView({ block: "nearest" }); }
  }

  function letterPart(job) {
    if (!job.letter) {
      return h("div", {}, button("Write a cover letter", async () => {
        toast("Writing it. This takes some seconds."); await api("POST", `/jobs/${job.id}/letter`); await show(job.id, "letter");
      }));
    }
    const text = h("textarea", { rows: "14", "aria-label": "Cover letter", value: job.letter.text });
    const save = () => api("PUT", `/jobs/${job.id}/letter`, { text: text.value });
    return h("details", { "data-part": "letter" }, h("summary", {}, "Cover letter"), h("div", { class: "stack" },
      h("p", { class: "soft small" }, "Filled in where a form asks for one. It only says what your resume says. Change it as you like."), text,
      h("div", { class: "row" },
        button("Save", async () => { await save(); toast("Saved."); }),
        button("See it as a page", async () => { await save(); showPdf("Cover letter", `/api/jobs/${job.id}/letter.pdf`); }),
        button("Write it again", async () => {
          if (!confirm("Replace this letter with a new one?")) return;
          await api("DELETE", `/jobs/${job.id}/letter`); await api("POST", `/jobs/${job.id}/letter`); await show(job.id, "letter");
        }, "quiet"))));
  }

  function interviewPart(job) {
    const make = async () => {
      toast("Getting it ready. This takes some seconds."); await api("POST", `/jobs/${job.id}/interview`); await show(job.id, "interview");
    };
    const sheet = job.interview;
    if (!sheet) return h("div", {}, button("Get ready for the interview", make));
    const points = (list) => h("ul", {}, list.map((point) => h("li", {}, point)));
    return h("details", { "data-part": "interview" }, h("summary", {}, "Interview sheet"), h("div", { class: "stack sheet" },
      h("h3", {}, "Tell me about yourself"), h("p", {}, sheet.introduction),
      sheet.questions.length > 0 && [h("h3", {}, "Questions they may ask"), h("p", { class: "soft small" }, "Below each one is what you can talk about, from your resume."),
        h("ol", {}, sheet.questions.map((item) => h("li", {}, h("b", {}, item.question), points(item.points))))],
      sheet.skills.length > 0 && [h("h3", {}, "What they ask for, and your proof"),
        sheet.skills.map((item) => h("div", {}, h("b", {}, item.skill), item.points.length ? points(item.points)
          : h("p", { class: "soft" }, "Not in your resume. Say so honestly, and what you know that comes close.")))],
      h("h3", {}, "Questions you can ask"), points(sheet.to_ask),
      h("div", {}, button("Make it again", make, "quiet"))));
  }

  /** What the company answered, by email or in another way. */
  const answers = (job, again) => h("div", { class: "stack" }, h("h3", {}, "Their answers"),
    job.replies.map((reply) => h("div", { class: "row spread" },
      h("p", { class: "small" }, h("b", {}, STANDINGS[reply.kind]), ` ${ago(reply.received_at)}. `, reply.sender && `${reply.sender}: `, reply.subject),
      button(reply.sender ? "Not about this job" : "Remove", async () => { await api("DELETE", `/replies/${reply.id}`); await again(); await load(); }, "quiet"))),
    !job.replies.length && h("p", { class: "soft small" }, "None found so far."),
    h("div", { class: "row" }, h("label", { class: "row small" }, "I heard from them:", h("select", {
      onchange: press(async (event) => {
        await api("POST", `/jobs/${job.id}/standing`, { kind: event.target.value }); await again(); await load();
      }),
    }, h("option", { value: "" }, "Choose"), ["TEST", "INTERVIEW", "OFFER", "REJECTED", "NONE"].map((kind) => h("option", { value: kind }, STANDINGS[kind])))),
    button("Write a reminder", () => remind(job.id, again), "quiet")));

  let typing;
  search.addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(() => { page = 1; load().catch((e) => toast(e.message, true)); }, 250); });
  addEventListener("popstate", uncover);
  renewPage = async () => {
    const isOpen = panes.classList.contains("open");
    await load();
    if (current !== null) await show(current); else if (isOpen) history.back();
  };
  await load();
  return () => { removeEventListener("popstate", uncover); view.classList.remove("covered-by-job"); };
}

const KINDS = { ai: "AI jobs", data: "Data jobs", software: "Software jobs", other: "Other jobs" };

async function insightsPage() {
  const found = await api("GET", "/insights");
  const { total } = found;
  const share = (part, whole) => (whole ? `${Math.round((100 * part) / whole)}%` : "");
  const table = (label, rows, name) => h("div", { class: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, [label, "Found", "Suitable", "Applied", "Answered", "Good news"].map((title) => h("th", { scope: "col" }, title)))),
    h("tbody", {}, rows.map((row) => h("tr", {}, h("th", { scope: "row" }, name(row.name)),
      [row.found, row.suitable, row.applied].map((value) => h("td", {}, value)),
      h("td", {}, row.answered, " ", h("span", { class: "soft small" }, share(row.answered, row.applied))),
      h("td", {}, row.good, " ", h("span", { class: "soft small" }, share(row.good, row.applied))))))));
  const skills = (list, note) => h("div", { class: "skills" }, list.map((skill) => h("div", {},
    h("div", { class: "row spread" }, h("b", {}, skill.skill), h("span", { class: "soft small num" }, note(skill))),
    h("div", { class: "meter" }, bar((100 * skill.jobs) / found.jobs_read)))));
  const of = (skill) => `${skill.jobs} of ${plural(found.jobs_read, "job")}`;
  if (!total.found) {
    fill(view, head("Insights"), h("section", { class: "card empty" }, h("h2", {}, "Nothing to show yet"),
      h("p", {}, "After a search, this page shows which skills you miss most often and which sites bring answers."), button("Find new jobs", () => start("search"), "go")));
    return;
  }
  const most = Math.max(...found.left_out.map(([, jobs]) => jobs), 1);
  fill(view, head("Insights", "What the jobs found so far say about your search."), h("div", { class: "bento" },
    h("section", { class: `card stack ${found.strengths.length ? "s7" : ""}` }, h("h2", {}, "Skills you miss most often"),
      found.gaps.length ? [
        h("p", { class: "soft" }, "Counted in jobs that suit you or failed only on skills. Learning the first ones opens the most jobs. If you already know one, add it to your skills in ", h("a", { href: "#settings" }, "Settings"), "."),
        skills(found.gaps, (gap) => of(gap) + (gap.opens ? `, ${gap.opens} would suit you with it` : "")),
      ] : h("p", { class: "soft" }, found.jobs_read ? "None. You have every skill these jobs ask for." : "No description has been checked yet.")),
    found.strengths.length > 0 && h("section", { class: "card stack s5" }, h("h2", {}, "Your skills that are asked for most"), skills(found.strengths, of)),
    h("section", { class: `card stack ${found.left_out.length ? "s7" : ""}` }, h("h2", {}, "What leads to answers"),
      total.applied ? h("p", { class: "soft" }, `You applied to ${plural(total.applied, "job")}. ${total.answered} got a real answer, ${total.good} of them a test, an interview or an offer.${total.applied < 20 ? " With so few, the numbers can still be chance." : ""}`)
        : h("p", { class: "soft" }, "The last three columns fill up once you apply."),
      table("Site", found.sites, portal), table("Kind of job", found.kinds, (kind) => KINDS[kind])),
    found.left_out.length > 0 && h("section", { class: "card stack s5" }, h("h2", {}, "Why jobs were left out"),
      h("div", { class: "skills" }, found.left_out.map(([reason, jobs]) => h("div", {},
        h("div", { class: "row spread" }, h("span", {}, REASONS[reason] ?? reason), h("span", { class: "num" }, jobs)), h("div", { class: "meter" }, bar((100 * jobs) / most))))),
      h("p", { class: "soft small" }, "If a reason surprises you, change it in ", h("a", { href: "#settings" }, "Settings"), "."))));
}

const monthName = (month, style = "long") => new Date(`${month}-01T12:00`).toLocaleDateString("en", { month: style, year: "numeric" });
const dollars = (amount) => `$${amount.toFixed(amount && amount < 0.1 ? 3 : 2)}`;

/** One bar for each day of a month. The values are also on hover, on focus and in the table. */
function dayChart(days) {
  const highest = Math.max(...days.map((day) => day.cost));
  const unit = 10 ** Math.floor(Math.log10(highest));
  const step = [0.25, 0.5, 1, 2.5].map((part) => part * unit).find((size) => highest / size <= 4);
  const steps = Math.ceil(highest / step - 1e-9);
  let digits = 2;
  while (Math.abs(step * 10 ** digits - Math.round(step * 10 ** digits)) > 1e-6) digits += 1;
  const long = (day) => new Date(`${day}T12:00`).toLocaleDateString("en", { weekday: "short", day: "numeric", month: "short" });
  const today = new Date().toLocaleDateString("en-CA");
  const tip = h("div", { class: "tip", hidden: true });
  const show = (event, { day, cost, requests }) => {
    fill(tip, h("b", { class: "num" }, dollars(cost)), h("span", { class: "soft small" }, `${long(day)}, ${plural(requests, "request")}`));
    tip.hidden = false;
    const column = event.currentTarget, room = column.parentElement.clientWidth - tip.offsetWidth;
    tip.style.left = `${Math.max(0, Math.min(room, column.offsetLeft + (column.offsetWidth - tip.offsetWidth) / 2))}px`;
  };
  const columns = days.map((item) => {
    const fillOf = h("i");
    fillOf.style.height = `${(100 * item.cost) / (steps * step)}%`;
    const number = Number(item.day.slice(8));
    fillOf.style.setProperty("--n", number);
    return h("div", { class: `day ${item.cost ? "" : "none"}`, tabindex: item.cost ? "0" : undefined, role: "img",
      "aria-label": `${long(item.day)}: ${dollars(item.cost)}, ${plural(item.requests, "request")}`,
      onpointerenter: (event) => show(event, item), onpointerleave: () => { tip.hidden = true; },
      onfocus: (event) => show(event, item), onblur: () => { tip.hidden = true; } },
    fillOf, h("span", { class: item.day === today ? "current" : number === 1 || number % 5 === 0 ? "" : "minor" }, number));
  });
  const lines = Array.from({ length: steps + 1 }, (_, n) => {
    const line = h("div", { class: "level", "aria-hidden": "true" }, h("span", { class: "num" }, n ? `$${(n * step).toFixed(digits)}` : "$0"));
    line.style.bottom = `${(100 * n) / steps}%`;
    return line;
  });
  return h("div", { class: "daily" }, h("div", { class: "levels" }, lines), h("div", { class: "days" }, columns, tip));
}

async function costsPage() {
  let month;
  const box = h("div", { class: "stack" });
  async function load(wanted) {
    box.setAttribute("aria-busy", "true");
    const found = await api("GET", `/costs${wanted ? `?month=${wanted}` : ""}`);
    box.removeAttribute("aria-busy");
    month = found.month;
    const names = Object.keys(found.months), at = names.indexOf(month);
    const used = found.days.filter((day) => day.requests);
    const top = used.reduce((a, b) => (b.cost > (a?.cost ?? -1) ? b : a), null);
    const figure = (label, value, note) => h("div", { class: "card" }, h("span", { class: "soft" }, label), roll(h("b", { class: "big num" }), value, { write: dollars }), note && h("span", { class: "soft small" }, note));
    const turn = (n, label, sign) => h("button", { type: "button", class: "quiet", "aria-label": label, disabled: !names[n], onclick: () => load(names[n]) }, sign);
    fill(box,
      h("div", { class: "row" }, turn(at - 1, "Month before", "\u2190"),
        h("select", { "aria-label": "Month", onchange: (event) => load(event.target.value) },
          names.toReversed().map((name) => h("option", { value: name, selected: name === month }, monthName(name)))),
        turn(at + 1, "Month after", "\u2192")),
      h("div", { class: "sums" },
          figure(`Spent in ${monthName(month)}`, found.total, plural(found.requests, "request")),
          used.length > 0 && figure("On a day with use", found.total / used.length, `on average, over ${plural(used.length, "day")}`),
          top && figure("Most on one day", top.cost, `${new Date(`${top.day}T12:00`).toLocaleDateString("en", { day: "numeric", month: "long" })}, of ${dollars(found.daily_limit)} allowed`)),
      h("div", { class: "bento" }, h("section", { class: `card stack grow ${found.models.length ? "s8" : ""}` }, h("h2", {}, "Day by day"),
        found.total > 0 ? [dayChart(found.days),
          h("details", {}, h("summary", {}, "Show as a table"), h("div", { class: "scroll" }, h("table", {},
            h("thead", {}, h("tr", {}, ["Day", "Cost", "Requests"].map((title) => h("th", { scope: "col" }, title)))),
            h("tbody", {}, used.map((day) => h("tr", {}, h("th", { scope: "row" }, new Date(`${day.day}T12:00`).toLocaleDateString("en", { day: "numeric", month: "long" })),
              h("td", {}, `$${day.cost.toFixed(4)}`), h("td", {}, day.requests)))))))]
          : h("p", { class: "soft" }, "No AI was used in this month.")),
      found.models.length > 0 && h("section", { class: "card stack s4" }, h("h2", {}, "By AI model"),
        h("div", { class: "skills" }, found.models.map((model) => h("div", {},
          h("div", { class: "row spread" }, h("b", {}, model.model),
            h("span", { class: "num" }, dollars(model.cost), " ", h("span", { class: "soft small" }, `${plural(model.requests, "request")}, ${model.tokens.toLocaleString("en")} tokens`))),
          h("div", { class: "meter" }, bar(found.total ? (100 * model.cost) / found.total : 0))))))),
      h("p", { class: "hint" }, "Worked out by JobCopilot from the tokens of each request and the prices of the providers. Their own bill can differ a little. The limit for a day is in ", h("a", { href: "#settings" }, "Settings"), "."));
  }
  fill(view, head("AI costs", "What reading jobs, making resumes and answering forms costs."), box);
  await load();
}

/** A long page, with the names of its parts beside it. */
function parted(sections, ...after) {
  const shown = sections.filter(Boolean);
  const links = shown.map((section) => h("button", { type: "button", onclick: () => section.scrollIntoView({ block: "start" }) }, section.querySelector("h2").textContent));
  const rail = h("div", { class: "parts", role: "navigation", "aria-label": "On this page" }, links);
  links[0]?.setAttribute("aria-current", "true");
  const slide = drop(rail, "[aria-current]");
  const watch = new IntersectionObserver((seen) => seen.forEach(({ target, isIntersecting }) => {
    if (!isIntersecting) return;
    links.forEach((link, n) => { if (shown[n] === target) link.setAttribute("aria-current", "true"); else link.removeAttribute("aria-current"); });
    slide();
  }), { rootMargin: "-15% 0px -75%" });
  shown.forEach((section) => watch.observe(section));
  return h("div", { class: "parted" }, rail, h("div", { class: "stack" }, shown, after));
}

/** Edits a list of similar things, such as projects. `row` makes the fields of one of them. */
function listEditor(items, noun, blank, row) {
  const box = h("div", { class: "stack" });
  function draw() {
    fill(box, items.map((item, index) => h("div", { class: "item" }, h("div", { class: "fields" }, row(item)),
      h("button", { type: "button", class: "quiet", onclick: () => { items.splice(index, 1); draw(); } }, `Remove this ${noun}`))),
    h("div", {}, h("button", { type: "button", onclick: () => { items.push(blank()); draw(); } }, `Add a ${noun}`)));
  }
  draw();
  return box;
}

const textField = (data, key, label, props = {}) => h("label", { class: props.wide ? "wide" : undefined }, h("b", {}, label),
  h("input", { value: data[key] ?? "", type: props.type, required: props.required, onchange: (event) => {
    const text = event.target.value.trim();
    data[key] = props.type === "number" ? (text ? Number(text) : null) : text;
  } }));

const pointsField = (data, label) => h("label", { class: "wide" }, h("b", {}, label), h("textarea", {
  rows: "3", value: data.bullets.join("\n\n"),
  onchange: (event) => { data.bullets = splitPoints(event.target.value); },
}), h("p", { class: "hint" }, "Leave an empty line between two points."));

const splitPoints = (text) => text.split(/\n\s*\n/).map((point) => point.replace(/\s+/g, " ").trim()).filter(Boolean);

const FOCUS = { ai: "For AI jobs", data: "For data jobs", software: "For software jobs" };

/** Other wordings, projects and skills. None of them is used before the user calls it true. */
function versionsCard(resume, versions, unconfirmed) {
  const open = new Set(unconfirmed);
  const oneLine = (text) => text.replace(/\s+/g, " ").trim();
  const part = (title, texts, ...content) => {
    const wait = texts.some((text) => open.has(text));
    return h("details", {}, h("summary", {}, title, wait && h("span", { class: "badge wait" }, "New")), h("div", { class: "stack" }, content));
  };
  const points = [...resume.experience.map((job) => [job.company, job.bullets]), ...resume.projects.map((project) => [project.name, project.bullets])];
  const bulletsShown = new Set(points.flatMap(([, bullets]) => bullets));
  const wordings = points.map(([name, bullets]) => {
    const entries = bullets.map((point) => {
      let entry = versions.points.find((known) => known.point === point);
      if (!entry) versions.points.push(entry = { point, ai: "", data: "", software: "" });
      return entry;
    });
    return part(name, entries.flatMap((entry) => Object.keys(FOCUS).map((focus) => entry[focus])), entries.map((entry) => h("div", { class: "item" },
      h("p", {}, entry.point), h("div", { class: "fields" }, Object.entries(FOCUS).map(([focus, label]) => h("label", { class: "wide" }, h("b", {}, label),
        h("textarea", { rows: "2", value: entry[focus], placeholder: "Same as above", onchange: (event) => { entry[focus] = oneLine(event.target.value); } })))))));
  });
  const save = (confirmed) => async () => {
    document.activeElement?.blur();
    // Wordings of a point that is gone are not on the page, so they must not be confirmed with it.
    versions.points = versions.points.filter((entry) => bulletsShown.has(entry.point) && (entry.ai || entry.data || entry.software));
    await api("PUT", "/resume/versions", { versions, confirmed });
    toast(confirmed ? "Saved. New resumes use these texts." : "Saved. New texts are used once you confirm them.");
    await resumePage();
  };
  return h("section", { class: `card stack entry ${open.size ? "open" : ""}` },
    h("div", { class: "row spread" }, h("div", {}, h("h2", {}, "For different jobs"),
      h("p", { class: "soft" }, "The same facts in other words, and more projects and skills. Each resume takes what is closest to the job.")),
      h("span", { class: `badge ${open.size ? "wait" : ""}` }, open.size ? `${open.size} to check` : "Confirmed")),
    open.size > 0 && h("p", {}, "Some of these texts are new. Correct anything that is not exactly true, then confirm. Until then they are not used."),
    wordings,
    part("Last sentence of the summary", versions.closings, h("label", {}, h("b", {}, "Endings to choose from"),
      h("textarea", { rows: "4", value: versions.closings.join("\n\n"), onchange: (event) => { versions.closings = splitPoints(event.target.value); } }),
      h("p", { class: "hint" }, "Leave an empty line between two sentences. The end of your own summary is always a choice."))),
    part("More projects", versions.projects.flatMap((project) => project.bullets), listEditor(versions.projects, "project", () => ({ name: "", link: null, technologies: [], bullets: [] }), projectFields)),
    part("More skills", versions.skills.flatMap((group) => group.skills), h("p", { class: "soft" }, "Shown only if the job asks for them."),
      listEditor(versions.skills, "group", () => ({ name: "", skills: [] }), skillFields)),
    h("div", { class: "row" }, open.size ? [button("Everything here is true", save(true), "go"), button("Save, confirm later", save(false))]
      : button("Save changes", save(true))));
}

const COVERED = { same: "another name for", part: "part of", general: "covered by" };

/** What jobs asked for and the user's own skills cover. Each can be refused, and then never counts again. */
function coveredCard(skills) {
  const rows = skills.map(({ wanted, held, relation }) => h("li", { class: "row spread" },
    h("span", {}, h("b", {}, wanted), h("span", { class: "soft" }, `, ${COVERED[relation]} ${held}`)),
    button("I don't know this", async () => {
      await api("POST", "/resume/skills/refuse", { wanted });
      toast(`${wanted} is not used any more.`);
      await resumePage();
    }, "quiet")));
  return h("section", { class: "card stack" },
    h("div", { class: "row spread" }, h("div", {}, h("h2", {}, "Skills that yours cover"),
      h("p", { class: "soft" }, "Jobs asked for these, and you know them because of a skill you have. They count as known, and the resume names them if the job does.")),
      h("span", { class: "badge" }, skills.length)),
    skills.length ? h("details", {}, h("summary", {}, "See all"), h("ul", { class: "covered" }, rows))
      : h("p", { class: "soft" }, "None yet. They are found while jobs are checked."));
}

const projectFields = (project) => [
  textField(project, "name", "Name", { required: true, wide: true }),
  h("div", { class: "wide" }, h("div", { class: "label" }, "Technologies"), tagEditor(project.technologies, "technologies")),
  pointsField(project, "Points")];

const skillFields = (group) => [
  textField(group, "name", "Group", { required: true, wide: true }),
  h("div", { class: "wide" }, h("div", { class: "label" }, "Skills"), tagEditor(group.skills, "skills"))];

async function resumePage() {
  const [resume, { versions, unconfirmed }, covered] = await Promise.all([api("GET", "/resume"), api("GET", "/resume/versions"), api("GET", "/resume/skills")]);
  if (!resume) {
    fill(view, head("Resume"), h("section", { class: "card empty" }, h("h2", {}, "No resume yet"),
      h("p", {}, "Save it as base_resumes/main.json in your data folder. The README shows how.")));
    return;
  }
  const { contact } = resume;
  const experience = resume.experience.map((job, index) => {
    const text = h("textarea", { "aria-label": `Points for ${job.company}`, rows: "4", value: job.bullets.join("\n\n") });
    const save = (confirmed) => async () => {
      await api("PUT", `/resume/experience/${index}`, { company: job.company, bullets: splitPoints(text.value), confirmed });
      toast(confirmed ? "Saved. Every point is confirmed." : "Saved.");
      await resumePage();
    };
    return h("section", { class: `card stack entry ${job.confirmed ? "" : "open"}` },
      h("div", { class: "row spread" }, h("div", {}, h("h2", {}, job.role), h("p", { class: "soft" }, `${job.company}, ${job.dates}`)),
        h("span", { class: `badge ${job.confirmed ? "" : "wait"}` }, job.confirmed ? "Confirmed" : "Please check")),
      !job.confirmed && h("p", {}, "These points were drafted for you. Correct anything that is not exactly true, then confirm."),
      text, h("p", { class: "hint" }, "Leave an empty line between two points."),
      h("div", { class: "row" }, job.confirmed ? button("Save changes", save(true))
        : [button("Everything here is true", save(true), "go"), button("Save, confirm later", save(false))]));
  });
  fill(view, 
    head("Resume", "Each application gets its own one-page version, put together from the texts on this page to suit the job.",
      button("See it as a page", () => showPdf("Your general resume", "/api/resume.pdf"))),
    h("div", { class: "entries" }, experience),
    versionsCard(resume, versions, unconfirmed),
    coveredCard(covered),
    h("form", { class: "stack", onsubmit: press(async () => {
      document.activeElement?.blur();
      await api("PUT", "/resume", resume);
      toast("Saved. New resumes use this.");
      await resumePage();
    }) },
    h("section", { class: "card stack" }, h("h2", {}, "About you"), h("div", { class: "fields" },
      textField(contact, "name", "Name", { required: true }), textField(contact, "email", "Email", { required: true, type: "email" }),
      textField(contact, "phone", "Phone", { required: true }), textField(contact, "city", "City"),
      contact.links.map((link) => textField(link, "url", `${link.text} link`, { required: true, type: "url" })),
      h("label", { class: "wide" }, h("b", {}, "Summary"), h("textarea", { rows: "3", value: resume.summary,
        onchange: (event) => { resume.summary = event.target.value.replace(/\s+/g, " ").trim(); } })))),
    h("section", { class: "card stack" }, h("h2", {}, "Projects"),
      h("p", { class: "soft" }, "Your main ones. AI jobs get these. Other jobs get at least one of them, and data analyst jobs can get two others from the list above."),
      listEditor(resume.projects, "project", () => ({ name: "", link: null, technologies: [], bullets: [] }), projectFields)),
    h("section", { class: "card stack" }, h("h2", {}, "Skills"),
      listEditor(resume.skills, "group", () => ({ name: "", skills: [] }), skillFields)),
    h("section", { class: "card stack" }, h("h2", {}, "Education"),
      listEditor(resume.education, "school", () => ({ institution: "", degree: "", dates: "", location: "" }), (school) => [
        textField(school, "institution", "School", { required: true }), textField(school, "degree", "Degree", { required: true }),
        textField(school, "dates", "Dates"), textField(school, "location", "Place")])),
    h("div", { class: "save" }, h("span", {}, "Write only what is true."), h("button", { class: "go" }, "Save resume"))));
}

async function answersPage(answers) {
  answers = Array.isArray(answers) ? answers : await api("GET", "/answers");
  fill(view, 
    head("Answers", "What you typed into forms before. JobCopilot fills it in when a question means the same, however it is worded, and works out answers to new questions from it. What it worked out is listed for you to check before you submit."),
    h("section", { class: "card stack" }, answers.length ? answers.map((saved) => {
      const text = h("textarea", { rows: "1", "aria-label": saved.question, value: saved.answer });
      return h("div", { class: "answer" },
        h("div", {}, h("b", {}, saved.question), saved.also.length > 0 && h("p", { class: "small soft" }, `Also asked as ${saved.also.join(", ")}`), h("p", { class: "small soft" }, saved.company ? `Only for ${saved.company}` : saved.personal ? "Personal. Stays on this computer" : "Used everywhere")),
        text, h("div", { class: "row" },
          button("Save", async () => { await api("PUT", `/answers/${saved.id}`, { answer: text.value }); toast("Saved."); }),
          button("Forget", async () => answersPage(await api("DELETE", `/answers/${saved.id}`)), "quiet")));
    }) : h("div", { class: "empty" }, h("h2", {}, "No answers yet"),
      h("p", {}, "Type your answers into a form once, and they are listed here."))),
    h("p", { class: "hint" }, "Personal answers, such as gender or date of birth, are saved only on this computer and never sent to the AI. Other answers may be sent to it, but no pay and no contact details. Aadhaar, PAN, bank details, passwords, and boxes that say \"I agree\" are never saved. You fill those in yourself."));
}

/** The login that JobCopilot types itself. The password only goes to this computer, and never comes back. */
function siteLoginCard(login, info) {
  const email = h("input", { type: "email", required: true, autocomplete: "off", value: login.email || info.email });
  const password = h("input", { type: "password", autocomplete: "new-password", required: !login.saved, placeholder: login.saved ? "Saved. Type here only to change it." : "" });
  const creates = h("input", { type: "checkbox", checked: login.creates_accounts });
  const asks = h("input", { type: "checkbox", checked: login.asks_first });
  const states = { CREATED: "Account created by JobCopilot", USED: "Logged in", ALLOWED: "Allowed", REFUSED: "Refused your login. Save it again to try once more" };
  return h("section", { class: "card stack", id: "site-login" },
    h("div", { class: "row spread" }, h("h2", {}, "Login for job and company sites"),
      h("span", { class: `badge ${login.saved ? "" : "no"}` }, login.saved ? "Saved" : "Not saved")),
    h("p", { class: "soft" }, "JobCopilot types this wherever a site asks for a login, so you need not wait at the window. The password is encrypted on this computer and is not shown again."),
    secret(h("form", { class: "stack", onsubmit: press(async () => {
      await api("PUT", "/site-login", { email: email.value, password: password.value || null, creates_accounts: creates.checked, asks_first: asks.checked });
      toast("Saved."); await accountsPage();
    }) },
    h("div", { class: "fields" }, h("label", {}, h("b", {}, "Email"), email), h("label", {}, h("b", {}, "Password"), password)),
    h("div", {}, h("label", { class: "check" }, creates, "Create an account where I have none, and accept that site's terms and privacy notice for it"),
      h("p", { class: "hint" }, "Never on the sites below, such as LinkedIn. Boxes for adverts and newsletters stay empty.")),
    h("div", {}, h("label", { class: "check" }, asks, "Ask me once before using it on a site JobCopilot does not know"),
      h("p", { class: "hint" }, "Fake job adverts lead to pages that collect passwords. Known systems such as Workday and Oracle are used without asking.")),
    h("p", { class: "hint" }, info.gmail ? "Codes that a site sends to your Gmail are read and typed in too." : "Connect Gmail below, so that JobCopilot can also read the codes that sites send you."),
    h("p", { class: "hint" }, "Do not use the password of your Gmail here. Whoever gets that one can open all your accounts."),
    h("div", { class: "row" }, h("button", { class: login.saved ? "" : "go" }, "Save login"),
      login.saved && button("Forget it", async () => { await api("DELETE", "/site-login"); toast("Forgotten."); await accountsPage(); }, "quiet")))),
    login.accounts.length > 0 && h("details", {}, h("summary", {}, `Used on ${plural(login.accounts.length, "site")}`),
      login.accounts.map((account) => h("p", { class: "small" }, h("b", {}, account.site), `, ${account.email}. ${states[account.state]}, ${ago(account.used_at)}.`))));
}

async function accountsPage() {
  const [info, login, ai] = await Promise.all([api("GET", "/overview"), api("GET", "/site-login"), api("GET", "/ai")]);
  const password = h("input", { type: "password", autocomplete: "off", "aria-label": "Gmail app password", required: true });
  const site = (p) => h("div", { class: "row spread site" },
    h("div", {}, h("h3", {}, portal(p.key)), h("span", { class: `badge ${p.logged_in ? "" : "no"}` }, p.logged_in ? "Logged in" : "Not logged in")),
    button(p.logged_in ? "Log in again" : "Log in", () => start("login", p.key), p.logged_in ? "quiet" : ""));
  fill(view, 
    head("Accounts", "Logins are encrypted and can only be read by your Windows user on this computer."),
    parted([siteLoginCard(login, info),
      h("section", { class: "card stack" }, h("h2", {}, "Job sites"),
        h("p", { class: "soft" }, login.saved ? "JobCopilot logs in with your saved login. If a site wants something else, you do that in the window that opens."
          : "A browser window opens with the site's own login page. Log in there with your email, not with Google."),
        h("div", { class: "sites" }, info.portals.map(site))),
      h("section", { class: "card stack" }, h("div", { class: "row spread" }, h("h2", {}, "Gmail"),
        h("span", { class: `badge ${info.gmail ? "" : "no"}` }, info.gmail ? "Connected" : "Optional")),
      h("p", { class: "soft small" }, "Puts emails in your drafts, which you send. Also looks for answers: only emails that name a company you applied to are read, on this computer, and they stay unread. While a site waits for a code it sent you, the newest emails are looked at too."),
      secret(h("form", { class: "stack", onsubmit: press(async () => {
        await api("POST", "/gmail", { password: password.value });
        toast("Gmail works."); await accountsPage();
      }) },
      h("label", {}, h("b", {}, "App password for ", info.email), password),
      h("p", { class: "hint" }, "16 letters from ", h("a", { href: "https://myaccount.google.com/apppasswords", target: "_blank", rel: "noopener noreferrer" }, "Google's app password page"), ". Not your normal password."),
      h("div", {}, h("button", {}, info.gmail ? "Replace" : "Connect"))))),
      aiCard(ai, info)]));
}

const AI_TASKS = {
  read: "Read job descriptions", answer: "Match answers to questions in forms", resume: "Choose what goes into a resume",
  write: "Write letters, emails and interview sheets",
};

/** Keys of the AI providers, and which model does which work. */
function aiCard(ai, info) {
  const price = (model) => `$${(model.cost * 100).toFixed(2)} per 100`;
  const provider = (p) => {
    const key = h("input", { type: "password", autocomplete: "off", "aria-label": `${p.label} API key`, required: true });
    return h("div", { class: "stack" },
      h("div", { class: "row spread" }, h("h3", {}, p.label),
        h("span", { class: `badge ${p.has_key ? "" : "no"}` }, p.has_key ? "Key saved" : "No key")),
      secret(h("form", { class: "stack", onsubmit: press(async () => {
        const { cost } = await api("POST", `/ai/keys/${p.key}`, { key: key.value });
        toast(`The key works. Trying it cost $${cost.toFixed(5)}.`); await accountsPage();
      }) },
      h("label", {}, h("b", {}, p.has_key ? "New API key" : "API key"), key),
      h("p", { class: "hint" }, p.key_start && `Starts with ${p.key_start}. `, "Make one on ",
        h("a", { href: p.key_page, target: "_blank", rel: "noopener noreferrer" }, `${p.label}'s key page`), "."),
      p.note && h("p", { class: "hint" }, p.note),
      h("div", { class: "row" }, h("button", {}, p.has_key ? "Replace" : "Save"),
        p.can_forget && button("Remove", async () => {
          if (!confirm(`Remove the ${p.label} key from JobCopilot?`)) return;
          await api("DELETE", `/ai/keys/${p.key}`); toast("Removed."); await accountsPage();
        }, "quiet")))));
  };
  const work = (task) => {
    const [automatic] = task.automatic;
    const option = (model) => h("option", { value: model.id, disabled: !model.has_key },
      `${model.label}, ${price(model)}${model.has_key ? "" : " (no key)"}`);
    const choice = h("select", { onchange: press(async () => {
      await api("POST", "/ai/models", { task: task.key, model: choice.value || null });
      toast("Saved.");
    }) },
    h("option", { value: "" }, automatic ? `Automatic: ${automatic.label}, ${price(automatic)}` : "Automatic"),
    task.models.map(option));
    choice.value = task.chosen ?? "";
    return h("label", {}, h("b", {}, AI_TASKS[task.key]), choice);
  };
  return h("section", { class: "card stack" }, h("h2", {}, "AI"),
    h("p", { class: "soft small" }, `One key is enough. Each kind of work gets the cheapest model that was tested for it. If you save more keys, another cheap model steps in when a provider does not work. Together they stay within your limit of $${info.ai_limit.toFixed(2)} a day.`),
    h("div", { class: "pairs" }, ai.providers.map(provider)),
    h("h3", {}, "Which model does what"),
    h("p", { class: "soft small" }, "The prices are for 100 usual requests, such as reading 100 job descriptions."),
    h("div", { class: "pairs" }, ai.tasks.map(work)));
}

function tagEditor(values, label) {
  const input = h("input", { placeholder: "Add one, then press Enter", "aria-label": `Add to ${label}` });
  const box = h("div", { class: "tags" });
  const add = () => { const text = input.value.trim(); input.value = ""; if (text && !values.includes(text)) { values.push(text); draw(); } };
  function draw(focus) {
    fill(box, ...values.map((value, index) => h("span", {}, value,
      h("button", { type: "button", "aria-label": `Remove ${value}`, onclick: () => { values.splice(index, 1); draw(true); } }, "×"))), input);
    if (focus) input.focus();
  }
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); add(); input.focus(); } });
  input.addEventListener("blur", add);
  draw();
  return box;
}

const MAX_SUGGESTED = 7;
let pickers = 0;

/**
 * A list of words with suggestions. `options` are {name, about, also}: offered while typing, also by another name.
 * `similar` returns what to suggest next, from what is chosen. With `strict`, a half-typed word is never added by itself.
 */
function pickEditor(values, label, { options, similar, strict, more }) {
  const id = `picker-${++pickers}`;
  const fold = (text) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9+#]+/g, " ").trim();
  const known = options.map((option) => ({ ...option, words: [option.name, ...(option.also ? option.also.split(", ") : [])].map(fold) }));
  const has = (name) => values.some((value) => fold(value) === fold(name));
  const exact = (text) => known.find((option) => option.words.includes(fold(text)));
  const input = h("input", { placeholder: strict ? "Type a city" : "Type a role", "aria-label": `Add to ${label}`, role: "combobox", "aria-expanded": "false", "aria-autocomplete": "list", "aria-controls": id, autocomplete: "off" });
  const list = h("div", { class: "options", role: "listbox", id, "aria-label": `${label} to choose from`, hidden: true });
  const box = h("div", { class: "tags" });
  const next = h("div", { class: "row pills next" });
  let shown = [], taken = [], at = -1, asked = 0;

  function add(name) {
    input.value = "";
    if (name && !has(name)) { values.push(name); draw(); }
    find();
  }
  /** Names that start with the text come first, then other names that do, then those with a later word that does. */
  function find() {
    const text = fold(input.value);
    const rank = ({ words }) => words[0].startsWith(text) ? 0 : words.some((word) => word.startsWith(text)) ? 1 : words.some((word) => word.includes(` ${text}`)) ? 2 : 3;
    const fitting = text ? known.filter((option) => rank(option) < 3).sort((a, b) => rank(a) - rank(b)) : [];
    shown = fitting.filter(({ name }) => !has(name)).slice(0, MAX_SUGGESTED);
    taken = shown.length ? [] : fitting.filter(({ name }) => has(name)).map(({ name }) => name);
    at = strict && shown.length ? 0 : -1;
    drawOptions(text);
  }
  function drawOptions(text) {
    const isNew = text && !shown.length && !taken.length && !has(input.value);
    fill(list, shown.map((option, n) => h("div", { class: "option", role: "option", id: `${id}-${n}`, "aria-selected": String(n === at), onpointerdown: (event) => { event.preventDefault(); add(option.name); } },
      h("span", {}, option.name), h("span", { class: "soft small" }, [option.also && `also ${option.also}`, option.about].filter(Boolean).join(" · ")))),
    taken.length > 0 && h("p", { class: "soft small" }, `Already in your list: ${taken.join(", ")}.`),
    isNew && h("p", { class: "soft small" }, strict ? "No city in India by that name is known here. Check the spelling, or press Enter to add it anyway." : "Press Enter to add it."));
    list.hidden = !list.childElementCount;
    if (!list.hidden) list.scrollIntoView({ block: "nearest" });
    input.setAttribute("aria-expanded", String(!list.hidden));
    if (at >= 0) input.setAttribute("aria-activedescendant", `${id}-${at}`); else input.removeAttribute("aria-activedescendant");
  }
  const close = () => { shown = []; taken = []; at = -1; drawOptions(""); };

  function draw(focus) {
    fill(box, values.map((value, index) => h("span", {}, value,
      h("button", { type: "button", "aria-label": `Remove ${value}`, onclick: () => { values.splice(index, 1); draw(true); } }, "×"))), input);
    if (focus) input.focus();
    drawNext();
  }
  async function drawNext() {
    const turn = ++asked;
    const names = (await similar(values)).filter((name) => !has(name)).slice(0, MAX_SUGGESTED);
    if (turn !== asked) return; // something else was chosen meanwhile
    fill(next, names.length > 0 && h("span", { class: "soft small" }, more), names.map((name) => h("button", { type: "button", class: "add", "aria-label": `Add ${name}`, onclick: () => { values.push(name); draw(); } }, name)));
  }

  input.addEventListener("input", find);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      const text = input.value.trim();
      add((at >= 0 ? shown[at] : exact(text))?.name ?? text);
      input.focus();
    } else if (event.key === "Escape") close();
    else if ((event.key === "ArrowDown" || event.key === "ArrowUp") && shown.length) {
      event.preventDefault();
      at = (at + (event.key === "ArrowDown" ? 1 : shown.length - 1 + (at < 0))) % shown.length;
      drawOptions(input.value);
    }
  });
  input.addEventListener("blur", () => {
    const option = exact(input.value);
    if (option) add(option.name); else if (!strict) add(input.value.trim());
    close();
  });
  draw();
  return h("div", { class: "picker" }, box, list, next);
}

const boardName = (link) => decodeURIComponent(new URL(link).pathname.split("/")[1] ?? link);

/** Career pages to watch: found by name or link, or picked from the suggestions. */
function companyEditor(links, suggestions) {
  const input = h("input", { placeholder: "Company name, or the link of one of its jobs", "aria-label": "Company to watch" });
  const chosen = h("div", { class: "tags" });
  const found = h("div", { class: "stack" });
  const more = h("div", { class: "row" });
  const add = (link) => { if (!links.includes(link)) links.push(link); draw(); };
  const look = press(async () => {
    const text = input.value.trim();
    if (!text) return;
    fill(found, h("p", { class: "soft" }, "Looking for its openings."));
    try {
      const boards = await api("POST", "/companies/find", { text });
      fill(found, boards.map((board) => h("div", { class: "row spread" },
        h("span", {}, h("b", {}, board.company), ` ${plural(board.open, "opening")}, ${board.in_india} open to people in India`),
        button("Watch", () => { add(board.link); input.value = ""; fill(found); }))));
    } catch (error) { fill(found, h("p", { class: "soft" }, error.message)); }
  });
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") look(event); });
  function draw() {
    fill(chosen, links.length ? links.map((link, index) => h("span", { title: link }, boardName(link),
      h("button", { type: "button", "aria-label": `Stop watching ${boardName(link)}`, onclick: () => { links.splice(index, 1); draw(); } }, "×"))) : h("p", { class: "soft" }, "None yet."));
    const left = suggestions.filter((link) => !links.includes(link));
    fill(more, left.length > 1 && button("Add all", () => { links.push(...left); draw(); }), left.map((link) => button(boardName(link), () => add(link), "quiet")));
  }
  draw();
  return h("div", { class: "wide stack" }, chosen, h("div", { class: "paste" }, input, h("button", { type: "button", onclick: look }, "Look up")), found,
    h("details", {}, h("summary", {}, "Suggestions with jobs in India"), more));
}

async function settingsPage() {
  const [config, profile, info, suggestions, daily, known] = await Promise.all([api("GET", "/config"), api("GET", "/profile"), api("GET", "/overview"), api("GET", "/companies"), api("GET", "/daily"), api("GET", "/suggestions")]);
  const at = h("input", { type: "time", value: daily.time ?? "09:00", required: true });
  const isDaily = h("input", { type: "checkbox", checked: daily.time !== null });
  const tags = (data, key, label, hint) => h("div", { class: "wide" }, h("div", { class: "label" }, label), tagEditor(data[key], label), hint && h("p", { class: "hint" }, hint));
  const number = (data, key, label, hint, options = {}) => h("label", {}, h("b", {}, label), h("input", {
    type: "number", min: options.min ?? "0", step: options.step ?? "1", value: data[key] == null ? "" : Math.round(Number(data[key]) * (options.scale ?? 1) * 100) / 100,
    required: options.required,
    onchange: (event) => { data[key] = event.target.value === "" ? null : Number(event.target.value) / (options.scale ?? 1); },
  }), hint && h("p", { class: "hint" }, hint));
  const check = (label, checked, change) => h("label", { class: "check" }, h("input", { type: "checkbox", checked, onchange: (event) => change(event.target.checked) }), label);
  const toggle = (list, value) => (on) => { const at = list.indexOf(value); if (on && at < 0) list.push(value); if (!on && at >= 0) list.splice(at, 1); };
  const group = (title, ...fields) => h("section", { class: "card stack" }, h("h2", {}, title), h("div", { class: "fields" }, fields));
  const required = { required: true };

  fill(view, h("form", { class: "stack", onsubmit: press(async () => {
    document.activeElement?.blur();
    config.look = document.documentElement.dataset.look; // it may have been changed since
    await api("PUT", "/config", config);
    await api("PUT", "/profile", profile);
    const time = isDaily.checked ? at.value : null;
    if (time !== daily.time) daily.time = (await api("PUT", "/daily", { time })).time;
    toast("Saved. Jobs skipped earlier are checked again if they might fit now.");
  }) },
  head("Settings", "These decide which jobs are kept and what is filled in for you."),
  parted([group("Jobs you want",
    h("div", { class: "wide" }, h("div", { class: "label" }, "Roles"), pickEditor(config.job_titles, "Roles", {
      options: known.roles.map((name) => ({ name })), more: "Like yours:",
      similar: (chosen) => api("POST", "/suggestions/roles", { chosen }).catch(() => []),
    }), h("p", { class: "hint" }, "Each role is searched on every site, so more roles make a search longer.")),
    h("div", { class: "wide" }, h("div", { class: "label" }, "Cities"), pickEditor(config.preferred_locations, "Cities", {
      options: known.cities.map(({ name, state, also }) => ({ name, also, about: state })), more: "Add a city:", strict: true,
      similar: async () => known.cities.map(({ name }) => name),
    }), h("p", { class: "hint" }, "Leave empty to accept every city.")),
    h("div", { class: "wide" }, h("div", { class: "label" }, "Work mode"), h("div", { class: "row pills" },
      ["Remote", "Hybrid", "Onsite"].map((mode) => check(mode, config.work_modes.includes(mode), toggle(config.work_modes, mode))))),
    h("div", { class: "wide" }, h("div", { class: "label" }, "Kinds of jobs"), h("div", { class: "row pills" },
      info.job_types.map(({ name }) => check(name, config.job_types.includes(name), toggle(config.job_types, name)))),
      h("p", { class: "hint" }, "Switch all off to look for every kind. The Today page has the same choice.")),
    number(config, "posted_within_hours", "Posted within (hours)", "Older jobs are always skipped.", { min: "1" }),
    h("details", { class: "wide" }, h("summary", {}, "A different limit for some sites"),
      h("div", { class: "stack" },
        h("p", { class: "hint" }, "In hours. Useful for sites with few new jobs. Leave a site empty to use the limit above."),
        h("div", { class: "fields" }, info.portals.map(({ key }) => number(config.posted_within_hours_by_site, key, portal(key), "", { min: "1" }))))),
    number(config, "min_pay_lakhs", "Minimum pay (lakhs a year)", "Leave empty for any. Jobs that do not state pay are kept.", { step: "0.1" }),
    number(config, "min_experience", "Minimum experience (years)", "Jobs for people with less are skipped.", { step: "0.5", required: true }),
    number(config, "max_experience", "Maximum experience (years)", "Jobs that ask for more are skipped.", { step: "0.5" }),
    number(config, "min_skill_match", "Skills you must have (%)", "Share of the required skills.", { scale: 100, step: "5", required: true }),
    number(config, "min_match_percent", "Match a job must have (%)", "Jobs with a lower match are skipped once they are read.", { step: "5", required: true }),
    h("div", { class: "wide" }, check("I am a fresher: skip senior, lead and manager roles", config.fresher_mode, (on) => { config.fresher_mode = on; }),
      h("p", { class: "hint" }, "Jobs that do not mention experience are never skipped for that.")),
    h("details", { class: "wide" }, h("summary", {}, "Words that make a role senior"), h("div", { class: "stack" },
      tags(config, "seniority_tags", "Senior words"), tags(config, "seniority_exceptions", "Allowed anyway")))),
  group("Jobs you do not want",
    tags(config, "blacklisted_companies", "Companies"), tags(config, "excluded_keywords", "Words in the description")),
  group("Companies to watch",
    h("p", { class: "wide soft" }, "JobCopilot reads their own career pages each time it looks for jobs. Their forms can be filled in almost completely, mostly without an account."),
    companyEditor(config.watched_companies, suggestions),
    number(config, "watched_within_days", "Published within (days)", "Companies leave jobs online for long. The limit in hours above is only for job sites.", { min: "1" })),
  group("Daily search",
    h("div", { class: "wide" }, h("label", { class: "check" }, isDaily, "Look for new jobs every day by itself, and prepare the best ones"),
      h("p", { class: "hint" }, "Windows starts it while you are logged in to this computer. Browser windows open for some minutes; leave them alone. If Gmail is connected, it looks for answers too. A message tells you when there is something new. It never applies to anything.")),
    h("label", {}, h("b", {}, "Time"), at, h("p", { class: "hint" }, "If the computer is off then, it runs as soon as you are back."))),
  group("Links to do first", tags(config, "priority_urls", "Job links", "They are opened before the jobs from the search, in this order.")),
  group("About you",
    number(profile, "years_experience", "Total experience (years)", "Internships included.", { step: "0.5" }),
    number(profile, "full_time_years", "Full-time experience (years)", "Without internships.", { step: "0.5" }),
    number(profile, "notice_period_days", "Notice period (days)"),
    h("label", {}, h("b", {}, "City you live in"), h("input", { value: profile.current_location, onchange: (event) => { profile.current_location = event.target.value.trim(); } })),
    tags(profile, "skills", "Skills", "Only skills you really have. Jobs are compared with these."),
    tags(profile, "work_authorised_countries", "Countries you may work in"),
    h("div", { class: "wide" }, h("div", { class: "label" }, "Education, newest first"),
      listEditor(profile.education, "degree", () => ({ degree: "", field: "", institution: "", graduation_year: null }), (school) => [
        textField(school, "degree", "Degree", { required: true }), textField(school, "field", "Subject"),
        textField(school, "institution", "College"), textField(school, "graduation_year", "Graduation year", { type: "number" })]))),
  group("Pace and cost",
    number(config, "max_applications_per_day", "Applications per site and day", "More can get your account restricted.", required),
    h("details", { class: "wide" }, h("summary", {}, "A different number for some sites"),
      h("div", { class: "stack" },
        h("p", { class: "hint" }, "Naukri allows 50 a day. LinkedIn does not say how many, and most people report 50. Leave a site empty to use the number above."),
        h("div", { class: "fields" }, info.portals.map(({ key }) => number(config.max_applications_per_day_by_site, key, portal(key)))))),
    number(config, "max_searches_per_run", "Roles searched each time", "The others follow next time.", required),
    number(config, "resumes_in_advance", "Resumes made in advance", "For the best jobs, when you press Prepare resumes. Each costs about $0.002.", required),
    number(config, "follow_up_days", "Offer a reminder after (days)", "For applications that nobody answered.", { required: true, min: "1" }),
    number(config, "forms_at_once", "Forms filled side by side", "For jobs on company sites that have a finished resume. 1 means one by one.", { required: true, min: "1" }),
    h("label", {}, h("b", {}, "AI limit per day ($)"), h("input", { type: "number", min: "0", step: "0.1", required: true, value: Number(config.daily_ai_budget_usd),
      onchange: (event) => { config.daily_ai_budget_usd = event.target.value; } }), h("p", { class: "hint" }, "Work stops when it is reached."))),
  group("Sites", h("p", { class: "wide soft" }, "Find new jobs looks on the sites you tick here."), h("div", { class: "wide" }, check("Put the resume made for each job into my Naukri profile without asking", config.replace_naukri_resume, (on) => { config.replace_naukri_resume = on; })), h("div", { class: "wide row pills" }, info.portals.map(({ key }) => check(portal(key), config.enabled_portals.includes(key), toggle(config.enabled_portals, key)))))],
  h("div", { class: "save" }, h("span", {}, "Changes apply after saving."), h("button", { class: "go" }, "Save settings")))));
}

// The lock on the phone: fingerprint, face or the phone's own screen lock. The laptop checks it.
const toText = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
const toBytes = (text) => Uint8Array.from(atob(text.replaceAll("-", "+").replaceAll("_", "/")), (letter) => letter.charCodeAt(0));

/** Lets the phone recognise its owner. Returns the proof of it for the laptop. */
async function recognise() {
  const asked = await api("GET", "/unlock");
  const { response } = await navigator.credentials.get({ publicKey: {
    challenge: toBytes(asked.challenge), rpId: asked.host, userVerification: "required", timeout: 60000,
    allowCredentials: [{ type: "public-key", id: toBytes(asked.key_id), transports: ["internal"] }],
  } });
  return { client_data: toText(response.clientDataJSON), device_data: toText(response.authenticatorData), signature: toText(response.signature) };
}

async function addLock() {
  const asked = await api("GET", "/unlock");
  const made = await navigator.credentials.create({ publicKey: {
    challenge: toBytes(asked.challenge), rp: { id: asked.host, name: "JobCopilot" }, timeout: 60000, attestation: "none",
    user: { id: crypto.getRandomValues(new Uint8Array(16)), name: "JobCopilot", displayName: "JobCopilot" },
    pubKeyCredParams: [{ type: "public-key", alg: -7 }],
    authenticatorSelection: { authenticatorAttachment: "platform", residentKey: "discouraged", userVerification: "required" },
  } });
  const { response } = made;
  await api("PUT", "/phone-lock", { key_id: toText(made.rawId), public_key: toText(response.getPublicKey()), client_data: toText(response.clientDataJSON), device_data: toText(response.getAuthenticatorData()) });
}

/** What went wrong, in words. Chrome only says that it was "not allowed". */
const lockProblem = (error) => error.name === "NotAllowedError" ? "You were not recognised. Try again." : error.message;

let unlocking = null; // several requests may need it at once, but it is asked for once
const unlock = () => (unlocking ??= new Promise((opened) => {
  const problem = h("p", { class: "doubt", role: "alert" });
  const box = h("dialog", { id: "locked", "aria-label": "JobCopilot is locked", oncancel: (event) => event.preventDefault() },
    h("img", { src: "/static/icon.svg", alt: "", width: 64, height: 64 }), h("h2", {}, "JobCopilot is locked"),
    h("button", { type: "button", class: "go", onclick: () => attempt() }, "Unlock"), problem);
  let isBusy = false;
  async function attempt() {
    if (isBusy || document.hidden) return;
    isBusy = true;
    problem.textContent = "";
    try {
      await api("POST", "/unlock", await recognise());
      box.remove();
      unlocking = null;
      opened();
    } catch (error) { problem.textContent = lockProblem(error); } finally { isBusy = false; }
  }
  document.body.append(box);
  box.showModal();
  attempt();
}));

// Notifications on the phone. Chrome gets them from Google's service, encrypted for this phone alone.
const canBeTold = isPhone && "PushManager" in window && "Notification" in window;

/** Lets JobCopilot, and nobody else, send notifications to this browser. */
async function subscribe(key) {
  const helper = await navigator.serviceWorker.ready;
  let push = await helper.pushManager.getSubscription();
  if (push && toText(push.options.applicationServerKey) !== key) { await push.unsubscribe(); push = null; } // from another laptop
  push ??= await helper.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: toBytes(key) });
  return { endpoint: push.endpoint, public_key: toText(push.getKey("p256dh")), secret: toText(push.getKey("auth")) };
}

async function switchNotificationsOn() {
  if (await Notification.requestPermission() !== "granted") throw new Error("Your phone did not allow notifications. Allow them for JobCopilot in the phone's settings, under Apps and Notifications.");
  const { key } = await api("GET", "/notifications");
  let push;
  try { push = await subscribe(key); } catch { throw new Error("Chrome could not switch notifications on. Check the phone's internet connection, then try again."); }
  return api("PUT", "/notifications", { push });
}

async function switchNotificationsOff() {
  await api("DELETE", "/notifications");
  const helper = await navigator.serviceWorker.ready;
  await (await helper.pushManager.getSubscription())?.unsubscribe();
}

/** Chrome changes the address now and then, so the laptop gets the current one at each start. */
async function renewNotifications() {
  if (!canBeTold || Notification.permission !== "granted") return;
  const told = await api("GET", "/notifications");
  if (told.on) await api("PUT", "/notifications", { push: await subscribe(told.key) });
}

/** What was answered meanwhile, here or on the laptop, need not stay in the list of the phone. */
async function clearNotifications() {
  const helper = await navigator.serviceWorker?.getRegistration();
  (await helper?.getNotifications({ tag: "question" }))?.forEach((shown) => shown.close());
}

async function notificationsCard() {
  const card = h("section", { class: "card stack", id: "notifications" });
  let told = canBeTold ? await api("GET", "/notifications") : null;
  const isOn = () => told?.on && Notification.permission === "granted";
  function drawCard() {
    const change = press(async () => {
      const quiet = [...card.querySelectorAll("fieldset input:not(:checked)")].map((box) => box.value);
      try { told = await api("PUT", "/notifications", { push: await subscribe(told.key), quiet_about: quiet }); } finally { drawCard(); }
    });
    fill(card, h("div", { class: "row spread" }, h("h2", {}, "Notifications"), h("span", { class: `badge ${isOn() ? "" : "no"}` }, isOn() ? "On" : "Off")),
      !canBeTold ? h("p", { class: "soft" }, "This browser cannot show notifications. Open JobCopilot in Chrome.")
        : !isOn() ? [h("p", { class: "soft" }, "Your phone then tells you when JobCopilot needs you, also while it is closed here."),
          h("p", { class: "hint" }, "They come through Google's service, like those of any other app. They are encrypted, so only this phone can read them."),
          h("div", {}, button("Switch notifications on", async () => { told = await switchNotificationsOn(); drawCard(); toast("Notifications are on."); }, "go"))]
          : [h("fieldset", { class: "stack plain" }, h("legend", {}, "Tell me when"), told.kinds.map((kind) => h("label", { class: "check" },
            h("input", { type: "checkbox", value: kind.name, checked: kind.wanted, onchange: change }), kind.label))),
          h("p", { class: "hint" }, "Questions come here only when nobody has used the laptop for a minute."),
          h("div", { class: "row" }, button("Send a test", async () => { await api("POST", "/notifications/test"); toast("Sent. It should appear in a few seconds."); }),
            button("Switch off", async () => { await switchNotificationsOff(); told.on = false; drawCard(); toast("Notifications are off."); }, "quiet"))]);
  }
  drawCard();
  return card;
}

let offer = null; // Chrome's own question whether to put JobCopilot on the home screen
addEventListener("beforeinstallprompt", (event) => { event.preventDefault(); offer = event; if (location.hash === "#phone") draw({ quietly: true }); });
addEventListener("appinstalled", () => { offer = null; });

/** The page Phone, as the phone itself shows it. */
async function thisPhonePage() {
  const asked = await api("GET", "/unlock");
  const canLock = await window.PublicKeyCredential?.isUserVerifyingPlatformAuthenticatorAvailable().catch(() => false);
  const change = (work, told) => async () => {
    try { await work(); } catch (error) { throw new Error(lockProblem(error)); }
    toast(told);
    await draw({ quietly: true });
  };
  const lock = h("section", { class: "card stack" }, h("div", { class: "row spread" }, h("h2", {}, "Lock"),
    h("span", { class: `badge ${asked.key_id ? "" : "no"}` }, asked.key_id ? "On" : "Off")),
  asked.key_id ? [h("p", { class: "soft" }, "JobCopilot asks for your fingerprint, your face or your screen lock when it was not used for 5 minutes."),
    h("div", {}, button("Switch the lock off", change(async () => api("DELETE", "/phone-lock", await recognise()), "The lock is off."), "quiet"))]
    : canLock ? [h("p", { class: "soft" }, "Ask for your fingerprint, your face or your screen lock before JobCopilot opens here. Your fingerprint stays in the phone."),
      h("div", {}, button("Switch the lock on", change(addLock, "The lock is on."), "go"))]
      : h("p", { class: "soft" }, "Set up a screen lock or a fingerprint in your phone's settings first. Then JobCopilot can use it too."));
  const isInstalled = matchMedia("(display-mode: standalone)").matches;
  const home = h("section", { class: "card stack" }, h("h2", {}, "On your home screen"),
    isInstalled ? h("p", { class: "soft" }, "JobCopilot is on your home screen and opens like any other app.")
      : offer ? h("p", { class: "soft" }, "JobCopilot then opens like any other app, without Chrome around it.")
        : h("p", { class: "soft" }, "Open Chrome's menu (three dots), then choose Add to home screen. JobCopilot then opens like any other app."),
    !isInstalled && offer && h("div", {}, button("Add to home screen", async () => { await offer.prompt(); offer = null; await draw({ quietly: true }); }, "go")));
  fill(view, head("Phone", "This phone is connected to your laptop."), await notificationsCard(), lock, home,
    h("section", { class: "card stack" }, h("h2", {}, "If you lose this phone"),
      h("p", { class: "soft" }, "Open JobCopilot on your laptop, go to this same page and press Remove next to the phone. It is locked out at once.")));
}

async function phonePage() {
  if (isPhone) return thisPhonePage();
  let background = await api("GET", "/background");
  const away = h("section", { class: "card stack" });

  function drawAway() {
    const change = (name) => press(async (event) => {
      try { background = await api("PUT", "/background", { ...background, [name]: event.currentTarget.checked }); } finally { drawAway(); }
      away.querySelector(`[name=${name}]`).focus();
    });
    const choice = (name, label, hint) => h("div", {}, h("label", { class: "check" }, h("input", { type: "checkbox", name, checked: background[name], onchange: change(name) }), label), h("p", { class: "hint" }, hint));
    fill(away, h("h2", {}, "While the window is closed"),
      choice("stays", "Keep JobCopilot running when I close the window", "It goes on with its work and stays as an icon near the clock. Click the icon to open it, or right-click it to end it."),
      choice("starts_with_windows", "Start JobCopilot with Windows", "It starts near the clock, without opening its window."),
      choice("keeps_awake", "Keep this laptop awake while it is plugged in", "The screen may still go dark. During a run it stays awake anyway."),
      h("details", {}, h("summary", {}, "If you close the lid"), h("p", { class: "soft" }, "Windows then puts the laptop to sleep, and nothing can go on. To change that, open Windows Settings, then System, Power & battery, and Lid, power & sleep button controls. Choose Do nothing for closing the lid while it is plugged in.")),
      h("div", {}, button("End JobCopilot", async () => {
        await api("POST", "/end");
        fill(view, h("section", { class: "card empty" }, h("h2", {}, "JobCopilot has ended"), h("p", {}, "Start it again from its icon when you need it.")));
      }, "quiet")));
  }
  drawAway();

  const way = h("section", { class: "card stack" });
  let phones = await api("GET", "/phones"), code = null, consent = "", timer;
  const outside = (link, text) => h("a", { href: link, target: "_blank", rel: "noopener" }, text);
  const change = async (open) => {
    phones = await api("PUT", "/phones/way", { open });
    consent = phones.consent ?? "";
    code = null;
    drawWay();
  };
  const again = button("Check again", async () => { phones = await api("GET", "/phones"); drawWay(); });

  function steps() {
    if (phones.way === "missing") return [
      h("p", {}, "Your phone reaches this laptop through Tailscale, a free private link between your own devices. Nothing is put on the internet or in a cloud."),
      h("ol", { class: "steps" }, h("li", {}, "Install Tailscale on this laptop: ", outside(phones.download, "tailscale.com/download")),
        h("li", {}, "Install Tailscale on your phone from the Play Store."), h("li", {}, "Log in to both with the same account.")), h("div", {}, again)];
    if (phones.way === "stopped") return [h("p", {}, "Tailscale is installed on this laptop, but it is not connected. Click its icon near the clock and log in."), h("div", {}, again)];
    if (phones.way === "off") return [
      consent ? h("p", {}, "Tailscale asks for your permission once: ", outside(consent, "open its page"), ", allow HTTPS there, then press the button again.")
        : h("p", {}, "Tailscale is ready. JobCopilot can now be opened from your own devices, and only by phones you connect here."),
      h("p", { class: "hint" }, `Your laptop's name, ${phones.name}, appears in a public list of secure addresses. Nobody else can open it.`),
      h("div", {}, button(consent ? "I allowed it, go on" : "Let my phone reach this laptop", () => change(true), "go"))];
    return [
      phones.phones.length ? h("div", { class: "stack" }, phones.phones.map((phone) => h("div", { class: "site row spread" },
        h("div", {}, h("b", {}, phone.name), h("span", { class: "soft small" }, `Connected ${ago(phone.paired_at)}, last used ${ago(phone.seen_at)}. ${phone.has_lock ? "Locked with fingerprint, face or screen lock." : "No lock of its own."} Notifications are ${phone.is_told ? "on" : "off"}.`)),
        button("Remove", async () => { phones = await api("DELETE", `/phones/${phone.id}`); toast(`${phone.name} can no longer open JobCopilot.`); drawWay(); }, "quiet"))))
        : h("p", {}, "The way is open. Now connect your phone."),
      code ? h("div", { class: "scan" }, h("img", { src: code.picture, alt: "Code to scan with the phone", width: 260, height: 260 }),
        h("div", { class: "stack" }, h("p", {}, "Switch on Tailscale on your phone, then scan this with its camera and open the link in Chrome."),
          h("p", { class: "hint" }, "It works once and for 5 minutes. Show it to nobody: whoever scans it gets in, if they are in your Tailscale network."),
          h("div", {}, button("Hide the code", () => { code = null; drawWay(); }, "quiet"))))
        : h("div", { class: "row" }, button(phones.phones.length ? "Connect another phone" : "Connect a phone", async () => {
          code = await api("POST", "/phones/invite");
          code.until = Date.now() + code.seconds * 1000;
          drawWay();
        }, phones.phones.length ? "" : "go"), button("Close the way", () => change(false), "quiet"))];
  }
  function drawWay() {
    clearTimeout(timer);
    fill(way, h("h2", {}, "Your phone"), steps());
    if (code) timer = setTimeout(waitForPhone, 2000);
  }
  /** While the code is shown, a phone may scan it at any moment. */
  async function waitForPhone() {
    const before = phones.phones.length;
    phones = await api("GET", "/phones").catch(() => phones);
    if (phones.phones.length > before) { code = null; toast(`${phones.phones.at(-1).name} is connected.`); drawWay(); }
    else if (Date.now() > code?.until) { code = null; drawWay(); }
    else if (code) timer = setTimeout(waitForPhone, 2000);
  }
  drawWay();
  fill(view, head("Phone", "Use JobCopilot from your phone while this laptop does the work."), way, away);
  return () => { code = null; clearTimeout(timer); };
}

/** After an update, the copy that is running still has the old code until it is started again. */
async function showUpdate() {
  const response = await fetch("/api/update").catch(() => null);
  const cannotRestart = response?.status === 404; // started before there was a Restart button
  const outdated = cannotRestart || (response?.ok && (await response.json()).outdated);
  const box = document.getElementById("update");
  box.hidden = !outdated;
  if (!outdated) return;
  fill(box, h("p", {}, h("b", {}, "JobCopilot was updated. "), cannotRestart
    ? "Press Ctrl+C in the PowerShell window where it runs, then start it again there." : "Restart it to use the new version."),
  !cannotRestart && button("Restart", async () => {
    await api("POST", "/restart");
    box.hidden = true;
    fill(view, h("section", { class: "card empty" }, h("h2", {}, "JobCopilot opens again"), h("p", {}, "This takes a few seconds. You can then close this page.")));
  }));
}

const PAGES = { today: todayPage, jobs: jobsPage, insights: insightsPage, costs: costsPage, resume: resumePage, answers: answersPage, accounts: accountsPage, phone: phonePage, settings: settingsPage };
let leave;
let visit = 0;

let drawing = Promise.resolve();
/** Open the page in the address. One at a time, so that a slow page cannot replace a newer one. */
function open() {
  const mine = ++visit;
  drawing = drawing.then(() => { if (mine === visit) return draw(); });
  return drawing;
}

async function draw({ quietly = false } = {}) {
  const [name, detail] = location.hash.slice(1).split("/");
  const page = PAGES[name] ? name : "today";
  leave?.();
  leave = undefined;
  document.querySelectorAll("nav a").forEach((link) => {
    if (link.hash === `#${page}`) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  });
  document.getElementById("more").classList.toggle("here", !document.querySelector("nav [aria-current][data-main]"));
  slidePage();
  const row = document.querySelector("nav");
  row.scrollLeft = row.querySelector("[aria-current]").offsetLeft - row.clientWidth / 2; // only in a narrow window
  const place = document.body.scrollTop;
  touched = false;
  renewPage = undefined;
  document.getElementById("other").hidden = true;
  if (!quietly) { arrive(); document.body.scrollTo(0, 0); }
  showUpdate();
  view.setAttribute("aria-busy", "true");
  try {
    leave = await PAGES[page](detail);
  } catch (error) {
    fill(view, h("section", { class: "card empty" }, h("h2", {}, "This page could not be loaded"), h("p", {}, error.message), button("Try again", open)));
  }
  view.removeAttribute("aria-busy");
  if (quietly) document.body.scrollTo(0, place);
}

/** The parts of a page come in one after the other, once. What is drawn again later stays in place. */
let arrived;
function arrive() {
  clearTimeout(arrived);
  view.classList.remove("arrive");
  void view.offsetWidth; // so that it starts again
  view.classList.add("arrive");
  arrived = setTimeout(() => view.classList.remove("arrive"), 2500);
}

const slidePage = drop(document.querySelector("nav"), "[aria-current]");
document.fonts.ready.then(() => slidePage(false));
bend(document.getElementById("bar"));

const look = document.getElementById("look");
const showLook = (chosen) => { document.documentElement.dataset.look = chosen; document.querySelector("meta[name=theme-color]").content = chosen === "day" ? "#dfeafa" : "#050b16"; look.setAttribute("aria-pressed", String(chosen === "day")); };
showLook(document.documentElement.dataset.look);
look.addEventListener("click", async () => {
  const chosen = document.documentElement.dataset.look === "day" ? "night" : "day";
  api("PUT", "/look", { look: chosen }).catch((error) => toast(error.message, true));
  if (isStill.matches || !document.startViewTransition) { showLook(chosen); return; }
  const box = look.getBoundingClientRect();
  const [x, y] = [box.left + box.width / 2, box.top + box.height / 2];
  const change = document.startViewTransition(() => showLook(chosen));
  await change.ready.then(() => document.documentElement.animate(
    { clipPath: [`circle(0 at ${x}px ${y}px)`, `circle(${Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y))}px at ${x}px ${y}px)`] },
    { duration: 750, easing: "cubic-bezier(.4, 0, .1, 1)", pseudoElement: "::view-transition-new(root)" }), () => {});
});

// The light on the glass follows the pointer.
let lit;
addEventListener("pointermove", ({ clientX, clientY }) => {
  cancelAnimationFrame(lit);
  lit = requestAnimationFrame(() => document.querySelectorAll(".card, .ask, #bar, .save").forEach((glass) => {
    const box = glass.getBoundingClientRect();
    if (box.bottom < 0 || box.top > innerHeight) return;
    glass.style.setProperty("--x", `${clientX - box.left}px`);
    glass.style.setProperty("--y", `${clientY - box.top}px`);
  }));
}, { passive: true });
addEventListener("blur", () => document.body.classList.add("away"));
addEventListener("focus", () => document.body.classList.remove("away"));

// On a phone, the bar at the bottom has room for four pages. The others are behind More.
const menu = h("dialog", { id: "menu", "aria-label": "More pages", onclick: (event) => { if (event.target === menu || event.target.closest("a")) menu.close(); } },
  h("div", { class: "pages" }, [...document.querySelectorAll("nav a:not([data-main])")].map((link) => link.cloneNode(true))),
  button("Change between night and day", () => look.click(), "quiet"));
document.body.append(menu);
document.getElementById("more").addEventListener("click", () => {
  menu.querySelectorAll("a").forEach((link) => { if (link.hash === (location.hash.split("/")[0] || "#today")) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current"); });
  menu.showModal();
});

view.addEventListener("input", (event) => { if (event.target.type !== "search") touched = true; });
addEventListener("hashchange", () => open());
if (isPhone) navigator.serviceWorker?.addEventListener("message", ({ data }) => { if (data.address?.startsWith("/#")) location.hash = data.address.slice(1); });
await refreshRun().catch(() => {});
if (!visit) open(); // The user may have chosen a page already.
follow();
if (isPhone) navigator.serviceWorker?.register("/sw.js").then(renewNotifications).catch(() => {});
