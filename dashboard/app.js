/* Photo sorter dashboard. Plain JS, no build step.
   States: setup (choose folders) -> running (live sort) -> done (results, replay).
   ?d=20  replay length in seconds      ?auto  replay by itself */
const params = new URLSearchParams(location.search);
const BASE = "data/";
const REPLAY_MS = (+params.get("d") || 12) * 1000;
const $ = id => document.getElementById(id);
const fmt = n => Math.round(n).toLocaleString("en-US");
const size = b => b >= 1e9 ? (b / 1e9).toFixed(1) + " GB" : Math.round(b / 1e6) + " MB";
const mmss = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const durationText = s => Number.isFinite(s) && s > 0 ? (s < 60 ? `${s < 10 ? +s.toFixed(1) : Math.round(s)}s` : mmss(s)) : "";
const tilde = p => (p || "").replace(/^\/Users\/[^/]+/, "~");
const el = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k.startsWith("aria-")) e.setAttribute(k, String(v));
    else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(k));
  return e;
};

/* lucide icons, inlined */
const ICONS = {
  images: '<rect width="18" height="18" x="3" y="3" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/>',
  play: '<polygon points="6 3 20 12 6 21 6 3"/>',
  pencil: '<path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z"/>',
  folder: '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  plus: '<path d="M5 12h14"/><path d="M12 5v14"/>',
  trash: '<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>',
  left: '<path d="m15 18-6-6 6-6"/>', right: '<path d="m9 18 6-6-6-6"/>', down: '<path d="m6 9 6 6 6-6"/>',
  reveal: '<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>',
  moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
  clock: '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
  arrow: '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
};
const svg = n => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${ICONS[n]}</svg>`;
const icon = n => { const s = el("span", { "data-icon": n }); s.innerHTML = svg(n); return s; };
const paintIcons = (root = document) => root.querySelectorAll("[data-icon]").forEach(e => { if (!e.firstChild) e.innerHTML = svg(e.dataset.icon); });
function toast(t) { const e = $("toast"); e.textContent = t; e.classList.add("on"); clearTimeout(e.t); e.t = setTimeout(() => e.classList.remove("on"), 3200); }

/* ---------- theme: one sun / moon button ---------- */
function setTheme(t) {
  try { localStorage.setItem("theme", t); } catch (e) {}
  document.documentElement.dataset.theme = t;
  $("theme").innerHTML = svg(t === "dark" ? "sun" : "moon");
  $("theme").setAttribute("aria-label", t === "dark" ? "Switch to light mode" : "Switch to dark mode");
}
let theme = "light";
try { theme = localStorage.getItem("theme") || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"); } catch (e) {}
setTheme(theme === "system" ? "light" : theme);
$("theme").onclick = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");

/* ---------- state ---------- */
let S = {};                                 // server state
let mode = "loading";                       // setup | running | done
let cats = [], catBy = {}, items = [], byId = {}, dupeIds = new Set(), labels = {};
const pick = { source: null, dest: null, peek: null, advanced: false, model: "", sample: false, typing: null };
let tiles = [], run = "idle", order = [], released = 0, landed = 0, t0 = 0;
let generation = 0, choosing = 0, starting = false;
const queue = [], flown = new Set();
const stats = { photos: 0, videos: 0, dupes: 0, saved: 0, review: 0 };
const backendName = () => S.job?.inputs?.model || S.model || "LM Studio";
const activeBackend = () => S.job?.hardware || backendName();
let models = [], checking = false, modelNote = "";
async function refreshModels() {
  if (checking) return;
  checking = true;
  models = [];
  modelNote = "Checking LM Studio…";
  renderPanel();
  try {
    const response = await api("/api/models");
    models = response.models;
    modelNote = response.message || "For offline use, keep LM Link off.";
  } catch {
    modelNote = "Unable to check LM Studio. Retry when the dashboard is running.";
  } finally {
    if (!models.includes(pick.model)) pick.model = models[0] || "";
    checking = false;
    renderPanel();
  }
}
async function api(path, body) {
  let r;
  try {
    r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : { cache: "no-store" });
  } catch (e) {
    toast("Can't reach Photo Sorter. Check that the Windows launcher is running.");
    throw e;
  }
  const j = await r.json().catch(() => null);
  if (!r.ok || !j || j.error) {
    const message = j?.error || `Photo Sorter returned an error (HTTP ${r.status}).`;
    toast(message);
    throw new Error(message);
  }
  return j;
}
const getJSON = f => fetch(BASE + f, { cache: "no-store" }).then(r => r.ok ? r.json() : null).catch(() => null);

function setCats(c) {
  cats = c || [];
  catBy = Object.fromEntries(cats.map(x => [x.key, x]));
  catBy._dupes = { key: "_dupes", label: "Duplicates", emoji: "🗂️", kind: "review" };
  catBy._review = { key: "_review", label: "Needs review", emoji: "🔍", kind: "review" };
  $("k-ftotal").textContent = cats.length;
}
async function loadLibrary(withLabels) {
  const [inv, lab, dupes, src, review] = await Promise.all(["inventory.json", "labels.json", "dupes.json", "source.json", "review.json"].map(getJSON));
  const reassigned = new Set(src?.reassigned || []);
  dupeIds = new Set((dupes || []).flatMap(g => g.dupes).filter(id => !reassigned.has(id)));
  labels = withLabels && lab ? lab : {};
  items = (inv || []).map(r => ({ ...r, cat: labels[r.id], dupe: dupeIds.has(r.id), reason: review?.[r.id],
    mini: `${BASE}mini/${r.id}.jpg`, src: `${BASE}thumbs/${r.id}.jpg` }));
  byId = Object.fromEntries(items.map(it => [it.id, it]));
  return { inv, lab, src };
}
function miniImg(it) {  // small copy for the animation; falls back to the bigger preview for older scans
  if (!S.show_thumbnails) return el("span", { class: "media-tile", "aria-hidden": "true" }, icon(it.kind === "video" ? "play" : "images"));
  const img = el("img", { src: it.mini, alt: "" });
  img.onerror = () => { img.onerror = null; img.src = it.src; };
  return img;
}

/* ---------- header ---------- */
function setPill(kind, text) {
  $("pill").querySelector(".dot").className = "dot" + (kind ? " " + kind : "");
  $("pilltext").textContent = text;
}
function setHeader() {
  const src = mode === "setup" ? pick.source : S.source;
  $("source").textContent = src ? tilde(src) + (S.limit && mode !== "setup" ? ` · sample of ${fmt(S.limit)}` : "") : "";
  $("total").hidden = !items.length || mode === "setup";
  $("total").textContent = fmt(items.length);
  $("btnOpen").hidden = !(mode === "done" && S.sorted);
  $("btnOpen").querySelector("span").textContent = S.last_output_mode === "links" ? "Open shortcut folders" : "Open sorted folders";
  $("btnNew").hidden = mode !== "done";
  $("go").disabled = mode === "loading" || (mode === "running" && S.job?.running) || run === "replay";
  $("go").querySelector("span").textContent = mode === "done" ? "Replay sort" : "Sort photos & videos";
  $("btnFolders").disabled = mode === "loading" || (mode === "running" && S.job?.running);
  $("k-checked-s").textContent = items.length && mode !== "setup" ? size(items.reduce((s, r) => s + r.bytes, 0)) + " in total" : "photos & videos";
  document.body.dataset.mode = mode;
}

/* ---------- folder cards ---------- */
function card(c) {
  const wide = c.kind === "review";
  const e = el("button", { class: "card" + (wide ? " wide review" : ""), disabled: mode === "setup", onclick: () => openFolder(c) },
    el("div", { class: "ch" }, el("span", {}, c.emoji || "📁"), el("span", { class: "name" }, c.label), el("span", { class: "mx-count" }, "0")),
    el("div", { class: "grid" }, Array.from({ length: wide ? 24 : 12 }, () => el("div", { class: "slot" }))));
  Object.assign(c, { el: e, badge: e.querySelector(".mx-count"), slots: [...e.querySelectorAll(".slot")], queued: 0, landed: [] });
  return e;
}
function buildCards() {
  generation++;
  $("photos").replaceChildren(...cats.filter(c => c.kind === "photo").map(card));
  $("videos").replaceChildren(...cats.filter(c => c.kind === "video").map(card), card(catBy._review), card(catBy._dupes));
  Object.assign(stats, { photos: 0, videos: 0, dupes: 0, saved: 0, review: 0 });
  released = landed = 0;
  flown.clear();
}
const targetOf = it => it.dupe ? catBy._dupes : (catBy[it.cat] || catBy._review);

/* ---------- sphere ---------- */
let rot = 0;
function buildSphere(srcs) {  // srcs: [{img element factory}] , at most 320 tiles
  $("sphere").replaceChildren();
  tiles = [];
  const T = Math.min(srcs.length, 320), golden = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < T; i++) {
    const y = 1 - (i / Math.max(1, T - 1)) * 2, r = Math.sqrt(1 - y * y), th = golden * i;
    const img = srcs[i]();
    $("sphere").append(img);
    tiles.push({ el: img, x: Math.cos(th) * r, y, z: Math.sin(th) * r, left: 0, sx: 0, sy: 0, s: 1, alive: true });
  }
}
function sphereFromItems() {
  order = shuffle(items.map((_, i) => i));
  buildSphere(order.map(i => () => miniImg(items[i])));
  order.forEach((idx, k) => { if (tiles.length) { tiles[k % tiles.length].left++; items[idx].tile = tiles[k % tiles.length]; } });
}
function geom() {
  const r = $("stage").getBoundingClientRect();
  const lift = mode === "running" ? 0.42 : 0.5;
  return { cx: r.left + r.width / 2, cy: r.top + r.height * lift, R: Math.min(r.width, r.height) * (mode === "running" ? 0.32 : 0.36) };
}
function drawSphere(dt) {
  if (!tiles.length) return;
  rot += dt * 0.00035;
  const tilt = Math.sin(performance.now() / 4000) * 0.35;
  const { cx, cy, R } = geom();
  const ca = Math.cos(rot), sa = Math.sin(rot), cb = Math.cos(tilt), sb = Math.sin(tilt);
  for (const t of tiles) {
    if (!t.alive) continue;
    const x = t.x * ca + t.z * sa; let z = -t.x * sa + t.z * ca;
    const y = t.y * cb - z * sb; z = t.y * sb + z * cb;
    const depth = (z + 1) / 2;
    t.s = 0.45 + depth * 0.75; t.sx = cx + x * R; t.sy = cy + y * R;
    t.el.style.transform = `translate3d(${(t.sx - 14).toFixed(1)}px,${(t.sy - 14).toFixed(1)}px,0) scale(${t.s.toFixed(3)})`;
    t.el.style.opacity = (0.2 + depth * 0.8).toFixed(2);
    t.el.style.zIndex = Math.round(depth * 100);
  }
}

/* ---------- flying into folders ---------- */
function release(it) {
  if (flown.has(it.id)) return;
  flown.add(it.id);
  released++;
  const c = targetOf(it);
  const to = c.slots[c.queued++ % c.slots.length].getBoundingClientRect();
  const t = it.tile || { sx: geom().cx, sy: geom().cy, s: 1, left: 1, el: null };
  const s = 28 * (t.s || 1), img = miniImg(it);
  img.style.width = img.style.height = s + "px";
  $("fly").append(img);
  if (t.el && --t.left <= 0) { t.alive = false; t.el.style.opacity = 0; }
  const mx = (t.sx + to.left) / 2 + (Math.random() - .5) * 120, my = (t.sy + to.top) / 2 - 60 - Math.random() * 80;
  const a = img.animate([
    { transform: `translate3d(${t.sx - s / 2}px,${t.sy - s / 2}px,0) scale(1)` },
    { transform: `translate3d(${mx - s / 2}px,${my - s / 2}px,0) scale(1.2) rotate(${(Math.random() - .5) * 50}deg)`, offset: .45 },
    { transform: `translate3d(${to.left}px,${to.top}px,0) scale(${to.width / s})` },
  ], { duration: 650 + Math.random() * 400, easing: "cubic-bezier(.55,0,.25,1)" });
  const current = generation;
  a.onfinish = () => { img.remove(); if (current === generation) land(it, c, true); };
}
function land(it, c, live) {
  c.landed.push(it);
  if (live) {
    const recent = c.landed.slice(-c.slots.length).reverse();
    c.slots.forEach((s, i) => { const w = recent[i]; if (w && s.dataset.id !== String(w.id)) { s.dataset.id = w.id; s.replaceChildren(miniImg(w)); } });
    c.badge.classList.remove("pop"); void c.badge.offsetWidth; c.badge.classList.add("pop");
    c.el.classList.add("hit"); clearTimeout(c.hitT); c.hitT = setTimeout(() => c.el.classList.remove("hit"), 260);
  }
  c.badge.textContent = fmt(c.landed.length); c.badge.classList.add("on");
  if (it.dupe) { stats.dupes++; stats.saved += it.bytes; }
  else if (c.key === "_review") stats.review++;
  else if (it.kind === "video") stats.videos++;
  else stats.photos++;
  landed++;
  if (live && run === "replay" && landed === items.length) celebrate();
  if (live && run === "live" && finishing && landed >= items.length) celebrate();
}
function fillStatic() {  // results without animation
  buildCards();
  tiles.forEach(t => { t.alive = false; t.el.style.opacity = 0; });
  items.forEach(it => { flown.add(it.id); released++; land(it, targetOf(it), false); });
  cats.concat(catBy._review, catBy._dupes).forEach(c => {
    const recent = c.landed.slice(-c.slots.length).reverse();
    c.slots.forEach((s, i) => s.replaceChildren(...(recent[i] ? [miniImg(recent[i])] : [])));
  });
}
function showDone(celebrateNow) {
  document.body.classList.add("is-done");
  const count = cats.filter(c => c.landed.length).length;
  $("bigF").textContent = `${count} ${count === 1 ? "folder" : "folders"}`;
  $("chipD").textContent = `🗂️ ${fmt(stats.dupes)} duplicates`;
  $("chipS").textContent = `💾 ${size(stats.saved)} in duplicates`;
  $("chipR").textContent = `🔍 ${fmt(stats.review)} need review`;
  const sorted = stats.photos + stats.videos;
  if (celebrateNow) { countUp($("bigN"), sorted, 900); confetti(); } else $("bigN").textContent = fmt(sorted);
  setPill("live", `Sorted · ${backendName()}`);
  $("pill").title = activeBackend();
}
function celebrate() { run = "idle"; finishing = false; mode = "done"; setHeader(); renderPanel(); showDone(true); }

/* ---------- replay (after sorting, for recording) ---------- */
function replay() {
  if (run === "replay" || !items.length) return;
  document.body.classList.remove("is-done");
  buildCards(); sphereFromItems();
  run = "replay"; t0 = performance.now(); released = 0;
  setHeader();
  setPill("busy", "Sorting photos and videos");
}

/* ---------- KPIs and the frame loop ---------- */
const ease = x => x < .5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
function updateStats() {
  const scanning = mode === "running" && S.job && S.job.phase === "scan";
  $("k-checked").textContent = fmt(scanning ? S.job.done : Math.max(released, mode === "running" ? S.files || 0 : 0));
  $("k-photos").textContent = fmt(stats.photos);
  $("k-videos").textContent = fmt(stats.videos);
  $("k-folders").textContent = cats.filter(c => c.landed && c.landed.length).length;
  $("k-dupes").textContent = fmt(stats.dupes);
  $("k-saved").textContent = size(stats.saved);
  $("pcount").textContent = fmt(stats.photos);
  $("vcount").textContent = fmt(stats.videos);
  $("bar").style.width = (mode === "running" ? overallProgress() * 100 : items.length ? landed / items.length * 100 : 0) + "%";
}
let last = performance.now();
function tick(now) {
  const dt = now - last; last = now;
  drawSphere(dt);
  if (run === "replay") {
    const want = Math.min(items.length, Math.floor(items.length * ease(Math.min(1, (now - t0) / REPLAY_MS))));
    while (released < want) release(items[order[released]]);
  }
  if (run === "live" && queue.length) {  // labels arrive in batches: spread them out so it flows
    const n = Math.max(1, Math.ceil(queue.length / 45));
    for (let i = 0; i < n && queue.length; i++) release(queue.shift());
  }
  updateStats();
  if (mode === "running") paintTimer();
  requestAnimationFrame(tick);
}
function countUp(e, to, ms) {
  const s = performance.now();
  (function f(n) { const p = Math.min(1, (n - s) / ms); e.textContent = fmt(to * ease(p)); if (p < 1) requestAnimationFrame(f); })(s);
}
function confetti() {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const cv = $("confetti"), ctx = cv.getContext("2d"), dpr = devicePixelRatio || 1;
  cv.width = innerWidth * dpr; cv.height = innerHeight * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const css = getComputedStyle(document.documentElement);
  const cols = ["--brand-solid", "--green", "--accent", "--faint", "--ink"].map(v => css.getPropertyValue(v).trim());
  const { cx, cy } = geom(), s = performance.now();
  const ps = Array.from({ length: 200 }, () => ({ x: cx, y: cy - 40, vx: (Math.random() - .5) * 14, vy: -Math.random() * 13 - 3,
    w: 5 + Math.random() * 5, h: 3 + Math.random() * 4, r: Math.random() * 6, vr: (Math.random() - .5) * .3, c: cols[Math.floor(Math.random() * cols.length)] }));
  (function f(n) {
    ctx.clearRect(0, 0, innerWidth, innerHeight);
    const a = Math.max(0, 1 - (n - s) / 3200);
    ps.forEach(p => { p.vy += .32; p.vx *= .985; p.x += p.vx; p.y += p.vy; p.r += p.vr;
      ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(p.r); ctx.globalAlpha = a; ctx.fillStyle = p.c; ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h); ctx.restore(); });
    if (a > 0) requestAnimationFrame(f);
  })(s);
}

/* ---------- progress ---------- */
const NAMES = { prepare: "Checking vision model", scan: "Looking at every file", dupes: "Finding duplicates", label: "Categorizing media", apply: "Writing sorted folders" };
function overallProgress() {
  const j = S.job || {}; if (!j.phases || !j.phases.length) return 0;
  if (j.phase === "done") return 1;
  const completed = Math.max(0, j.phases.indexOf(j.phase));
  const fraction = j.total ? Math.min(1, j.done / j.total) : 0;
  return (completed + fraction) / j.phases.length;
}

/* ---------- the center panel: setup, running, done ---------- */
function renderPanel() {
  const panel = $("panel");
  panel.className = "panel is-" + mode;
  if (mode === "setup") return panel.replaceChildren(setupCard());
  if (mode === "running") return panel.replaceChildren(runCard());
  panel.replaceChildren();
}

function setupCard() {
  const box = el("div", { class: "setup mx-rise" });
  const example = "C:\\Users\\you\\Pictures\\Camera roll";
  const pathBox = (key, placeholder) => {
    const input = el("input", { class: "field", placeholder, value: pick[key] || "" });
    const use = el("button", { class: "mx-btn small solid", onclick: () => choose(key, input.value.trim()) }, "Use");
    input.onkeydown = e => { if (e.key === "Enter") use.click(); };
    setTimeout(() => input.focus(), 30);
    return el("div", { class: "typed" }, input, use);
  };
  const typeLink = key => el("button", { class: "linkish", onclick: () => { pick.typing = key; renderPanel(); } }, "or type a path");

  if (checking || !models.length) {
    box.append(el("h2", {}, "Connect to LM Studio"),
      el("p", { role: "status" }, modelNote || "Checking for local vision models…"),
      el("button", { class: "mx-btn solid", disabled: checking, onclick: refreshModels }, "Refresh models"));
    return box;
  }

  // 1. photos
  if (!pick.source) {
    box.append(el("div", { class: "q" }, el("span", { class: "n" }, "1"), el("div", {},
      el("h2", {}, "Choose your photos"),
      el("p", {}, "A Google Photos or Apple Photos export, or any folder with photos and videos. Nothing in it gets moved or deleted."))));
    if (pick.typing !== "source") box.append(el("div", { class: "acts" },
      el("button", { class: "mx-btn solid big-btn", onclick: () => pickFolder("source") }, icon("folder"), "Choose folder"), typeLink("source")));
    else box.append(pathBox("source", example));
    if (S.source && S.source !== pick.source) box.append(el("button", { class: "linkish recent", onclick: () => choose("source", S.source) }, `Last time: ${tilde(S.source)}`));
    return box;
  }
  const pk = pick.peek;
  box.append(el("div", { class: "q done" }, el("span", { class: "n" }, icon("check")), el("div", {},
    el("h3", {}, "Photos"), el("div", { class: "picked", title: pick.source }, icon("folder"), el("span", {}, tilde(pick.source))),
    pk ? el("p", { class: "meta" }, `${fmt(pk.photos)} photos · ${fmt(pk.videos)} videos · ${size(pk.bytes)}`) : el("p", { class: "meta" }, "Counting…")),
    el("button", { class: "linkish", onclick: () => { choosing++; pick.source = pick.peek = pick.dest = null; pick.typing = null; resetStageForSetup(); renderPanel(); setHeader(); } }, "Change")));

  // 2. where to save
  if (!pick.dest) {
    box.append(el("div", { class: "q" }, el("span", { class: "n" }, "2"), el("div", {},
      el("h2", {}, "Where should the sorted files go?"),
      el("p", {}, S.output_mode === "links" ? "Category folders contain shortcuts." : "Category folders contain full copies of your photos and videos."))));
    const sug = pk?.suggested_dest || "";
    if (pick.typing !== "dest") box.append(el("div", { class: "acts col" },
      sug ? el("button", { class: "mx-btn solid big-btn", onclick: () => choose("dest", sug) }, icon("check"), "Next to my photos") : null,
      sug ? el("p", { class: "meta mono", title: sug }, tilde(sug)) : null,
      el("div", { class: "row" }, el("button", { class: "mx-btn small", onclick: () => pickFolder("dest") }, icon("folder"), "Choose another folder"), typeLink("dest"))));
    else box.append(pathBox("dest", sug || "Folder for sorted files"), sug ? el("button", { class: "linkish", onclick: () => choose("dest", sug) }, `Use ${tilde(sug)}`) : null);
    return box;
  }
  box.append(el("div", { class: "q done" }, el("span", { class: "n" }, icon("check")), el("div", {},
    el("h3", {}, "Sorted files go to"), el("div", { class: "picked", title: pick.dest }, icon("folder"), el("span", {}, tilde(pick.dest)))),
    el("button", { class: "linkish", onclick: () => { pick.dest = null; pick.typing = null; renderPanel(); } }, "Change")));

  const methods = models.map(key => el("option", {
    value: key, selected: key === pick.model
  }, key));
  const method = el("select", { class: "field", disabled: starting, onchange: e => {
    pick.model = e.target.value;
    renderPanel();
    $("sort-method").focus();
  }, id: "sort-method", "aria-describedby": "sort-method-note" }, methods);
  box.append(el("div", { class: "start" },
    el("label", { class: "sort-method", for: "sort-method" }, "LM Studio vision model"), method,
    el("p", { class: "meta", id: "sort-method-note", role: "status" }, modelNote),
    el("button", { class: "linkish", disabled: checking || starting, onclick: refreshModels }, "Refresh models"),
    el("button", { class: "mx-btn solid big-btn wide", onclick: startSorting, disabled: !pk || starting || checking || !models.includes(pick.model) }, icon("play"), starting ? "Starting…" : "Start sorting")));

  // advanced
  box.append(el("button", { class: "adv-toggle", "aria-expanded": pick.advanced, onclick: () => { pick.advanced = !pick.advanced; renderPanel(); } },
    "Advanced", icon("down")));
  if (pick.advanced) box.append(advancedBox());
  return box;
}

function advancedBox() {
  const chips = kind => cats.filter(c => c.kind === kind).map(c => el("span", { class: "fchip" }, `${c.emoji || "📁"} ${c.label}`,
    el("button", { "aria-label": `Remove ${c.label}`, onclick: () => saveCats(cats.filter(x => x !== c)) }, icon("x"))));
  const adder = kind => {
    const box = el("span", { class: "fchip add" });
    box.append(el("button", { "aria-label": `Add a ${kind} folder`, onclick: () => {
      const name = el("input", { placeholder: "Folder name", "aria-label": "Folder name" });
      const rule = el("input", { placeholder: "What goes in it", "aria-label": "What goes in it" });
      const add = () => {
        const label = name.value.trim(); if (!label) return name.focus();
        let key = label.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 24) || "folder", i = 2;
        while (catBy[key]) key = key.replace(/-\d+$/, "") + "-" + i++;
        const at = cats.map(c => c.kind).lastIndexOf(kind);  // keep the catch-all folder last
        const next = cats.slice(); next.splice(Math.max(0, at), 0, { key, kind, label, emoji: kind === "photo" ? "📁" : "🎬", rule: rule.value.trim() || label });
        saveCats(next);
      };
      [name, rule].forEach(i => i.onkeydown = e => { if (e.key === "Enter") add(); if (e.key === "Escape") renderPanel(); });
      box.replaceWith(el("span", { class: "newf" }, name, rule, el("button", { class: "mx-btn small solid", onclick: add }, "Add")));
      name.focus();
    } }, icon("plus")));
    return box;
  };
  return el("div", { class: "adv" },
    el("h4", {}, "Photo folders"), el("div", { class: "fchips" }, chips("photo"), adder("photo")),
    el("h4", {}, "Video folders"), el("div", { class: "fchips" }, chips("video"), adder("video")),
    el("label", { class: "check-row" }, el("input", { type: "checkbox", checked: pick.sample, onchange: e => { pick.sample = e.target.checked; renderPanel(); } }), "Try 200 random files first"));
}

async function saveCats(next) {
  try { S = await api("/api/categories", { categories: next.map(({ key, kind, label, emoji, rule }) => ({ key, kind, label, emoji, rule })) }); }
  catch (e) { return false; }
  setCats(S.categories);
  if (mode === "done") {
    run = "idle";
    fillStatic();
    showDone(false);
    setHeader();
  } else buildCards();
  renderPanel();
  return true;
}

function browseFolder(key, title) {
  let request = 0;
  const field = el("input", { class: "field", placeholder: "Full folder path", "aria-label": "Full folder path" });
  const items = el("div", { class: "fb-rows folder-list" });
  const location = el("p", { class: "folder-location", "aria-live": "polite" });
  const use = el("button", { class: "mx-btn solid" }, "Use this folder");
  const parent = el("button", { class: "mx-btn small" }, "Up");
  const cancel = el("button", { class: "mx-icon", "aria-label": "Close folder picker", onclick: closeAll }, icon("x"));
  const browse = el("button", { class: "mx-btn small", onclick: () => load(field.value.trim()) }, "Go to path");
  const popup = el("div", { class: "fb-scrim", onclick: e => { if (e.target === e.currentTarget) closeAll(); } },
    el("div", { class: "fb-dialog", role: "dialog", "aria-modal": "true", "aria-label": title },
      el("div", { class: "fb-head" }, el("h2", {}, title), cancel),
      el("div", { class: "folder-toolbar" }, parent, field, browse), location, items,
      el("div", { class: "fb-foot" }, el("span", { class: "spacer" }), use)));
  parent.disabled = use.disabled = true;
  field.onkeydown = e => { if (e.key === "Enter") load(field.value.trim()); };
  popup.onkeydown = e => { if (e.key === "Escape") closeAll(); };
  overlay(popup);
  field.focus();

  async function load(path) {
    const current = ++request;
    location.textContent = "Loading folders…";
    parent.disabled = use.disabled = true;
    items.replaceChildren();
    try {
      const result = await api("/api/browse", { path });
      if (current !== request || !popup.isConnected) return;
      field.value = result.path || "";
      location.textContent = result.path || "This PC";
      parent.disabled = use.disabled = !result.path;
      parent.onclick = () => load(result.parent);
      use.onclick = () => { closeAll(); choose(key, result.path); };
      items.replaceChildren(...result.folders.map(folder => el("button", {
        class: "mx-btn ghost", onclick: () => load(folder.path)
      }, icon("folder"), folder.name)));
      if (!result.folders.length) items.append(el("p", { class: "mx-empty" }, "No subfolders."));
      paintIcons(items);
    } catch (e) {
      if (current !== request || !popup.isConnected) return;
      location.textContent = "Couldn't open this folder.";
      items.append(el("button", { class: "mx-btn small", onclick: () => load(null) }, "Show drives"));
    }
  }
  load(null);
}

async function pickFolder(key) {
  const prompt = key === "source" ? "Choose the folder with your photos" : "Choose where to save the sorted folders";
  browseFolder(key, prompt);
}
async function choose(key, path) {
  if (!path) return toast("Pick a folder first.");
  pick[key] = path; pick.typing = null;
  if (key === "source") {
    const current = ++choosing;
    pick.peek = null; pick.dest = null; renderPanel(); setHeader();
    try {
      const result = await api("/api/peek", { source: path });
      if (current !== choosing) return;
      pick.peek = result; pick.source = result.source;
    } catch (e) {
      if (current !== choosing) return;
      pick.source = pick.dest = null; renderPanel(); setHeader(); return;
    }
    if (!pick.peek.photos && !pick.peek.videos) { toast("No photos or videos in that folder."); pick.source = null; }
    else buildSphere(pick.peek.previews.map(u => () => el("img", { src: u, alt: "" })));
  }
  renderPanel(); setHeader();
}

function resetStageForSetup() {
  $("sphere").replaceChildren(); tiles = [];
  $("fly").replaceChildren();
  document.body.classList.remove("is-done");
  run = "idle";
  buildCards();
}

/* Top-bar button: asks for whatever is missing, then starts. After sorting it replays. */
function sortFromHeader() {
  if (mode === "running") return S.job?.running ? null : startSorting();
  if (mode === "done") return replay();
  if (checking || !models.length) return toast(modelNote);
  if (!pick.source) return pickFolder("source");
  if (!pick.dest) return pickFolder("dest");
  startSorting();
}

async function startSorting() {
  if (starting || (mode === "running" && S.job?.running)) return;
  if (!pick.source || !pick.dest) {
    if (mode === "running") newSort();
    return sortFromHeader();
  }
  if (mode === "setup" && !pick.peek) return toast("Wait for Photo Sorter to count the files.");
  if (mode === "setup" && !models.includes(pick.model)) return toast(modelNote);
  starting = true; renderPanel();
  const model = pick.model;
  try {
    S = await api("/api/sort", { source: pick.source, dest: pick.dest, model, limit: pick.sample ? 200 : 0 });
  } catch (e) { starting = false; renderPanel(); return; }
  starting = false;
  beginRunning();
}

/* ---------- running: poll the server and animate as labels arrive ---------- */
let monitor, runNumber = 0, libraryLoaded = false, dupesMarked = false, finishing = false;
function beginRunning() {
  mode = "running"; run = "live"; libraryLoaded = false; dupesMarked = false; finishing = false;
  queue.length = 0;
  document.body.classList.remove("is-done");
  $("fly").replaceChildren();
  setHeader(); renderPanel(); buildCards();
  clearTimeout(monitor);
  pollRun(++runNumber);
}
async function pollRun(current) {
  let s;
  try { s = await fetch("/api/state", { cache: "no-store" }).then(r => r.json()); }
  catch (e) {
    if (current !== runNumber) return;
    setPill(null, "Waiting for local launcher");
    monitor = setTimeout(() => pollRun(current), 900);
    return;
  }
  if (current !== runNumber) return;
  S = s;
  const j = S.job;
  setPill("busy", NAMES[j.phase] || "Working");
  // after the scan, swap the preview sphere for the real library
  if (!libraryLoaded && j.phase && !["prepare", "scan"].includes(j.phase)) {
    libraryLoaded = true;
    await loadLibrary(false);
    buildCards(); sphereFromItems(); setHeader();
  }
  if (libraryLoaded && !dupesMarked && ["label", "apply", "done"].includes(j.phase)) {
    dupesMarked = true;
    const [d, src] = await Promise.all([getJSON("dupes.json"), getJSON("source.json")]);
    const reassigned = new Set(src?.reassigned || []);
    dupeIds = new Set((d || []).flatMap(g => g.dupes).filter(id => !reassigned.has(id)));
    items.forEach(it => it.dupe = dupeIds.has(it.id));
  }
  if (j.running && libraryLoaded && ["label", "apply"].includes(j.phase)) {
    const live = await fetch("/api/labels", { cache: "no-store" }).then(r => r.json()).catch(() => ({}));
    for (const [id, key] of Object.entries(live)) {
      const it = byId[id];
      if (it && !flown.has(it.id) && !queue.includes(it)) { it.cat = key; queue.push(it); }
    }
  }
  setHeader();
  renderPanel();
  if (!j.running) {
    if (j.code !== 0) {
      setPill(null, "Stopped"); toast("Sorting stopped. See the details in the panel."); return;
    }
    const [final, review, inv] = await Promise.all(["labels.json", "review.json", "inventory.json"].map(getJSON));
    const durations = new Map((inv || []).map(row => [row.id, row.duration]));
    items.forEach(it => {
      it.cat = final?.[it.id] || "_review";
      it.reason = review?.[it.id];
      it.duration = durations.get(it.id);
      if (!flown.has(it.id) && !queue.includes(it)) queue.push(it);
    });
    finishing = true;
    if (landed >= items.length) celebrate();
    return;
  }
  monitor = setTimeout(() => pollRun(current), 900);
}
function runCard() {
  const j = S.job || {};
  const failed = !j.running && j.code && j.code !== 0;
  const steps = (j.phases || []).map(p => {
    const idx = j.phases.indexOf(p), cur = j.phases.indexOf(j.phase);
    const state = j.phase === "done" || idx < cur ? "ok" : p === j.phase ? (failed ? "bad" : "now") : "";
    return el("li", { class: state }, state === "ok" ? icon("check") : el("i", {}), { prepare: "Model", scan: "Scan", dupes: "Duplicates", label: "Label", apply: "Folders" }[p]);
  });
  const pct = j.total ? Math.round(j.done / j.total * 100) : 0;
  return el("div", { class: "run" },
    el("div", { class: "run-h" }, el("b", {}, failed ? "Something went wrong" : NAMES[j.phase] || "Getting ready"),
      el("span", { class: "num", id: "timer" }, "")),
    el("p", { class: "meta backend", title: activeBackend() }, activeBackend()),
    el("div", { class: "pbar" }, el("i", { style: `width:${failed ? 100 : pct}%` })),
    el("ol", { class: "phases" }, steps),
    failed ? el("pre", { class: "log" }, (j.log || []).slice(-8).join("\n") || "Check the Windows launcher log for details.") : null,
    failed ? el("div", { class: "acts" },
      el("button", { class: "mx-btn small solid", onclick: startSorting, disabled: starting }, "Try again"),
      el("button", { class: "mx-btn small", onclick: newSort, disabled: starting }, "Change settings")) : null);
}
function paintTimer() {
  const t = $("timer"); if (!t || !S.job || !S.job.started) return;
  const now = Date.now() / 1000;
  const elapsed = S.job.running ? now - S.job.started : S.job.now - S.job.started;
  const processed = S.job.total ? ` · ${fmt(S.job.done)} / ${fmt(S.job.total)}` : "";
  t.textContent = `${mmss(Math.max(0, elapsed))}${processed}`;
}

/* ---------- dialogs: edit folders, browse a folder, view media ---------- */
function closeAll() { $("overlay").replaceChildren(); document.removeEventListener("keydown", lbKeys); }
function overlay(...nodes) { closeAll(); $("overlay").append(...nodes); paintIcons($("overlay")); }
addEventListener("keydown", e => { if (e.key === "Escape" && !document.querySelector(".lightbox")) closeAll(); });

function openFolders() {
  const draft = cats.map(c => ({ ...c }));
  const list = el("div", { class: "folder-list" });
  const slug = s => s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 24) || "folder";
  function row(c) {
    const seg = el("div", { class: "mx-seg" }, ["photo", "video"].map(k => el("button", { "aria-pressed": c.kind === k, onclick: () => { c.kind = k; render(); } }, k === "photo" ? "Photos" : "Videos")));
    return el("div", { class: "folder-row" },
      el("input", { class: "emoji", value: c.emoji || "📁", "aria-label": "Emoji", oninput: e => c.emoji = e.target.value }),
      el("input", { value: c.label, placeholder: "Folder name", "aria-label": "Folder name", oninput: e => c.label = e.target.value }),
      el("input", { class: "rule", value: c.rule || "", placeholder: "What goes in here, in plain words", "aria-label": "Rule", oninput: e => c.rule = e.target.value }),
      seg,
      el("button", { class: "mx-icon", "aria-label": `Delete ${c.label || "unnamed folder"}`, onclick: () => { draft.splice(draft.indexOf(c), 1); render(); } }, icon("trash")));
  }
  function render() {
    list.replaceChildren(el("h4", {}, "Photo folders"), ...draft.filter(c => c.kind === "photo").map(row),
      el("h4", {}, "Video folders"), ...draft.filter(c => c.kind === "video").map(row));
    paintIcons(list);
  }
  const add = kind => () => { draft.push({ key: "", kind, label: "", emoji: kind === "photo" ? "📁" : "🎬", rule: "" }); render(); };
  async function saveIt() {
    for (const c of draft) {
      if (!c.label.trim()) return toast("Every folder needs a name.");
      c.label = c.label.trim(); c.rule = (c.rule || "").trim() || c.label;
      if (!c.key) { let k = slug(c.label), i = 2; while (draft.some(d => d !== c && d.key === k)) k = slug(c.label) + "-" + i++; c.key = k; }
    }
    if (!await saveCats(draft)) return;
    closeAll();
    if (mode === "done") toast("Saved. Press New sort and sort again so files can use the new folders.");
  }
  render();
  overlay(el("div", { class: "fb-scrim", onclick: e => e.target === e.currentTarget && closeAll() },
    el("div", { class: "fb-dialog", role: "dialog", "aria-label": "Edit folders" },
      el("div", { class: "fb-head" }, el("h2", {}, "Folders"), el("button", { class: "mx-icon", onclick: closeAll, "aria-label": "Close" }, icon("x"))),
      el("div", { class: "fb-rows" }, list,
        el("p", { class: "note" }, "Local vision uses these rules for each photo and video.")),
      el("div", { class: "fb-foot" },
        el("button", { class: "mx-btn", onclick: add("photo") }, icon("plus"), "Photo folder"),
        el("button", { class: "mx-btn", onclick: add("video") }, icon("plus"), "Video folder"),
        el("span", { class: "spacer" }),
        el("button", { class: "mx-btn ghost", onclick: closeAll }, "Cancel"),
        el("button", { class: "mx-btn solid", onclick: saveIt }, "Save folders")))));
}

function openFolder(c) {
  const all = items.filter(i => targetOf(i).key === c.key && (mode === "done" || i.dupe || i.cat));
  const grid = el("div", { class: S.show_thumbnails ? "browse" : "browse file-list" });
  let shown = 0;
  const more = () => {
    grid.querySelector(".more")?.remove();
    const from = shown;
    all.slice(from, from + 120).forEach((it, k) => grid.append(el("button", { onclick: () => lightbox(c, all, from + k), "aria-label": it.name },
      S.show_thumbnails ? el("img", { src: it.src, alt: "", loading: "lazy" }) : el("span", { class: "file-name" }, icon(it.kind === "video" ? "play" : "images"), it.name),
      it.kind === "video" ? el("span", { class: "vid" }, durationText(it.duration) || "Video") : null)));
    shown += 120;
    if (shown < all.length) grid.append(el("button", { class: "mx-btn more", onclick: more }, `Show ${fmt(Math.min(120, all.length - shown))} more`));
  };
  more();
  overlay(el("div", { class: "fb-scrim", onclick: e => e.target === e.currentTarget && closeAll() },
    el("div", { class: "fb-dialog wide", role: "dialog", "aria-label": c.label },
      el("div", { class: "fb-head" }, el("h2", {}, c.emoji || "📁", ` ${c.label}`, el("span", { class: "mx-count" }, fmt(all.length))),
        el("div", { class: "acts" },
          mode === "done" && S.sorted && all.length ? el("button", { class: "mx-btn small", onclick: () => api("/api/open", { category: c.key }).catch(() => {}) }, icon("folder"), "Open in Explorer") : null,
          el("button", { class: "mx-icon", onclick: closeAll, "aria-label": "Close" }, icon("x")))),
      all.length ? grid : el("p", { class: "mx-empty", style: "padding:22px" }, "Nothing in this folder yet."))));
}

let lbKeys = () => {};
function lightbox(folder, list, i) {
  const it = list[i];
  const full = `/api/file/${it.id}`;
  const video = it.kind === "video";
  const note = el("small", { class: "media-note", role: "status" }, it.reason || "");
  const media = video ? el("video", { src: full, controls: true, preload: "metadata", playsinline: true, poster: S.show_thumbnails ? it.src : null,
    onerror: () => { note.textContent = [it.reason, "Use Open original to play this format in your Windows player."].filter(Boolean).join(" "); },
  }) : el("img", { src: full, alt: it.name, onerror: e => {
    if (S.show_thumbnails && e.target.getAttribute("src") !== it.src) {
      e.target.src = it.src;
      note.textContent = [it.reason, "Showing the preview. Use Show original to open its location."].filter(Boolean).join(" ");
    } else {
      note.textContent = [it.reason, "Use Show original to open its location."].filter(Boolean).join(" ");
    }
  } });
  const close = () => { box.remove(); document.removeEventListener("keydown", lbKeys); };
  const current = it.dupe || catBy[it.cat]?.kind !== it.kind ? "" : it.cat;
  const move = el("select", { class: "mx-select", "aria-label": "Move to folder", onchange: async e => {
    const select = e.target, key = select.value;
    select.disabled = true;
    try {
      S = await api("/api/move", { id: it.id, key });
    } catch (err) {
      select.value = current; select.disabled = false; return;
    }
    it.cat = key; it.dupe = false; it.reason = null; dupeIds.delete(it.id);
    toast(`Moved to ${catBy[key].label}.`);
    run = "idle";
    fillStatic(); showDone(false); setHeader();
    if (box.isConnected) openFolder(folder);
  } }, el("option", { value: "", selected: !current, disabled: true }, "Choose category"),
  cats.filter(c => c.kind === it.kind).map(c => el("option", { value: c.key, selected: c.key === current }, `${c.emoji || ""} ${c.label}`)));
  const canMove = mode === "done" && S.last_output_mode === S.output_mode;
  const box = el("div", { class: "lightbox", role: "dialog", "aria-label": it.name },
    el("div", { class: "media" }, media),
    el("div", { class: "bar" },
      el("b", {}, it.name), el("small", {}, [size(it.bytes), durationText(it.duration),
        it.taken ? new Date(it.taken * 1000).toLocaleDateString() : "", `${i + 1} of ${fmt(list.length)}`].filter(Boolean).join(" · ")),
      el("span", { class: "spacer" }),
      canMove ? el("small", {}, S.output_mode === "links" ? "Move shortcut to" : "Move sorted copy to") : null, canMove ? move : null,
      video ? el("button", { class: "mx-btn small", onclick: () => api("/api/open", { id: it.id, play: true }).catch(() => {}) }, icon("play"), "Open original") : null,
      el("button", { class: "mx-btn small", onclick: () => api("/api/open", { id: it.id }).catch(() => {}) }, icon("reveal"), "Show original"),
      note),
    el("button", { class: "nav prev", "aria-label": "Previous", disabled: i === 0, onclick: () => lightbox(folder, list, i - 1) }, icon("left")),
    el("button", { class: "nav next", "aria-label": "Next", disabled: i >= list.length - 1, onclick: () => lightbox(folder, list, i + 1) }, icon("right")),
    el("button", { class: "mx-icon close", "aria-label": "Close", onclick: close }, icon("x")));
  document.querySelector(".lightbox")?.remove();
  document.removeEventListener("keydown", lbKeys);
  lbKeys = e => {
    if (e.key === "Escape") return close();
    if (e.target.matches?.("input, select, video")) return;
    if (e.key === "ArrowLeft" && i > 0) lightbox(folder, list, i - 1);
    if (e.key === "ArrowRight" && i < list.length - 1) lightbox(folder, list, i + 1);
  };
  document.addEventListener("keydown", lbKeys);
  $("overlay").append(box);
  paintIcons(box);
}

function shuffle(a) { for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; }

/* ---------- start ---------- */
function newSort() {
  clearTimeout(monitor); runNumber++; choosing++;
  mode = "setup";
  pick.source = pick.dest = pick.peek = null; pick.typing = null;
  resetStageForSetup(); setHeader(); refreshModels();
  setPill(null, "Choose your photos");
}
async function init() {
  paintIcons();
  try { S = await api("/api/state"); } catch (e) { S = {}; }
  setCats(S.categories);
  pick.model = S.model || "";
  if (S.job && S.job.step === "sort" && (S.job.running || S.job.code !== 0)) {
    pick.source = S.job.inputs?.source || S.source;
    pick.dest = S.job.inputs?.dest;
    pick.model = S.job.inputs?.model || "";
    pick.sample = Boolean(S.job.inputs?.limit);
    beginRunning();
  } else if (S.steps?.apply) {
    await loadLibrary(true);
    mode = "done"; sphereFromItems(); fillStatic(); showDone(false);
    pick.source = S.source;
  } else {
    mode = "setup"; setPill(null, "Choose your photos");
    buildCards();
  }
  setHeader(); renderPanel();
  if (mode === "setup") await refreshModels();
  requestAnimationFrame(tick);
  if (params.get("source") && mode === "setup" && models.length) {  // ?source=...&dest=... fills both folders in, ready to press Start
    await choose("source", params.get("source"));
    if (pick.source && (params.get("dest") || pick.peek?.suggested_dest)) await choose("dest", params.get("dest") || pick.peek.suggested_dest);
  }
  if (params.has("auto") && mode === "done") setTimeout(replay, 1200);
}
$("go").onclick = sortFromHeader;
$("btnNew").onclick = newSort;
$("btnFolders").onclick = openFolders;
$("btnOpen").onclick = () => api("/api/open", {}).catch(() => {});
addEventListener("keydown", e => {
  if (e.target.matches?.("input, textarea, select, button") || $("overlay").children.length) return;
  if (e.code === "Space" && mode === "done") { e.preventDefault(); replay(); }
});
init();
