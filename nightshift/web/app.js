"use strict";
/* Nightshift dashboard – vanilla JS, no build step. */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const clone = o => JSON.parse(JSON.stringify(o ?? null));

let S = null;            // live state  (/api/state)
let C = null;            // config      (/api/config)
let CL = null, CLat = 0; // clipper results (/api/clips), loaded on the Clips page
let TT = null, TTat = 0; // approved clips with TikTok captions (/api/tiktok)
let editor = null;       // { kind, key, M, isNew, dirty, mode, preview, errors }
let drawerItem = null;
const ui = { qStatus: "all", qChannel: "", qSearch: "", week: 0, day: 0, month: 0, sched: localStorage.getItem("nightshift.sched") || "week", hidden: new Set(), openRuns: new Set(), actTab: "events", level: "" };

/* ------------------------------------------------------------------ api */
async function get(path) {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.json();
}
async function post(path, body, { quiet = false } = {}) {
  const r = await fetch(path, {
    method: "POST", headers: { "Content-Type": "application/json", "X-Requested-With": "nightshift" },
    body: JSON.stringify(body || {}),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    const err = new Error(j.error || `Request failed (${r.status})`);
    err.errors = j.errors;
    if (!quiet) toast(j.errors ? j.errors[0] : err.message, true);
    throw err;
  }
  return j;
}
let toastTimer;
function toast(msg, bad = false) {
  let el = $("#toast");
  if (!el) { el = document.createElement("div"); el.id = "toast"; document.body.append(el); }
  el.className = "toast" + (bad ? " bad" : "");
  el.textContent = msg; el.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => (el.hidden = true), bad ? 5000 : 2200);
}

/* ----------------------------------------------------------- formatting */
const LOC = "en-GB";
const tz = () => S?.timezone || "Europe/Berlin";
const fmt = (iso, o) => iso ? new Date(iso).toLocaleString(LOC, { timeZone: tz(), ...o }) : "";
const fmtWhen = iso => iso ? `${fmt(iso, { weekday: "short", day: "numeric", month: "short" })}, ${fmtTime(iso)}` : "Immediately";
// release label for an item: private/unlisted without a release time never goes public on its own
const noRelease = i => !i.publish_at && i.privacy && i.privacy !== "public";
const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
const releaseText = (i, short = false) => i.publish_at ? fmtWhen(i.publish_at)
  : noRelease(i) ? (short ? cap(i.privacy) : `${cap(i.privacy)}, no release time`) : i.video_id ? "Published" : "Immediately";
const fmtTime = iso => fmt(iso, { hour: "2-digit", minute: "2-digit" });
const dayKey = iso => new Date(iso).toLocaleDateString("sv-SE", { timeZone: tz() });
const localInput = iso => iso ? new Date(iso).toLocaleString("sv-SE", { timeZone: tz() }).slice(0, 16).replace(" ", "T") : "";
function rel(iso) {
  if (!iso) return "";
  const d = (new Date(iso) - Date.now()) / 60000, a = Math.abs(d);
  const t = a < 1 ? "now" : a < 60 ? `${Math.round(a)} min` : a < 1440 ? `${Math.round(a / 60)} h` : `${Math.round(a / 1440)} d`;
  return t === "now" ? "just now" : d > 0 ? `in ${t}` : `${t} ago`;
}
const STATUS = { review: "Needs review", planned: "Planned", uploading: "Uploading", scheduled: "Scheduled",
  published: "Published", private: "Private, no release", failed: "Failed", skipped: "Skipped", ok: "Succeeded", error: "Failed", running: "Running" };
const status = s => `<span class="dot s-${esc(s)}">${esc(STATUS[s] || s)}</span>`;
const PALETTE = ["#38BDF8", "#F5A524", "#34D399", "#F472B6", "#A3E635", "#FB7185", "#22D3EE", "#C4B5FD"];
const chIndex = id => Math.max(0, (S?.channels || []).findIndex(c => c.id === id));
const chColor = id => PALETTE[chIndex(id) % PALETTE.length];
const chName = id => (S?.channels || []).find(c => c.id === id)?.name || id;
const chChip = id => `<span class="ch-chip" style="--chc:${chColor(id)}">${esc(chName(id))}</span>`;
const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const DAY_LABEL = { mon: "Mon", tue: "Tue", wed: "Wed", thu: "Thu", fri: "Fri", sat: "Sat", sun: "Sun" };
const ACTIVE = ["review", "planned", "uploading", "scheduled", "private", "failed"];

const ICON = {
  overview: '<path d="M3 13h8V3H3zM13 21h8V11h-8zM3 21h8v-6H3zM13 3v6h8V3z"/>',
  schedule: '<rect x="3" y="4.5" width="18" height="16" rx="2"/><path d="M3 9.5h18M8 2.5v4M16 2.5v4"/>',
  queue: '<path d="M4 6h16M4 12h16M4 18h10"/>',
  activity: '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
  tiktok: '<path d="M9 18V5l11-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/>',
  clips: '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M8.1 8.1 20 20M8.1 15.9 20 4"/>',
  workflows: '<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M8.5 6H15a3 3 0 0 1 3 3v6.5M6 8.5V18h9.5"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.6 1.6 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.6 1.6 0 0 0-1.8-.3 1.6 1.6 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.6 1.6 0 0 0-1-1.5 1.6 1.6 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.6 1.6 0 0 0 .3-1.8 1.6 1.6 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.6 1.6 0 0 0 1.5-1 1.6 1.6 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.6 1.6 0 0 0 1.8.3H9a1.6 1.6 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.6 1.6 0 0 0 1 1.5 1.6 1.6 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.6 1.6 0 0 0-.3 1.8V9a1.6 1.6 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.6 1.6 0 0 0-1.5 1z"/>',
};
const icon = n => `<svg viewBox="0 0 24 24">${ICON[n]}</svg>`;
const GLYPH = {
  play: '<svg viewBox="0 0 24 24"><path d="M8 5.5v13l11-6.5z"/></svg>',
  pause: '<svg viewBox="0 0 24 24"><path d="M7 5h4v14H7zM13 5h4v14h-4z"/></svg>',
  prev: '<svg viewBox="0 0 24 24"><path d="M11 6v12L3 12zM20 6v12l-8-6z"/></svg>',
  next: '<svg viewBox="0 0 24 24"><path d="M13 6v12l8-6zM4 6v12l8-6z"/></svg>',
};
const ART_ICON = {
  video: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M10 8.5v7l6-3.5z"/></svg>',
  clock: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M12 6.5V12l4 2.5"/></svg>',
  folder: '<svg viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M12 11v5M9.5 13.5h5"/></svg>',
  repeat: '<svg viewBox="0 0 24 24"><path d="M17 2l3 3-3 3"/><path d="M4 11V9a4 4 0 0 1 4-4h12M7 22l-3-3 3-3"/><path d="M20 13v2a4 4 0 0 1-4 4H4"/></svg>',
  hand: '<svg viewBox="0 0 24 24"><path d="M8 13V5.5a1.5 1.5 0 0 1 3 0V12m0-1V4.5a1.5 1.5 0 0 1 3 0V12m0-1V6.5a1.5 1.5 0 0 1 3 0V15a6 6 0 0 1-6 6h-1a6 6 0 0 1-5-2.7L3.5 15a1.6 1.6 0 0 1 2.6-1.8L8 15"/></svg>',
};
function hash(s) { let h = 2166136261; for (const c of String(s)) h = Math.imul(h ^ c.charCodeAt(0), 16777619); return h >>> 0; }
/* real thumbnail (image next to the video, ffmpeg frame, or YouTube) – otherwise an empty placeholder */
const thumb = i => i.thumb ? `<img class="thumb-img" src="${esc(i.thumb)}" alt="" loading="lazy" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'ph'}))">` : `<div class="ph"></div>`;
const itemArt = thumb;
const chAvatarStyle = c => c?.auth_info?.avatar ? `background-image:url('${esc(c.auth_info.avatar)}')` : "background:rgb(255 255 255 / .07)";
const initials = name => esc(String(name || "?").replace(/[^\p{L}\p{N} ]/gu, "").split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join(""));
const wfIcon = w => w.watch ? "folder" : w.at ? "clock" : w.every_minutes ? "repeat" : "hand";
/* Overview headline: a random night-shift line, picked once per visit (stable during auto-refresh). */
const GREETINGS = [
  "The night crew is on duty",
  "Clocking in for the night shift",
  "While you sleep, we ship",
  "Your channels never sleep",
  "Lights off, uploads on",
  "Burning the midnight oil",
  "Night owl mode: on",
  "Coffee's on, uploads are running",
  "Graveyard shift, but make it content",
  "The moon approves this schedule",
  "Overtime? Unpaid. Uploads? Scheduled.",
  "Shift report: all quiet on the timeline",
  "Somebody has to work nights",
  "Brewing clips since midnight",
  "Night shift, reporting for duty",
  "Sleep tight, the queue is tight too",
  "Another night, another upload",
  "Punch card stamped, let's go",
  "Zero sleep, full schedule",
  "Dreaming in 1080p",
  "Go to bed, we've got this",
  "Working the late shift so you don't have to",
];
let greetingNow = null;
function pickGreeting() {
  let g;
  do { g = GREETINGS[Math.floor(Math.random() * GREETINGS.length)]; } while (g === greetingNow && GREETINGS.length > 1);
  greetingNow = g;
}
function greeting() {
  if (!greetingNow) pickGreeting();
  return greetingNow;
}
window.addEventListener("hashchange", () => { if (route()[0] === "overview") pickGreeting(); });

/* -------------------------------------------------------------- routing */
const route = () => (location.hash.replace(/^#\/?/, "") || "overview").split("/");
let lastHash = location.hash, ignoreHash = false;
window.addEventListener("hashchange", () => {
  if (ignoreHash) { ignoreHash = false; return; }
  if (editor?.dirty && !confirm("You have unsaved changes. Leave without saving?")) {
    ignoreHash = true; location.hash = lastHash; return;
  }
  lastHash = location.hash; editor = null; closeDrawer(); render();
});
const go = h => { if (editor) editor.dirty = false; location.hash = h; };
window.addEventListener("beforeunload", e => { if (editor?.dirty) { e.preventDefault(); e.returnValue = ""; } });

/* --------------------------------------------------------------- render */
async function refresh() {
  try { S = await get("/api/state"); } catch { setTop("Can't reach Nightshift", "Is the service running?"); return false; }
  return true;
}
async function loadConfig() { C = await get("/api/config"); }

/* Replace an element's HTML without flicker: identical refreshes are skipped, and already-loaded
   <img> elements are moved into the new markup instead of being re-created (no re-download/re-decode). */
const lastHTML = new WeakMap();
function swapHTML(el, html, skipIfSame = false) {
  if (skipIfSame && lastHTML.get(el) === html) return;
  const old = new Map();
  $$("img", el).forEach(img => { if (img.complete && img.naturalWidth) old.set(img.getAttribute("src"), img); });
  el.innerHTML = html;
  lastHTML.set(el, html);
  $$("img", el).forEach(img => { const o = old.get(img.getAttribute("src")); if (o) { img.replaceWith(o); old.delete(img.getAttribute("src")); } });
}
async function render(opts = {}) {
  if (!S && !(await refresh())) return;
  renderSidebar();
  const [p, a, b] = route();
  const view = $("#view");
  const needsC = ["channels", "workflows", "settings"].includes(p) || (p === "channel" && a && b);
  if (needsC && !C) await loadConfig();
  if (p === "overview") swapHTML(view, vOverview(), opts.tick);
  else if (p === "schedule") swapHTML(view, vSchedule(), opts.tick);
  else if (p === "queue") swapHTML(view, vQueue(), opts.tick);
  else if (p === "activity") swapHTML(view, vActivity(), opts.tick);
  else if (p === "clips") { await loadClips(); swapHTML(view, vClips(), opts.tick); }
  else if (p === "tiktok") { await loadTikTok(); swapHTML(view, vTikTok(), opts.tick); }
  else if (p === "workflows" && !a) swapHTML(view, vWorkflows(), opts.tick);
  else if (p === "workflows") { initWorkflowEditor(a === "new" ? null : a); swapHTML(view, vWorkflowEditor(), opts.tick); }
  else if (p === "channels" && a === "new" && b === "manual") { initChannelEditor(null); swapHTML(view, vChannelEditor(), opts.tick); schedulePreview(0); }
  else if (p === "channels" && a === "new") swapHTML(view, vChannelNew(), opts.tick);
  else if (p === "channel" && S.channels.some(c => c.id === a)) {
    if (b === "settings") { initChannelEditor(a); swapHTML(view, vChannelEditor(), opts.tick); schedulePreview(0); }
    else if (b === "connection") swapHTML(view, vChannelConnection(a), opts.tick);
    else if (b === "folder") swapHTML(view, vChannelFolder(a), opts.tick);
    else swapHTML(view, vChannelContent(a), opts.tick);
  }
  else if (p === "settings") { initSettingsEditor(); swapHTML(view, vSettings(), opts.tick); }
  else { swapHTML(view, `<div class="empty">Page not found. <a href="#/overview">Go to overview</a></div>`, opts.tick); setTop("Not found"); }
  if (drawerItem) renderDrawer();
}
function rerenderView() {  // keep scroll position when re-rendering editors
  const y = window.scrollY; render().then(() => window.scrollTo(0, y));
}
function setTop(title, sub = "", actions = "") {
  $(".topbar").hidden = false;
  $("#topbar").innerHTML = `<div><h1>${title}</h1>${sub ? `<div class="sub">${sub}</div>` : ""}</div><div class="actions">${actions}</div>`;
  document.title = `${title.replace(/<[^>]+>/g, "")} · Nightshift`;
}

function renderSidebar() {
  const [p, a] = route();
  const attention = S.items.filter(i => i.status === "review" || i.status === "failed").length;
  const link = (href, label, ic, on, extra = "") =>
    `<a href="#/${href}" class="${on ? "active" : ""}" title="${esc(label)}">${ic ? icon(ic) : ""}<span class="truncate">${label}</span>${extra}</a>`;
  const b = S.busy;
  $("#sidebar").innerHTML = `
    <a class="brand" href="#/overview" style="text-decoration:none">
      <img class="brand-logo" src="/logo.svg" alt=""><div><b>Nightshift</b><span>${S.channels.length} channel${S.channels.length === 1 ? "" : "s"}</span></div></a>
    <nav class="nav">
      ${link("overview", "Overview", "overview", p === "overview")}
      ${link("schedule", "Schedule", "schedule", p === "schedule")}
      ${link("queue", "Queue", "queue", p === "queue", attention ? `<span class="count warn">${attention}</span>` : "")}
      ${link("activity", "Activity", "activity", p === "activity")}
      ${S.clipper ? link("clips", "Clips", "clips", p === "clips") : ""}
      ${S.clipper ? link("tiktok", "TikTok Clips", "tiktok", p === "tiktok") : ""}
    </nav>
    <div class="nav-label"><span>Channels</span><button title="Add channel" onclick="location.hash='#/channels/new'">+</button></div>
    <nav class="nav">
      ${S.channels.map(c => `<a href="#/channel/${c.id}" class="${p === "channel" && a === c.id ? "active" : ""}" title="${esc(c.name)}">
        <span class="mini-av" style="${chAvatarStyle(c)}">${c.auth_info?.avatar ? "" : initials(c.name)}</span><span class="truncate">${esc(c.name)}</span>
        <span class="count">${!c.enabled ? "off" : c.paused ? "paused" : ""}</span></a>`).join("")}
    </nav>
    <div class="nav-label"><span>System</span></div>
    <nav class="nav">
      ${link("workflows", "Workflows", "workflows", p === "workflows")}
      ${link("settings", "Settings", "settings", p === "settings")}
    </nav>
    <div class="sidebar-foot">
      <span class="dot ${b.busy ? "s-running" : "s-ok"}">${b.busy ? "Working" : "Idle, safe to shut down"}</span>
      ${S.dry_run ? `<span class="dot s-warn">Test mode</span>` : ""}
      <span class="faint num">${fmt(S.now, { weekday: "short", hour: "2-digit", minute: "2-digit" })} · ${esc(S.timezone)}</span>
    </div>`;
}

/* ------------------------------------------------------------- overview */
function vOverview() {
  $(".topbar").hidden = true; document.title = "Overview · Nightshift";
  const now = Date.now();
  const upcoming = S.items.filter(i => ["review", "planned", "uploading", "scheduled", "private"].includes(i.status))
    .sort((a, b) => noRelease(a) - noRelease(b) || (a.publish_at || "").localeCompare(b.publish_at || ""));  // "needs a release" last
  const future = upcoming.filter(i => !i.publish_at || new Date(i.publish_at) > now);

  // next 3 days, one row per day (same row style as "Up next")
  const todayKey = dayKey(S.now), base = new Date(todayKey + "T12:00:00Z");
  const days = [...Array(3)].map((_, n) => {
    const d = new Date(base.getTime() + n * 864e5), key = d.toISOString().slice(0, 10);
    const list = upcoming.filter(i => i.publish_at && dayKey(i.publish_at) === key);
    return { d, key, list };
  });
  const total = days.reduce((a, x) => a + x.list.length, 0);

  return `<div class="split"><div class="left">
    <div class="page-head"><h1>${greeting()}</h1><div class="sub">Here's what's coming up on your channels</div></div>
    ${banners()}
    <h1 class="h">Coming up <a href="#/schedule">Open schedule →</a></h1>
    ${future.length ? `<div class="rail" data-scroll="rail">${future.slice(0, 12).map(i => `
      <div class="rcard" data-act="item" data-id="${i.id}">
        <div class="frame">${thumb(i)}<span class="when">${esc(releaseText(i, true))}</span>
          ${["review", "failed", "private"].includes(i.status) ? `<span class="flag tag">${status(i.status)}</span>` : ""}</div>
        <div><h3>${esc(i.title)}</h3><p>${esc(chName(i.channel_id))}</p></div>
      </div>`).join("")}</div>`
    : `<div class="rail-empty">Nothing planned yet. New videos show up here as soon as a workflow picks them up.</div>`}

    <h1 class="h">Your channels <a href="#/channels/new">+ Add channel</a></h1>
    <div class="hscroll" data-scroll="channels">
      ${S.channels.map(c => {
        const st = !c.enabled ? "var(--gray)" : c.paused ? "var(--amber)" : (!c.authorized && !c.dry_run) ? "var(--red)" : "var(--green)";
        const n = sts => S.items.filter(i => i.channel_id === c.id && sts.includes(i.status)).length;
        // upcoming = approved and on its way; review/private/failed wait on a person, so they're named apart
        const counts = [[n(["planned", "scheduled", "uploading"]), "upcoming", ""], [n(["review"]), "in review", "var(--amber)"],
          [n(["private"]), "private", ""], [n(["failed"]), "failed", "var(--red)"]].filter(([k]) => k);
        return `<a class="avatar" href="#/channel/${c.id}"><div class="av" style="${chAvatarStyle(c)}">${c.auth_info?.avatar ? "" : initials(c.name)}<span class="st" style="--c:${st}"></span></div>
          <p>${esc(c.name)}${counts.map(([k, l, col]) => `<small${col ? ` style="color:${col}"` : ""}>${k} ${l}</small>`).join("") || "<small>nothing upcoming</small>"}</p></a>`;
      }).join("")}
      <a class="avatar add" href="#/channels/new"><div class="av">+</div><p>New channel<small>&nbsp;</small></p></a>
    </div>

    <h1 class="h">Workflows <a href="#/workflows">Manage →</a></h1>
    <div class="hscroll" data-scroll="workflows">
      ${S.workflows.map(w => `<div class="album" data-act="nav" data-h="#/workflows/${w.id}">
        <div class="album-frame">${ART_ICON[wfIcon(w)]}
          ${w.running ? `<span class="badge tag" style="background:rgb(9 9 11 / .7)">${status("running")}</span>` : !w.enabled ? `<span class="badge tag">disabled</span>` : ""}
          <button class="run" data-act="run" data-id="${w.id}" title="Run now" ${w.running ? "disabled" : ""}>${GLYPH.play}</button></div>
        <div><h3>${esc(w.name)}</h3><p>${w.running ? "running now" : w.next ? `next ${esc(rel(w.next))}` : esc(triggerText(w))}</p></div>
      </div>`).join("") || `<div class="faint">No workflows yet. <a href="#/workflows/new">Create one</a></div>`}
    </div>
  </div>

  <aside class="right">
    <div>
      <h1 class="h">Next 3 days <span class="faint" style="font-size:14px;font-weight:600;margin-left:auto">${total} release${total === 1 ? "" : "s"}</span></h1>
      <div class="songs">${days.map(({ d, key, list }) => `
        <div class="song ${key === todayKey ? "today" : ""} ${list.length ? "" : "empty-day"}" ${list.length ? `data-act="nav" data-h="#/schedule"` : ""}>
          <div class="daytile"><small>${d.toLocaleDateString(LOC, { weekday: "short", timeZone: "UTC" })}</small><b>${d.getUTCDate()}</b></div>
          <div style="min-width:0"><h4>${key === todayKey ? "Today" : d.toLocaleDateString(LOC, { weekday: "long", timeZone: "UTC" })}</h4>
            <p>${list.length ? list.map(i => esc(fmtTime(i.publish_at))).join(" · ") : "No releases"}</p></div>
          <div class="count">${list.length || ""}</div></div>`).join("")}</div>
    </div>
    <div>
      <h1 class="h">Up next</h1>
      <div class="songs">${future.slice(0, 8).map(i => `<div class="song" data-act="item" data-id="${i.id}">
        <div class="song-img">${thumb(i)}<div class="overlay">${GLYPH.play}</div></div>
        <div style="min-width:0"><h4>${esc(i.title)}</h4><p>${esc(chName(i.channel_id))}</p></div>
        <div class="time">${i.publish_at ? `${esc(fmt(i.publish_at, { weekday: "short" }))}<br>${esc(fmtTime(i.publish_at))}` : esc(noRelease(i) ? cap(i.privacy) : "now")}</div></div>`).join("")
        || `<div class="faint small">Nothing in the pipeline.</div>`}</div>
    </div>
  </aside></div>`;
}

function banners() {
  let h = "";
  if (S.dry_run) h += `<div class="notice"><span>Test mode is on, so uploads are only simulated and nothing reaches YouTube.</span>
    <span class="right btn-group">${demoButtons()}<a class="btn btn-sm btn-ghost" href="#/settings">Settings</a></span></div>`;
  if (S.restart_required) h += `<div class="notice">Dashboard address or port changed. Restart Nightshift to apply it.</div>`;
  return h;
}
function demoButtons() {
  const d = S.demo || {};
  if (!d.loaded) return `<button class="btn btn-sm" data-act="demo" data-a="seed" title="Fill the dashboard with every status and state">Load demo data</button>`;
  return `<button class="btn btn-sm btn-primary" data-act="demo" data-a="live" ${d.live ? "disabled" : ""}>${d.live ? "Live demo running…" : "Play live activity"}</button>
    <button class="btn btn-sm" data-act="demo" data-a="clear">Remove demo data</button>`;
}
function channelState(c) {
  if (!c.enabled) return `<span class="dot s-skipped">Disabled</span>`;
  if (c.paused) return `<span class="dot s-warn">Paused</span>`;
  if (!c.authorized) return c.dry_run ? `<span class="dot s-info">Test mode</span>` : `<span class="dot s-error">Not connected</span>`;
  return `<span class="dot s-ok">Active</span>`;
}
function itemLi(i) {
  return `<li class="click" data-act="item" data-id="${i.id}">
    <div class="when">${i.publish_at ? `${esc(fmt(i.publish_at, { weekday: "short", day: "numeric" }))}<br>${esc(fmtTime(i.publish_at))}` : esc(releaseText(i, true))}</div>
    <div class="grow"><div class="title">${esc(i.title)}</div><div class="meta">${chChip(i.channel_id)}</div></div>
    ${status(i.status)}</li>`;
}
function logRow(e) {
  return `<div class="lv-${esc(e.level)}"><span class="faint num">${esc(fmt(e.ts, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }))}</span>
    <span class="truncate faint">${esc(e.scope.startsWith("wf:") ? "workflow " + e.scope.slice(3) : S.channels.some(c => c.id === e.scope) ? chName(e.scope) : e.scope)}</span>
    <span class="msg">${esc(e.message)}</span></div>`;
}
function triggerText(w) {
  const t = [];
  if (w.at) t.push(`daily at ${[].concat(w.at).join(", ")}${w.days && w.days.length < 7 ? ` (${w.days.map(d => DAY_LABEL[d] || d).join(", ")})` : ""}`);
  if (w.every_minutes) t.push(`every ${w.every_minutes} min`);
  if (w.watch) t.push("when new files are finished");
  return t.join(" · ") || "manual only";
}

/* ------------------------------------------------------------- schedule */
/* Schedule: Today (day detail) · Week (columns) · Month (grid). Dates are handled as UTC-noon "day keys" in the configured zone. */
const dayDate = key => new Date(key + "T12:00:00Z");
const addDays = (d, n) => new Date(d.getTime() + n * 864e5);
const keyOf = d => d.toISOString().slice(0, 10);
const dlabel = (d, o) => d.toLocaleDateString(LOC, { timeZone: "UTC", ...o });
const evFlag = i => ["failed", "scheduled", "review", "uploading"].includes(i.status)
  ? `<span class="flag ico dot s-${i.status}" title="${esc(STATUS[i.status])}"></span>` : "";

function vSchedule() {
  const todayKey = dayKey(S.now), today = dayDate(todayKey), view = ui.sched;
  const items = S.items.filter(i => i.publish_at && i.status !== "skipped" && !ui.hidden.has(i.channel_id))
    .sort((a, b) => a.publish_at.localeCompare(b.publish_at));
  const by = {}; items.forEach(i => (by[dayKey(i.publish_at)] ||= []).push(i));
  const unplanned = S.items.filter(i => i.status === "review" && !i.publish_at).length;

  let label, body, nowLabel;
  if (view === "day") {
    const d = addDays(today, ui.day), k = keyOf(d), list = by[k] || [];
    label = `${ui.day === 0 ? "Today · " : ui.day === 1 ? "Tomorrow · " : ui.day === -1 ? "Yesterday · " : ""}${dlabel(d, { weekday: "long", day: "numeric", month: "long", year: "numeric" })}`;
    nowLabel = "Today";
    body = list.length ? `<div class="card"><div class="dayview">${list.map(i => `
      <div class="dv-row" data-act="item" data-id="${i.id}">
        <div class="dv-time">${esc(fmtTime(i.publish_at))}<small>${esc(rel(i.publish_at))}</small></div>
        <div class="dv-thumb">${thumb(i)}</div>
        <div class="dv-main"><h3>${esc(i.title)}</h3>
          <div class="dv-meta">${chChip(i.channel_id)}${status(i.status)}${i.playlist_id ? `<span class="faint small mono">${esc(i.playlist_id)}</span>` : ""}</div>
          ${i.description ? `<p>${esc(i.description.split("\n").find(l => l.trim()) || "")}</p>` : ""}
          ${i.error ? `<div class="err small">${esc(i.error)}</div>` : ""}</div>
      </div>`).join("")}</div></div>`
      : `<div class="card"><div class="empty">No releases ${ui.day === 0 ? "today" : "on this day"}.</div></div>`;
  } else if (view === "month") {
    const first = dayDate(todayKey.slice(0, 8) + "01");
    const m = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + ui.month, 1, 12));
    const start = addDays(m, -((m.getUTCDay() + 6) % 7));
    const weeks = Math.ceil((((m.getUTCDay() + 6) % 7) + new Date(Date.UTC(m.getUTCFullYear(), m.getUTCMonth() + 1, 0)).getUTCDate()) / 7);
    label = dlabel(m, { month: "long", year: "numeric" });
    nowLabel = "This month";
    const cells = [...Array(weeks * 7)].map((_, n) => {
      const d = addDays(start, n), k = keyOf(d), list = by[k] || [], out = d.getUTCMonth() !== m.getUTCMonth();
      return `<div class="mcell ${out ? "out" : ""} ${k === todayKey ? "today" : ""} ${k < todayKey ? "past" : ""}" data-act="openday" data-k="${k}" title="Open ${esc(dlabel(d, { weekday: "long", day: "numeric", month: "long" }))}">
        <div class="mday"><b>${d.getUTCDate()}</b>${list.length ? `<span class="faint">${list.length}</span>` : ""}</div>
        ${list.slice(0, 3).map(i => `<div class="mev" data-act="item" data-id="${i.id}" title="${esc(i.title)} · ${esc(chName(i.channel_id))}">
          <span class="t">${esc(fmtTime(i.publish_at))}</span><span class="truncate">${esc(i.title)}</span>${evFlag(i)}</div>`).join("")}
        ${list.length > 3 ? `<div class="mmore">+${list.length - 3} more</div>` : ""}
      </div>`;
    }).join("");
    body = `<div class="month"><div class="mhead">${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map(x => `<div>${x}</div>`).join("")}</div>
      <div class="mgrid" style="grid-template-rows:repeat(${weeks}, minmax(112px, 1fr))">${cells}</div></div>`;
  } else {
    const monday = addDays(today, -((today.getUTCDay() + 6) % 7) + ui.week * 7);
    const days = [...Array(7)].map((_, i) => addDays(monday, i));
    label = `${dlabel(days[0], { day: "numeric", month: "short" })} – ${dlabel(days[6], { day: "numeric", month: "short", year: "numeric" })}`;
    nowLabel = "This week";
    body = `<div class="week">${days.map(d => {
      const k = keyOf(d), list = by[k] || [];
      return `<div class="col ${k === todayKey ? "today" : ""} ${k < todayKey ? "past" : ""}">
        <div class="col-head" data-act="openday" data-k="${k}" style="cursor:pointer" title="Open day">${dlabel(d, { weekday: "short" })} <b>${d.getUTCDate()}</b></div>
        <div class="col-body">${list.map(i => `<div class="ev" data-act="item" data-id="${i.id}" title="${esc(chName(i.channel_id))}">
          <div class="ev-art">${thumb(i)}<span class="time">${esc(fmtTime(i.publish_at))}</span>${evFlag(i)}</div>
          <div class="ttl">${esc(i.title)}</div></div>`).join("")}</div></div>`;
    }).join("")}</div>`;
  }

  const off = view === "day" ? ui.day : view === "month" ? ui.month : ui.week;
  setTop("Schedule", esc(label), `
    <div class="sched-nav">
      <div class="tabs">${[["day", "Today"], ["week", "Week"], ["month", "Month"]].map(([k, l]) =>
        `<button class="${view === k ? "on" : ""}" data-act="schedview" data-v="${k}" title="${view === k && off !== 0 ? `Back to ${nowLabel.toLowerCase()}` : l}">${l}</button>`).join("")}</div>
      <button class="btn btn-icon btn-sm" data-act="schednav" data-d="-1" title="Previous">‹</button>
      <button class="btn btn-icon btn-sm" data-act="schednav" data-d="1" title="Next">›</button>
    </div>`);
  return `
    <div class="toolbar"><div class="legend">${S.channels.map(c => `<label><input type="checkbox" data-act="legend" data-id="${c.id}" ${ui.hidden.has(c.id) ? "" : "checked"}>${chChip(c.id)}</label>`).join("")}</div>
      ${unplanned ? `<span class="right faint">${unplanned} item(s) without a date in the <a href="#/queue">queue</a></span>` : ""}</div>
    ${body}`;
}

/* ---------------------------------------------------------------- queue */
const Q_TABS = [["all", "All"], ["attention", "Needs attention"], ["planned", "Planned"], ["scheduled", "Scheduled"], ["published", "Published"], ["skipped", "Skipped"]];
function qMatch(i, st) {
  if (st === "all") return true;
  if (st === "attention") return ["review", "failed", "private"].includes(i.status);
  if (st === "planned") return i.status === "planned" || i.status === "uploading";
  return i.status === st;
}
function vQueue() {
  setTop("Queue", "Every video Nightshift has picked up");
  const base = S.items.filter(i => !ui.qChannel || i.channel_id === ui.qChannel);
  const q = ui.qSearch.toLowerCase();
  const rows = base.filter(i => qMatch(i, ui.qStatus) && (!q || (i.title + " " + i.file).toLowerCase().includes(q)));
  return `
    <div class="toolbar">
      <div class="tabs">${Q_TABS.map(([k, l]) => `<button class="${ui.qStatus === k ? "on" : ""}" data-act="qtab" data-k="${k}">${l}<span class="n">${base.filter(i => qMatch(i, k)).length}</span></button>`).join("")}</div>
      <select data-act="qchannel"><option value="">All channels</option>${S.channels.map(c => `<option value="${c.id}" ${ui.qChannel === c.id ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select>
      <input type="search" placeholder="Search titles and files" value="${esc(ui.qSearch)}" data-act="qsearch" style="width:240px">
    </div>
    <div class="card">${itemTable(rows)}</div>`;
}
function itemTable(rows, showChannel = true) {
  if (!rows.length) return `<div class="empty">No videos here</div>`;
  return `<table class="t"><thead><tr><th>Title</th>${showChannel ? "<th>Channel</th>" : ""}<th>Release</th><th>Status</th></tr></thead><tbody>
    ${rows.map(i => `<tr class="click" data-act="item" data-id="${i.id}">
      <td><div class="with-thumb"><div class="song-img">${itemArt(i)}</div><div style="min-width:0">
        <div class="title">${esc(i.title)}</div><div class="sub mono">${esc(i.file)}</div>${i.error ? `<div class="err truncate" style="max-width:520px">${esc(i.error)}</div>` : ""}</div></div></td>
      ${showChannel ? `<td>${chChip(i.channel_id)}</td>` : ""}
      <td class="nowrap num">${esc(releaseText(i))}<div class="faint small">${i.publish_at ? esc(rel(i.publish_at)) : noRelease(i) ? "won't go public on its own" : ""}</div></td>
      <td>${status(i.status)}${i.status === "uploading" ? `<div class="progress"><div style="width:${Math.round(i.progress * 100)}%"></div></div>` : ""}
        ${i.dry_run && i.video_id ? `<div class="faint small">simulated</div>` : ""}</td></tr>`).join("")}
  </tbody></table>`;
}

/* ---------------------------------------------------------------- drawer */
function openItem(id) { drawerItem = id; renderDrawer(); }
function closeDrawer() { drawerItem = null; $("#overlay").innerHTML = ""; lastHTML.delete($("#overlay")); }
function renderDrawer() {
  const i = S.items.find(x => x.id === drawerItem);
  if (!i) return closeDrawer();
  const editable = ["review", "planned", "failed"].includes(i.status);
  const a = (act, label, cls = "") => `<button class="btn ${cls}" data-act="iact" data-a="${act}" data-id="${i.id}">${label}</button>`;
  const acts = [];
  if (editable) acts.push(`<button class="btn btn-primary" data-act="isave" data-id="${i.id}">Save changes</button>`);
  if (["review", "failed"].includes(i.status)) acts.push(a("approve", i.status === "failed" ? "Try again" : "Approve"));
  if (i.status === "planned") acts.push(a("hold", "Hold for review"));
  if (["review", "planned"].includes(i.status)) acts.push(a("replan", "Move to next free slot"));
  if (["skipped"].includes(i.status)) acts.push(a("retry", "Plan again"));
  if (editable) acts.push(a("skip", i.status === "review" ? "Reject" : "Skip", "btn-danger"));
  const movable = ["scheduled", "private"].includes(i.status) && i.video_id && !isTikTok(i);  // uploaded, not yet released
  if (movable) acts.push(`<button class="btn btn-primary" data-act="ireschedule" data-id="${i.id}">Change release on YouTube</button>`);
  const vars = Object.entries(i.vars || {}).filter(([k]) => !k.startsWith("_"));
  swapHTML($("#overlay"), `<div class="scrim" data-act="close"></div>
  <aside class="drawer">
    ${i.thumb ? `<div class="drawer-hero">${thumb(i)}<button class="btn btn-icon" data-act="close" title="Close (Esc)">✕</button></div>` : `<div style="display:flex;justify-content:flex-end;padding:12px 12px 0"><button class="btn btn-icon" data-act="close" title="Close (Esc)">✕</button></div>`}
    <div class="drawer-head" style="${i.thumb ? "" : "margin-top:0"}"><div class="row" style="gap:14px">${status(i.status)}${chChip(i.channel_id)}${i.video ? `<button class="btn btn-sm" data-act="watch" data-src="${esc(i.video)}" data-title="${esc(i.title)}" style="margin-left:auto">▶ Watch clip</button>` : ""}</div><h2>${esc(i.title)}</h2></div>
    <div class="drawer-body">
      ${i.error ? `<div class="notice bad" style="margin:0">${esc(i.error)}</div>` : ""}
      ${editable ? `
        <div><label class="l">Title <span class="faint" id="tlen">${i.title.length}/100</span></label><input id="d_title" maxlength="100" value="${esc(i.title)}" oninput="$('#tlen').textContent=this.value.length+'/100'"></div>
        <div><label class="l">Description</label><textarea id="d_desc" rows="9">${esc(i.description || "")}</textarea></div>
        <div><label class="l">Tags</label><input id="d_tags" value="${esc(i.tags.join(", "))}" placeholder="comma separated"></div>
        <div class="row"><div style="flex:1"><label class="l">Release</label><input id="d_pub" type="datetime-local" value="${localInput(i.publish_at)}"></div>
          <div style="flex:1"><label class="l">Playlist ID</label><input id="d_pl" class="code" value="${esc(i.playlist_id || "")}"></div></div>
        ${i.edited ? `<div class="faint small">Edited by hand, so templates won't overwrite it.</div>` : ""}`
      : `${movable ? `<div><label class="l">Release (${esc(tz())})</label><input id="d_pub" type="datetime-local" value="${localInput(i.publish_at)}">
          <div class="faint small">${i.publish_at ? "" : "Currently private without a release time. "}Sets the video to private and publishes it at this time.</div></div>` : ""}
        <dl class="kvtable"><dt>Release</dt><dd>${esc(releaseText(i))} ${i.publish_at ? `(${esc(rel(i.publish_at))})` : ""}</dd>
          <dt>Playlist</dt><dd class="mono">${esc(i.playlist_id || "–")}</dd><dt>Tags</dt><dd>${esc(i.tags.join(", ") || "–")}</dd></dl>
         <div><label class="l">Description</label><div class="small muted" style="white-space:pre-wrap">${esc(i.description || "–")}</div></div>`}
      <dl class="kvtable">
        <dt>File</dt><dd class="mono">${esc(i.source_path)}</dd>
        ${i.moved_to ? `<dt>Moved to</dt><dd class="mono">${esc(i.moved_to)}</dd>` : ""}
        <dt>Video</dt><dd>${i.video_id ? (i.dry_run ? `<span class="mono">${esc(i.video_id)}</span> <span class="faint">(simulated)</span>` : isTikTok(i) ? `<a href="https://www.tiktok.com/tiktokstudio/content" target="_blank" rel="noopener">Posted as "Only you", open TikTok Studio ↗</a>` : `<a href="https://studio.youtube.com/video/${esc(i.video_id)}/edit" target="_blank" rel="noopener">Open in YouTube Studio ↗</a>`) : "not uploaded yet"}</dd>
        <dt>Picked up</dt><dd>${esc(fmtWhen(i.created_at))}</dd>
        ${i.uploaded_at ? `<dt>Uploaded</dt><dd>${esc(fmtWhen(i.uploaded_at))}</dd>` : ""}
      </dl>
      ${vars.length ? `<details><summary>Template variables (${vars.length})</summary><dl class="kvtable" style="margin-top:8px">
        ${vars.map(([k, v]) => `<dt class="mono">{${esc(k)}}</dt><dd>${esc(typeof v === "object" ? JSON.stringify(v) : v)}</dd>`).join("")}</dl></details>` : ""}
    </div>
    <div class="drawer-foot">${acts.join("") || `<span class="faint small">Nothing to change. This video is already on YouTube.</span>`}</div>
  </aside>`, true);
}

/* Video player centred over the page: modal <dialog>, closed by Esc, a backdrop click or ✕ */
function openPlayer(src, title) {
  const d = document.createElement("dialog");
  d.className = "player";
  d.setAttribute("closedby", "any");
  d.setAttribute("aria-label", title || "Clip");
  d.innerHTML = `<video src="${esc(src)}" controls autoplay playsinline></video><button class="btn btn-icon" data-act="pclose" title="Close (Esc)" aria-label="Close">✕</button>`;
  if (!("closedBy" in HTMLDialogElement.prototype))  // Safari: no closedby, light-dismiss by hand
    d.addEventListener("click", e => { if (e.target === d) d.close(); });
  d.addEventListener("close", () => d.remove());  // removing it also stops playback
  document.body.append(d);
  d.showModal();
}

/* ----------------------------------------------------------------- clips */
async function loadClips() {
  if (CL && Date.now() - CLat < 15000) return;  // folder listing on the NAS: not on every 5 s tick
  try { CL = await get("/api/clips"); CLat = Date.now(); } catch { CL = CL || { runs: [] }; }
}
const RUN_STATE = { done: ["ok", "Finished"], running: ["running", "Clipper is working on it"], failed: ["failed", "Clipper failed"], waiting: ["planned", "Waiting"] };
const fmtSec = s => s == null ? "" : `${Math.floor(s / 3600)}:${String(Math.floor(s / 60 % 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const scoreBadge = s => s == null ? "" : `<span class="score ${s >= 8 ? "hi" : s >= 7 ? "ok" : "lo"}" title="Clipper's own score">${esc(s)}/10</span>`;
function clipCard(c) {
  const m = c.meta || {}, it = c.item_id && S.items.find(x => x.id === c.item_id);
  return `<div class="clip-card">
    <video src="${esc(c.url)}" controls preload="metadata" playsinline></video>
    <div class="clip-meta">
      <div class="row" style="gap:8px;flex-wrap:wrap">${scoreBadge(m.critique?.score)}${it ? status(it.status) : `<span class="faint small">${c.meta ? "not picked up yet" : "no metadata"}</span>`}</div>
      <b>${esc(m.title || c.name)}</b>
      ${m.critique?.hook ? `<div class="small muted">${esc(m.critique.hook)}</div>` : ""}
      ${m.start != null ? `<div class="faint small num">from ${fmtSec(m.start)} to ${fmtSec(m.end)}</div>` : ""}
      ${m.description || m.critique?.notes ? `<details><summary class="small">Description and critique</summary>
        ${m.description ? `<div class="small" style="white-space:pre-wrap;margin-top:6px">${esc(m.description)}</div>` : ""}
        ${m.critique?.notes ? `<div class="small muted" style="white-space:pre-wrap;margin-top:6px">${esc(m.critique.notes)}</div>` : ""}</details>` : ""}
      ${it ? `<button class="btn btn-sm" data-act="item" data-id="${it.id}">${it.status === "review" ? "Review" : "Open"}</button>` : ""}
    </div></div>`;
}
function clipRun(r) {
  const kept = r.clips.filter(c => c.meta), cands = r.summary?.candidates || [];
  const rejected = cands.filter(c => !c.kept);
  const [st, label] = RUN_STATE[r.state] || RUN_STATE.waiting;
  const sheet = id => r.sheets.includes(`${id}.jpg`) ? `<a href="${esc(r.base)}_work/${encodeURIComponent(id)}.jpg" target="_blank" rel="noopener">frames</a>` : "";
  const its = kept.map(c => c.item_id && S.items.find(x => x.id === c.item_id));
  const handled = r.state === "done" && its.every(it => it && !["review", "planned", "failed", "uploading"].includes(it.status));
  const head = `<h2 class="truncate">${esc(r.name)}</h2>
      <div class="right row" style="gap:12px"><span class="small muted">${kept.length} kept${cands.length ? ` · ${rejected.length} rejected` : ""} · ${esc(fmtWhen(r.mtime))}</span>${handled ? `<span class="faint small">all handled</span>` : status(st).replace(/>[^<]*<\/span>$/, `>${esc(label)}</span>`)}</div>`;
  const [open, close] = handled
    ? [`<details class="card run-done" data-run="${esc(r.name)}"${ui.openRuns.has(r.name) ? " open" : ""}><summary class="card-head" data-act="runtoggle">${head}</summary>`, "</details>"]
    : [`<div class="card"><div class="card-head">${head}</div>`, "</div>"];
  return `${open}
    ${r.error ? `<div class="notice bad" style="margin:0 16px 12px"><pre class="mono small" style="white-space:pre-wrap;margin:0">${esc(r.error.slice(-1200))}</pre></div>` : ""}
    ${kept.length ? `<div class="clip-grid">${kept.map(clipCard).join("")}</div>`
      : `<div class="empty">${r.state === "done" ? "No clip passed the critique for this recording" : r.state === "running" ? "Clips appear here as soon as they're finished" : "Nothing yet"}</div>`}
    <div class="clip-foot">
      ${rejected.length ? `<details><summary>Rejected moments (${rejected.length})</summary><table class="t"><thead><tr><th>Moment</th><th>Time</th><th>Score</th><th>Why not</th><th></th></tr></thead><tbody>
        ${rejected.map(c => `<tr><td class="mono small">${esc(c.id || "")}</td><td class="nowrap num small">${fmtSec(c.start)} to ${fmtSec(c.end)}</td><td>${scoreBadge(c.score)}</td><td class="small">${esc(c.reason || "")}</td><td class="small">${sheet(c.id)}</td></tr>`).join("")}</tbody></table></details>` : ""}
      ${r.summary_md ? `<details><summary>Clipper report</summary><pre class="report">${esc(r.summary_md)}</pre></details>` : ""}
      ${r.log ? `<a class="small" href="${esc(r.base)}_claude.log" target="_blank" rel="noopener">Full clipper log</a>` : ""}
    </div>${close}`;
}
function vClips() {
  setTop("Clips", "What the clipper made from each recording, with its own critique");
  if (!CL) return `<div class="empty">Loading…</div>`;
  return CL.runs.map(clipRun).join("") || `<div class="empty">No recording has been clipped yet. The clipper's output folders show up here.</div>`;
}

/* ---------------------------------------------------------- tiktok clips */
async function loadTikTok(force = false) {
  if (!force && TT && Date.now() - TTat < 15000) return;
  try { TT = await get("/api/tiktok"); TTat = Date.now(); } catch { TT = TT || { clips: [] }; }
}
function ttCard(c) {
  const posted = c.done_at || c.auto;
  return `<div class="clip-card${posted ? " tt-done" : ""}">
    ${c.exists ? `<video src="/video/${c.id}" controls preload="metadata" playsinline></video>` : `<div class="notice bad">File is gone</div>`}
    <div class="clip-meta">
      <b>${esc(c.title)}</b>
      <div class="small">${posted ? status("ok").replace(/>[^<]*<\/span>$/, `>${c.auto ? "Posted by Nightshift (Only you)" : `Uploaded ${esc(fmtWhen(c.done_at))}`}</span>`)
        : `<span class="faint">Not on TikTok yet</span>`}</div>
      <textarea class="tt-caption" readonly rows="6">${esc(c.caption)}</textarea>
      ${c.generated ? `<div class="faint small">Made from the YouTube description: this clip is older than the clipper's TikTok captions.</div>` : ""}
      <div class="btn-group">
        <button class="btn btn-sm" data-act="copy" data-v="${esc(c.caption)}">Copy caption</button>
        ${c.exists ? `<a class="btn btn-sm" href="/video/${c.id}?dl=1" download="${esc(c.file)}">Download</a>` : ""}
        ${c.auto ? "" : `<button class="btn btn-sm ${c.done_at ? "" : "btn-primary"}" data-act="ttdone" data-id="${c.id}" data-done="${c.done_at ? "" : "1"}">${c.done_at ? "Undo" : "Mark uploaded"}</button>`}
      </div>
    </div></div>`;
}
function vTikTok() {
  if (!TT) { setTop("TikTok Clips"); return `<div class="empty">Loading…</div>`; }
  const open = TT.clips.filter(c => !c.done_at && !c.auto), posted = TT.clips.filter(c => c.done_at || c.auto);
  setTop("TikTok Clips", `${open.length} of ${TT.clips.length} approved clips not on TikTok yet`);
  return `<div class="card"><div class="card-head"><h2>To upload</h2></div>
      ${open.length ? `<div class="clip-grid">${open.map(ttCard).join("")}</div>` : `<div class="empty">Every approved clip is on TikTok</div>`}</div>
    ${posted.length ? `<details class="card run-done"><summary class="card-head"><h2>On TikTok (${posted.length})</h2></summary>
      <div class="clip-grid">${posted.map(ttCard).join("")}</div></details>` : ""}`;
}

/* -------------------------------------------------------------- activity */
function vActivity() {
  setTop("Activity", "Everything Nightshift did, newest first");
  const tabs = [["events", "Log"], ["runs", "Workflow runs"], ["clipper", "Clipper"]];
  let body;
  if (ui.actTab === "events") {
    const ev = S.events.filter(e => !ui.level || e.level === ui.level);
    body = `<div class="card log">${ev.map(logRow).join("") || `<div class="empty">Nothing logged</div>`}</div>`;
  } else if (ui.actTab === "runs") {
    body = `<div class="card">${S.runs.length ? `<table class="t"><thead><tr><th>Workflow</th><th>Started</th><th>Trigger</th><th>Status</th><th>Result</th></tr></thead><tbody>
      ${S.runs.map(r => `<tr><td>${esc(S.workflows.find(w => w.id === r.workflow_id)?.name || r.workflow_id)}</td><td class="nowrap num">${esc(fmtWhen(r.started_at))}</td>
      <td class="small muted">${esc(r.trigger)}</td><td>${status(r.status)}</td><td class="small muted">${esc(r.summary || "")}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">No runs yet</div>`}</div>`;
  } else {
    body = `<div class="card">${S.recordings.length ? `<table class="t"><thead><tr><th>Recording</th><th>Processed</th><th>Result</th><th></th></tr></thead><tbody>
      ${S.recordings.map((r, n) => `<tr><td class="mono small">${esc(r.path.split(/[\\/]/).pop())}</td><td class="nowrap num">${esc(fmtWhen(r.ts))}</td>
      <td>${status(r.status === "ok" ? "ok" : "error")}${r.output ? `<details><summary>Output</summary><pre class="mono small" style="white-space:pre-wrap;max-height:200px;overflow:auto">${esc(r.output.slice(-2000))}</pre></details>` : ""}</td>
      <td><button class="btn btn-sm" data-act="rec-retry" data-n="${n}">${r.status === "ok" ? "Run again" : "Retry"}</button></td></tr>`).join("")}</tbody></table>` : `<div class="empty">The clipper hasn't run yet</div>`}</div>`;
  }
  return `<div class="toolbar"><div class="tabs">${tabs.map(([k, l]) => `<button class="${ui.actTab === k ? "on" : ""}" data-act="acttab" data-k="${k}">${l}</button>`).join("")}</div>
    ${ui.actTab === "events" ? `<select data-act="level"><option value="">All levels</option>${["info", "warn", "error"].map(l => `<option ${ui.level === l ? "selected" : ""}>${l}</option>`).join("")}</select>` : ""}</div>${body}`;
}

/* ------------------------------------------------------------- channels */
function channelTabs(id, on) {
  const t = (k, l) => `<a href="#/channel/${id}${k ? "/" + k : ""}" class="${on === k ? "on" : ""}">${l}</a>`;
  return `<div class="underline-tabs">${t("", "Videos")}${t("folder", "Folder")}${t("settings", "Settings")}${t("connection", "YouTube connection")}</div>`;
}
function channelTop(c) {
  setTop(`${esc(c.name)}`, `${esc(c.handle || "")}${c.handle ? " · " : ""}${channelState(c).replace(/<[^>]+>/g, "")}`, `
    <button class="btn" data-act="scan" data-id="${c.id}">Scan folders now</button>
    <button class="btn" data-act="pause" data-id="${c.id}" data-p="${!c.paused}">${c.paused ? "Resume" : "Pause"}</button>`);
}
function vChannelContent(id) {
  const c = S.channels.find(x => x.id === id); channelTop(c);
  const items = S.items.filter(i => i.channel_id === id);
  const active = items.filter(i => ACTIVE.includes(i.status)).sort((a, b) => (a.publish_at || "").localeCompare(b.publish_at || ""));
  const done = items.filter(i => !ACTIVE.includes(i.status));
  return `${channelTabs(id, "")}
    ${c.sources.some(s => !s.ok) ? `<div class="notice bad">A source folder can't be reached: ${c.sources.filter(s => !s.ok).map(s => `<code>${esc(s.path)}</code>`).join(", ")}</div>` : ""}
    <div class="card stats">
      <div class="stat"><div class="label">Upcoming</div><div class="value">${active.length}</div><div class="hint">planned or scheduled</div></div>
      <div class="stat"><div class="label">Published</div><div class="value">${items.filter(i => i.status === "published").length}</div><div class="hint">by Nightshift</div></div>
      <div class="stat"><div class="label">Next free slot</div><div class="value" style="font-size:15px;padding-top:5px">${c.next_slots[0] ? esc(fmtWhen(c.next_slots[0])) : c.privacy !== "public" ? `None, uploads stay ${esc(c.privacy)}` : "Immediately"}</div></div>
      <div class="stat"><div class="label">Release times</div><div class="value" style="font-size:15px;padding-top:5px">${esc((c.schedule.slots || []).join(", ") || "None")}</div><div class="hint">${esc((c.schedule.days || DAYS).length === 7 ? "every day" : (c.schedule.days || []).map(d => DAY_LABEL[d]).join(", "))}</div></div>
    </div>
    <div class="card"><div class="card-head"><h2>Upcoming</h2></div>${itemTable(active, false)}</div>
    <div class="card"><div class="card-head"><h2>History</h2></div>${itemTable(done.slice(0, 50), false)}</div>`;
}
const fmtSize = b => b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(b / 1e6))} MB`;
const isTikTok = i => i.video_id?.startsWith("tiktok-");
const videoLink = i => i?.video_id && !i.dry_run && !isTikTok(i) ? `<a href="https://youtu.be/${esc(i.video_id)}" target="_blank" rel="noopener">youtu.be/${esc(i.video_id)} ↗</a>` : "";
function vChannelFolder(id) {
  const c = S.channels.find(x => x.id === id); channelTop(c);
  const items = S.items.filter(i => i.channel_id === id);
  const bySrc = Object.fromEntries(items.map(i => [i.source_path, i]));
  const byMoved = Object.fromEntries(items.filter(i => i.moved_to).map(i => [i.moved_to, i]));
  const now = Date.now();
  const table = (files, cell) => files.length ? `<table class="t"><thead><tr><th>File</th><th>Size</th><th>Modified</th><th>What happened</th></tr></thead><tbody>
    ${files.map(f => { const [html, it] = cell(f); return `<tr${it ? ` class="click" data-act="item" data-id="${it.id}"` : ""}>
      <td class="mono small">${esc(f.name)}</td><td class="nowrap num">${fmtSize(f.size)}</td><td class="nowrap num">${esc(fmtWhen(f.mtime))}</td><td>${html}</td></tr>`; }).join("")}
    </tbody></table>` : `<div class="empty">No video files</div>`;
  const inFolder = s => f => {
    const it = bySrc[f.path];
    if (it) return [`${status(it.status)}${it.error ? `<div class="err small truncate" style="max-width:360px">${esc(it.error)}</div>` : ""}${videoLink(it) ? `<div class="small">${videoLink(it)}</div>` : ""}`, it];
    const young = now - new Date(f.mtime) < (s.settle_seconds ?? 120) * 1000;
    return [young ? `<span class="muted">Still being written</span>` : `<span class="muted">New, uploaded at the next run</span>`];
  };
  const moved = f => {
    const it = byMoved[f.path];
    return it ? [`${status(it.status)} <span class="small">${esc(fmtWhen(it.uploaded_at))}</span><div class="small">${videoLink(it)}</div>`, it]
      : [`<span class="muted">Moved before Nightshift</span>`];
  };
  return `${channelTabs(id, "folder")}
    ${c.sources.map(s => `<div class="card"><div class="card-head"><h2 class="mono">${esc(s.path)}</h2></div>
      ${s.ok ? table(s.files, inFolder(s)) : `<div class="notice bad">Folder can't be reached.</div>`}</div>
      ${s.move_to ? `<div class="card"><div class="card-head"><h2>Moved after upload <span class="mono faint">${esc(s.move_to)}</span></h2></div>${table(s.moved, moved)}</div>`
        : `<div class="notice">Uploaded files stay in this folder. Set <b>Move after upload</b> in Settings to move them out.</div>`}`).join("")
      || `<div class="empty">This channel has no source folders</div>`}`;
}
function vChannelConnection(id) {
  const c = S.channels.find(x => x.id === id); channelTop(c);
  const info = c.auth_info || {};
  const mismatch = c.authorized && c.handle && info.custom_url && info.custom_url.toLowerCase() !== c.handle.toLowerCase();
  const local = ["localhost", "127.0.0.1"].includes(location.hostname);
  if (c.platform === "tiktok") return `${channelTabs(id, "connection")}
    <div class="card"><div class="card-head"><h2>TikTok account</h2></div><div class="card-body">
      <p style="margin-top:0">${c.authorized ? "Logged in. Clips are posted as <b>Only you</b>; publish them in the TikTok app." : "Not logged in yet."}</p>
      <div class="notice">Log in on a machine with a screen: <code>python -m nightshift tiktok-login ${esc(id)}</code>, then copy <code>data/tiktok/${esc(id)}</code> to the server's data folder.</div>
    </div></div>`;
  return `${channelTabs(id, "connection")}
    <div class="card"><div class="card-head"><h2>YouTube account</h2></div><div class="card-body">
      ${c.authorized ? `<p style="margin-top:0">Connected to <b>${esc(info.title || "?")}</b> <span class="mono faint">${esc(info.custom_url || "")}</span></p>
        ${mismatch ? `<div class="notice bad">This connection belongs to ${esc(info.custom_url)}, but the channel is set to ${esc(c.handle)}. Uploads are blocked until you connect the right channel.</div>` : ""}`
      : `<p style="margin-top:0">Not connected yet. When you connect, Google asks which channel to use. Pick <b>${esc(c.handle || c.name)}</b>, including brand accounts.</p>`}
      ${!C?.client_secret && !c.authorized ? `<div class="notice">First add your Google OAuth client file in <a href="#/settings">Settings → Google API</a>.</div>` : ""}
      ${!local ? `<div class="notice">Google only allows signing in from <code>http://localhost</code>. On the server, or through an SSH tunnel (<code>ssh -L ${location.port || 80}:localhost:${location.port || 80} server</code>), open <code>http://localhost:${location.port}</code>.</div>` : ""}
      <div class="btn-group"><button class="btn btn-primary" data-act="auth" data-id="${id}">${c.authorized ? "Reconnect" : "Connect YouTube channel"}</button>
      ${c.authorized ? `<button class="btn btn-danger" data-act="disconnect" data-id="${id}">Disconnect</button>` : ""}</div>
    </div></div>
    <div class="card"><div class="card-head"><h2>Playlists</h2><div class="right"><button class="btn btn-sm" data-act="playlists" data-id="${id}" ${c.authorized ? "" : "disabled"}>Load playlists</button></div></div>
      <div id="playlists"><div class="empty">${c.authorized ? "Load your playlists to copy their IDs into templates or rules." : "Connect the channel to list its playlists."}</div></div></div>`;
}

/* ------------------------------------------------- generic form builders */
const getP = (o, p) => p.split(".").reduce((a, k) => (a == null ? undefined : a[k]), o);
function setP(o, path, v) {
  const ks = path.split("."); let cur = o;
  for (let i = 0; i < ks.length - 1; i++) {
    if (cur[ks[i]] == null || typeof cur[ks[i]] !== "object") cur[ks[i]] = /^\d+$/.test(ks[i + 1]) ? [] : {};
    cur = cur[ks[i]];
  }
  const k = ks.at(-1);
  if (v === undefined && !Array.isArray(cur)) delete cur[k]; else cur[k] = v;
}
function parseVal(el) {
  const t = el.dataset.t || "s", v = el.value;
  if (t === "b") return el.checked;
  if (t === "i") return v.trim() === "" ? undefined : Number(v);
  if (t === "l") { const a = v.split(",").map(x => x.trim()).filter(Boolean); return a.length ? a : undefined; }
  if (t === "ln") { const a = v.split("\n").map(x => x.trim()).filter(Boolean); return a.length ? a : undefined; }
  if (t === "cmd") { const a = v.split("\n").map(x => x.trim()).filter(Boolean); return !a.length ? undefined : a.length === 1 ? a[0] : a; }
  if (t === "tri") return v === "" ? undefined : v === "true";
  return v === "" ? undefined : v;
}
function cleanup(o) {
  if (Array.isArray(o)) return o.filter(x => x !== undefined && x !== null).map(cleanup);
  if (o && typeof o === "object") {
    const r = {};
    for (const [k, v] of Object.entries(o)) {
      if (k === "" || v === undefined || v === null || v === "") continue;
      const c = cleanup(v);
      if (c && typeof c === "object" && !Array.isArray(c) && !Object.keys(c).length) continue;
      if (Array.isArray(c) && !c.length) continue;
      r[k] = c;
    }
    return r;
  }
  return o;
}
const field = (label, control, help = "", small = "") =>
  `<div class="field"><label>${label}${small ? `<small>${small}</small>` : ""}</label><div>${control}${help ? `<div class="help">${help}</div>` : ""}</div></div>`;
const inp = (path, val, o = {}) => `<input type="${o.type || "text"}" class="${o.cls || ""}" data-bind="${path}" data-t="${o.t || "s"}"
  value="${esc(val ?? "")}" placeholder="${esc(o.ph || "")}" ${o.ro ? "readonly" : ""} ${o.tpl ? "data-tpl" : ""} ${o.list ? `list="${o.list}"` : ""}>`;
const listInp = (path, arr, ph = "") => inp(path, [].concat(arr ?? []).join(", "), { t: "l", ph });
const area = (path, val, o = {}) => `<textarea class="${o.cls || ""}" rows="${o.rows || 6}" data-bind="${path}" data-t="${o.t || "s"}" placeholder="${esc(o.ph || "")}" ${o.tpl ? "data-tpl" : ""}>${esc(val ?? "")}</textarea>`;
const chk = (path, on, label) => `<label class="check"><input type="checkbox" data-bind="${path}" data-t="b" ${on ? "checked" : ""}> ${label}</label>`;
const sel = (path, val, opts, t = "s") => `<select data-bind="${path}" data-t="${t}">${opts.map(([v, l]) => `<option value="${esc(v)}" ${String(val ?? "") === String(v) ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
function daysCtl(path, val) {
  const on = val && val.length ? val.map(d => String(d).toLowerCase().slice(0, 3)) : DAYS;
  return `<div class="days">${DAYS.map(d => `<button type="button" class="${on.includes(d) ? "on" : ""}" data-act="day" data-path="${path}" data-day="${d}">${DAY_LABEL[d]}</button>`).join("")}</div>`;
}
function kvCtl(path, obj, mode, ph = ["name", "value"]) {
  const rows = Object.entries(obj || {});
  const row = ([k, v]) => `<div class="kvrow"><input data-k value="${esc(k)}" placeholder="${ph[0]}" ${mode === "set" ? 'list="setkeys"' : ""}>
    <input data-v value="${esc(Array.isArray(v) ? v.join(", ") : v)}" placeholder="${ph[1]}"><button type="button" class="btn btn-ghost btn-icon" data-act="kv-del" title="Remove">✕</button></div>`;
  return `<div class="kv" data-kv="${path}" data-mode="${mode}">${rows.map(row).join("")}
    <div><button type="button" class="btn btn-sm btn-ghost" data-act="kv-add" data-ph="${esc(ph.join("|"))}" data-mode="${mode}">+ Add</button></div></div>`;
}
function readKv(box) {
  const mode = box.dataset.mode, o = {};
  $$(".kvrow", box).forEach(r => {
    const k = $("[data-k]", r).value.trim(); let v = $("[data-v]", r).value;
    if (!k) return;
    if ((mode === "when" || mode === "set") && /^(true|false)$/i.test(v.trim())) v = v.trim().toLowerCase() === "true";
    else if (mode === "set" && k === "tags") v = v.split(",").map(x => x.trim()).filter(Boolean);
    o[k] = v;
  });
  return Object.keys(o).length ? o : undefined;
}
function markDirty() {
  if (!editor) return;
  editor.dirty = true;
  const s = $("#dirty"); if (s) s.textContent = "Unsaved changes";
}
function savebar(left = "") {
  return `<div class="savebar">${left}<span class="faint small" id="dirty">${editor.dirty ? "Unsaved changes" : ""}</span>
    <div class="right"><button class="btn" data-act="ed-cancel">Discard</button><button class="btn btn-primary" data-act="ed-save">${editor.isNew ? "Create" : "Save"}</button></div></div>`;
}
function errorBox() {
  return editor.errors?.length ? `<div class="notice bad"><div><b>Couldn't save</b><ul>${editor.errors.map(e => `<li>${esc(e)}</li>`).join("")}</ul></div></div>` : "";
}
function modeTabs() {
  return `<div class="tabs" style="margin-bottom:16px"><button class="${editor.mode === "form" ? "on" : ""}" data-act="ed-mode" data-m="form">Form</button>
    <button class="${editor.mode === "yaml" ? "on" : ""}" data-act="ed-mode" data-m="yaml">YAML</button></div>`;
}

/* ------------------------------------------- add channel: connect first */
const PLATFORMS = [
  { id: "youtube", name: "YouTube", text: "Sign in with Google and pick the channel. Name, handle and avatar are filled in for you." },
  { id: "tiktok", name: "TikTok", soon: true }, { id: "instagram", name: "Instagram", soon: true },
];
function vChannelNew() {
  setTop("Add channel", "Connect an account first; folders, release times and rules come after");
  const local = ["localhost", "127.0.0.1"].includes(location.hostname);
  const ready = !!C?.client_secret;
  return `<div class="card"><div class="card-body" style="display:grid;gap:12px">
    ${!ready ? `<div class="notice">First add your Google OAuth client file in <a href="#/settings">Settings → Google API</a>.</div>` : ""}
    ${!local ? `<div class="notice">Google only allows signing in from <code>http://localhost</code>. Open this page through an SSH tunnel
      (<code>ssh -L ${location.port || 80}:localhost:${location.port || 80} server</code>) at <code>http://localhost:${location.port}/#/channels/new</code>.</div>` : ""}
    ${PLATFORMS.map(p => `<div class="sub-card"><div class="head">${esc(p.name)}${p.soon ? ` <span class="faint small">coming soon</span>` : ""}
      <div class="right">${p.soon ? "" : `<button class="btn btn-primary" data-act="auth" data-id="_new" ${ready && local ? "" : "disabled"}>Connect ${esc(p.name)}</button>`}</div></div>
      ${p.text ? `<div class="muted small">${esc(p.text)}</div>` : ""}</div>`).join("")}
    <div class="faint small">No account to connect yet, e.g. for test mode? <a href="#/channels/new/manual">Set up a channel by hand</a>.</div>
  </div></div>`;
}

/* --------------------------------------------------------- channel editor */
const NEW_CHANNEL = {
  id: "", name: "", handle: "", enabled: true, require_approval: false,
  sources: [{ path: "", patterns: ["*.mp4", "*.mkv"], settle_seconds: 120 }],
  schedule: { slots: ["18:00"], per_slot: 1, lead_minutes: 60 },
  upload: { category_id: "20", made_for_kids: false, notify_subscribers: true },
  metadata: { title_template: "{stem}", description_template: "", tags: [] },
  rules: [],
};
const CATEGORIES = [["20", "Gaming"], ["24", "Entertainment"], ["22", "People & Blogs"], ["23", "Comedy"], ["10", "Music"],
  ["17", "Sports"], ["1", "Film & Animation"], ["27", "Education"], ["28", "Science & Technology"], ["26", "Howto & Style"]];

function initChannelEditor(id) {
  const key = "ch:" + (id || "new");
  if (editor?.key === key) return;
  const M = id ? clone(C.channels[id].data) : clone(NEW_CHANNEL);
  if (id) M.id = M.id || id;
  editor = { kind: "channel", key, id, M, isNew: !id, dirty: false, mode: "form", preview: null, errors: null,
    yaml: id ? C.channels[id].yaml : "" };
}
function vChannelEditor() {
  const e = editor, M = e.M;
  if (e.isNew) setTop("New channel", "Set up where videos come from, when they go live and how they're titled");
  else channelTop(S.channels.find(c => c.id === e.id));
  const head = (e.isNew ? "" : channelTabs(e.id, "settings")) + errorBox() + modeTabs();
  if (e.mode === "yaml") {
    return `${head}<div class="card"><div class="card-body">
      <p class="muted small" style="margin-top:0">Edit the channel file directly. It's checked before saving, and the previous version is kept in <code>data/backups</code>.</p>
      <textarea class="code" id="yaml" rows="32" spellcheck="false" oninput="markDirty()">${esc(e.yaml || "id: my-channel\nname: My channel\n")}</textarea></div></div>${savebar()}`;
  }
  const aliases = Object.keys(C.config.paths || {});
  const copyFrom = e.isNew && S.channels.length ? `<div class="toolbar"><span class="muted">Start from</span>
      <select data-act="copyfrom"><option value="">Empty channel</option>${S.channels.map(c => `<option value="${c.id}">Copy of ${esc(c.name)}</option>`).join("")}</select></div>` : "";
  const src = (M.sources || []).map((s, i) => `<div class="sub-card">
      <div class="head">Folder ${i + 1}<div class="right"><button type="button" class="btn btn-sm btn-ghost btn-danger" data-act="arr-del" data-path="sources" data-i="${i}">Remove</button></div></div>
      ${field("Folder", inp(`sources.${i}.path`, s.path, { cls: "code", ph: aliases[0] ? "${" + aliases[0] + "}" : "/path/to/videos" }),
        aliases.length ? `Folder shortcuts from Settings: ${aliases.map(a => `<code>\${${esc(a)}}</code>`).join(" ")}` : "")}
      ${field("File types", listInp(`sources.${i}.patterns`, s.patterns, "*.mp4, *.mkv"))}
      ${field("Wait until finished", `<div class="row">${inp(`sources.${i}.settle_seconds`, s.settle_seconds, { t: "i", type: "number", cls: "w-sm", ph: "120" })}<span class="muted">seconds unchanged and not open for writing</span></div>`)}
      ${field("Options", `<div class="row" style="flex-wrap:wrap;gap:16px">${chk(`sources.${i}.require_sidecar`, s.require_sidecar, "Wait for the metadata file (<code>.json</code>)")}${chk(`sources.${i}.recursive`, s.recursive, "Include subfolders")}</div>`)}
      ${field("Filename pattern", inp(`sources.${i}.filename_regex`, s.filename_regex, { cls: "code", ph: "(?P<year>\\d{4})-(?P<month>\\d{2})-(?P<day>\\d{2})" }), "Optional regex. Named groups become variables; year/month/day set the recording date.")}
      ${field("Ignore files before", inp(`sources.${i}.since`, s.since, { type: "date", cls: "w-md" }))}
      ${field("Move after upload", inp(`sources.${i}.move_to`, s.move_to, { cls: "code", ph: aliases[0] ? "${" + aliases[0] + "}/uploaded" : "/path/to/videos/uploaded" }), "Optional. After a real upload the file (and its .json/.jpg) moves to this folder. Not done in test mode.")}
    </div>`).join("");
  const rules = (M.rules || []).map((r, i) => `<div class="sub-card">
      <div class="head">Rule ${i + 1}<div class="right">
        <button type="button" class="btn btn-sm btn-ghost" data-act="arr-move" data-path="rules" data-i="${i}" data-d="-1" ${i ? "" : "disabled"}>↑</button>
        <button type="button" class="btn btn-sm btn-ghost" data-act="arr-move" data-path="rules" data-i="${i}" data-d="1" ${i < M.rules.length - 1 ? "" : "disabled"}>↓</button>
        <button type="button" class="btn btn-sm btn-ghost btn-danger" data-act="arr-del" data-path="rules" data-i="${i}">Remove</button></div></div>
      ${field("When", kvCtl(`rules.${i}.when`, r.when, "when", ["variable", "matches (regex, true/false)"]), "All conditions must match. Leave empty to always apply.")}
      ${field("Then set", kvCtl(`rules.${i}.set`, r.set, "set", ["setting", "value"]), "e.g. <code>playlist_id</code>, <code>title_template</code>, <code>tags</code>, or <code>skip</code> = true")}
      ${field("", chk(`rules.${i}.stop`, r.stop, "Don't check later rules if this one matches"))}
    </div>`).join("");
  const counter = M.metadata?.counter && typeof M.metadata.counter === "object" ? M.metadata.counter : M.metadata?.counter ? { name: M.metadata.counter } : {};
  return `${head}${copyFrom}
  <datalist id="setkeys">${["playlist_id", "title_template", "description_template", "tags", "skip", "date_format", "counter"].map(k => `<option value="${k}">`).join("")}</datalist>
  <div class="editor"><div>
    <div class="card"><div class="card-body">
      <div class="section"><h3>General</h3><p class="desc">How the channel shows up here and whether it's active.</p><div class="fields">
        ${field("Name", inp("name", M.name, { ph: "My Clips" }))}
        ${field("ID", inp("id", M.id, { ro: !e.isNew, cls: "code", ph: "my-clips" }), e.isNew ? "Lowercase, no spaces. Used for the file name and history; it can't be changed later." : "Can't be changed. History is linked to it.")}
        ${field("YouTube handle", inp("handle", M.handle, { ph: "@MyChannel" }), "Used to check that you connected the right channel.")}
        ${field("Status", `<div class="row" style="gap:16px;flex-wrap:wrap">${chk("enabled", M.enabled !== false, "Active")}${chk("require_approval", M.require_approval, "Hold every video for my approval")}</div>`)}
        ${field("Test mode", sel("dry_run", M.dry_run === undefined ? "" : String(M.dry_run), [["", `Use global setting (currently ${S.dry_run ? "on" : "off"})`], ["true", "Always simulate uploads"], ["false", "Always upload for real"]], "tri"))}
      </div></div>
      <div class="section"><h3>Source folders</h3><p class="desc">Where this channel's videos come from. A file is only picked up once it's completely written.</p>
        ${src || `<div class="faint">No folders yet</div>`}
        <button type="button" class="btn btn-sm" style="margin-top:10px" data-act="arr-add" data-path="sources">+ Add folder</button></div>
      <div class="section"><h3>Release schedule</h3><p class="desc">Videos go up as private and YouTube publishes them at the next free time.</p><div class="fields">
        ${field("Release times", listInp("schedule.slots", M.schedule?.slots, "17:00, 19:00"), "Your local time, separated by commas. Leave empty to publish right after upload.")}
        ${field("Days", daysCtl("schedule.days", M.schedule?.days))}
        ${field("Videos per time", inp("schedule.per_slot", M.schedule?.per_slot, { t: "i", type: "number", cls: "w-sm", ph: "1" }))}
        ${field("Max per day", inp("schedule.max_per_day", M.schedule?.max_per_day, { t: "i", type: "number", cls: "w-sm", ph: "auto" }))}
        ${field("Lead time", `<div class="row">${inp("schedule.lead_minutes", M.schedule?.lead_minutes, { t: "i", type: "number", cls: "w-sm", ph: "60" })}<span class="muted">minutes, minimum between pick-up and release</span></div>`)}
        ${field("Earliest release", `<div class="row">${inp("schedule.min_days_after_recording", M.schedule?.min_days_after_recording, { t: "i", type: "number", cls: "w-sm", ph: "–" })}<span class="muted">day(s) after the recording date</span></div>`)}
      </div></div>
      <div class="section"><h3>Title & description</h3><p class="desc">Use <code>{variables}</code> in braces; click a variable to insert it. Dates take a format, e.g. <code>{date:%d.%m.%Y}</code>.</p><div class="fields">
        ${field("Title", inp("metadata.title_template", M.metadata?.title_template, { tpl: true, ph: "{title}" }) + varChips())}
        ${field("Description", area("metadata.description_template", M.metadata?.description_template, { tpl: true, rows: 9 }))}
        ${field("Tags", listInp("metadata.tags", M.metadata?.tags, "gaming, {game}"))}
        ${field("Playlist ID", inp("metadata.playlist_id", M.metadata?.playlist_id, { cls: "code", ph: "PL…" }), (e.isNew ? "After connecting the channel you can look up playlist IDs on its YouTube connection tab." : `Find IDs on the <a href="#/channel/${e.id}/connection">YouTube connection</a> tab.`) + " Rules can set different playlists.")}
        ${field("Episode counter", `<div class="row">${inp("metadata.counter.name", counter.name, { cls: "code", ph: "part" })}<span class="muted nowrap">starting at</span>${inp("metadata.counter.start", counter.start, { t: "i", type: "number", cls: "w-sm", ph: "1" })}</div>`, "Creates a variable, e.g. <code>{part}</code>, that goes up by one for every video.")}
        ${field("Fixed values", kvCtl("metadata.defaults", M.metadata?.defaults, "plain", ["variable", "value"]), "Your own variables, e.g. <code>game</code> = My Game.")}
        ${field("Date format", inp("metadata.date_format", M.metadata?.date_format, { cls: "code w-md", ph: "%d.%m.%Y" }))}
      </div></div>
      <div class="section"><h3>Upload settings</h3><div class="fields">
        ${field("Category", sel("upload.category_id", M.upload?.category_id ?? "20", CATEGORIES))}
        ${field("Language", inp("upload.language", M.upload?.language, { cls: "w-sm", ph: "de" }))}
        ${field("Options", `<div style="display:grid;gap:2px">${chk("upload.notify_subscribers", M.upload?.notify_subscribers !== false, "Notify subscribers")}
            ${chk("upload.made_for_kids", M.upload?.made_for_kids, "Made for kids")}${chk("upload.thumbnails", M.upload?.thumbnails !== false, "Use a thumbnail image next to the video (<code>.jpg</code>/<code>.png</code>)")}</div>`)}
        ${field("Visibility without a release time", sel("upload.privacy", M.upload?.privacy ?? "public", [["public", "Public"], ["unlisted", "Unlisted"], ["private", "Private"]]))}
      </div></div>
      <div class="section"><h3>Rules</h3><p class="desc">Adjust settings per video, checked from top to bottom. Conditions are regular expressions matched against the variables (case-insensitive).</p>
        ${rules || `<div class="faint">No rules</div>`}
        <button type="button" class="btn btn-sm" style="margin-top:10px" data-act="arr-add" data-path="rules">+ Add rule</button></div>
      <div class="section"><h3>Advanced</h3><div class="fields">
        ${field("YouTube channel ID", inp("youtube_channel_id", M.youtube_channel_id, { cls: "code", ph: "UC…" }), "Optional extra safety check before uploading.")}
      </div></div>
    </div></div>
    ${savebar(e.isNew ? "" : `<button class="btn btn-danger" data-act="ch-delete">Delete channel</button>`)}
  </div>
  <aside class="preview"><div class="card"><div class="card-head"><h2>Preview</h2><div class="right faint small" id="pvsrc"></div></div><div class="card-body" id="pv">${previewBody()}</div></div></aside>
  </div>`;
}
function varChips() {
  const vars = editor.preview?.variables || ["title", "description", "stem", "filename", "date", "recorded", "publish"];
  return `<div class="var-chips" id="varchips">${[...new Set([...vars, "publish"])].map(v => `<button type="button" data-act="ins" data-v="${esc(v)}">{${esc(v)}}</button>`).join("")}</div>`;
}
function previewBody() {
  const p = editor.preview;
  if (!p) return `<div class="faint">Loading…</div>`;
  const parts = [];
  if (p.errors?.length) parts.push(`<div class="pv-err">${p.errors.map(esc).join("<br>")}</div>`);
  if (p.title !== undefined) {
    if (p.skip) parts.push(`<div class="notice" style="margin:0">A rule skips this video, so it would not be uploaded.</div>`);
    parts.push(`<div><div class="pv-label">Title · ${p.title.length}/100</div><div class="pv-title">${esc(p.title)}</div></div>`);
    parts.push(`<div><div class="pv-label">Description</div><div class="pv-desc">${esc(p.description) || '<span class="faint">empty</span>'}</div></div>`);
    parts.push(`<div><div class="pv-label">Tags</div><div class="small">${p.tags.length ? p.tags.map(t => `<span class="tag">${esc(t)}</span>`).join(" ") : '<span class="faint">none</span>'}</div></div>`);
    parts.push(`<div><div class="pv-label">Playlist</div><div class="mono">${esc(p.playlist_id || "–")}</div></div>`);
    if (p.missing?.length) parts.push(`<div class="notice" style="margin:0">Not filled: ${p.missing.map(m => `<code>{${esc(m)}}</code>`).join(" ")}. Videos like this wait for review.</div>`);
    parts.push(`<div><div class="pv-label">Next releases</div><div class="small num">${p.next_slots.length ? p.next_slots.map(s => esc(fmtWhen(s))).join("<br>") : "Immediately after upload"}</div></div>`);
  }
  if (p.sources?.length) parts.push(`<div><div class="pv-label">Folders</div>${p.sources.map(s => `<div class="small"><span class="dot ${s.exists ? "s-ok" : "s-error"}"></span> <span class="mono">${esc(s.path)}</span> <span class="faint">${s.exists ? `${s.files} file(s)` : "not found"}</span></div>`).join("")}</div>`);
  return parts.join("");
}
let pvTimer;
function schedulePreview(ms = 350) {
  clearTimeout(pvTimer);
  pvTimer = setTimeout(async () => {
    if (editor?.kind !== "channel" || editor.mode !== "form") return;
    try { editor.preview = await post("/api/channels/preview", { data: cleanup(editor.M) }, { quiet: true }); }
    catch (err) { editor.preview = { errors: [err.message] }; }
    const pv = $("#pv"); if (pv) pv.innerHTML = previewBody();
    const src = $("#pvsrc"); if (src) src.textContent = editor.preview?.sample ? `using ${editor.preview.sample}` : editor.preview?.title !== undefined ? "example values" : "";
    const vc = $("#varchips"); if (vc) vc.outerHTML = varChips();
  }, ms);
}

/* -------------------------------------------------------- workflow editor */
const STEP_LABEL = { command: "Run a program", scan: "Detect new videos", upload: "Upload & schedule" };
const STEP_DEFAULT = {
  command: { type: "command", name: "Create clips", watch: "", patterns: ["*.mkv", "*.mp4"], settle_seconds: 120, output_dir: "", command: [] },
  scan: { type: "scan", name: "Detect new videos" },
  upload: { type: "upload", name: "Upload & schedule" },
};
function vWorkflows() {
  setTop("Workflows", "Automations that run on a schedule or when new files arrive", `<a class="btn btn-primary" href="#/workflows/new">New workflow</a>`);
  if (!S.workflows.length) return `<div class="card"><div class="empty">No workflows yet. <a href="#/workflows/new">Create one</a></div></div>`;
  return S.workflows.map(w => `<div class="card">
    <div class="card-head"><h2>${esc(w.name)}</h2>${w.running ? status("running") : !w.enabled ? `<span class="dot s-skipped">Disabled</span>` : ""}
      <div class="right"><a class="btn btn-sm btn-ghost" href="#/workflows/${w.id}">Edit</a><button class="btn btn-sm" data-act="run" data-id="${w.id}" ${w.running ? "disabled" : ""}>Run now</button></div></div>
    <div class="card-body" style="display:grid;gap:8px">
      <div class="row small" style="flex-wrap:wrap;gap:6px">${w.steps.map((s, i) => `${i ? '<span class="faint">→</span>' : ""}<span class="tag">${esc(s.name || STEP_LABEL[s.type] || s.type)}</span>`).join("")}</div>
      <div class="small muted">${esc(triggerText(w))}${w.next ? ` · next run ${esc(fmtWhen(w.next))}` : ""}</div>
      ${w.watch ? `<div class="small muted">Watching <span class="mono">${esc([].concat(w.watch.paths).join(", "))}</span>${w.watch.last_trigger ? ` · last triggered ${esc(rel(w.watch.last_trigger))}` : ""}</div>` : ""}
      ${w.watch?.waiting?.length ? `<div class="small" style="color:var(--amber)">Still being written: ${esc(w.watch.waiting.join(", "))}</div>` : ""}
      ${w.on_finish ? `<div class="small muted">Afterwards: <code>${esc([].concat(w.on_finish).join(" "))}</code> ${S.on_finish_disabled ? "(disabled)" : ""}
        <button class="btn btn-sm btn-ghost" data-act="onfinish" data-e="${S.on_finish_disabled}">${S.on_finish_disabled ? "Enable" : "Disable for now"}</button></div>` : ""}
    </div>
    <div class="card-foot">${w.last ? `Last run ${esc(rel(w.last.started_at))}: ${status(w.last.status)} <span class="faint">${esc(w.last.summary || "")}</span>` : "Never run"}</div>
  </div>`).join("");
}
function initWorkflowEditor(id) {
  const key = "wf:" + (id || "new");
  if (editor?.key === key) return;
  const raw = (C.config.workflows || []).find(w => w.id === id);
  const M = raw ? clone(raw) : { id: "", name: "", enabled: true, steps: [clone(STEP_DEFAULT.scan), clone(STEP_DEFAULT.upload)] };
  editor = { kind: "workflow", key, id, M, isNew: !raw, dirty: false, mode: "form", errors: null };
}
function vWorkflowEditor() {
  const e = editor, M = e.M;
  setTop(e.isNew ? "New workflow" : esc(M.name || M.id), "Workflows run their steps in order");
  const aliases = Object.keys(C.config.paths || {});
  const pathHelp = aliases.length ? `Folder shortcuts: ${aliases.map(a => `<code>\${${esc(a)}}</code>`).join(" ")}` : "";
  const chBoxes = (i, list) => `<div class="row" style="flex-wrap:wrap;gap:14px">${S.channels.map(c => `<label class="check"><input type="checkbox" data-act="step-ch" data-i="${i}" data-ch="${c.id}" ${(list || []).includes(c.id) ? "checked" : ""}>${esc(c.name)}</label>`).join("")}</div>`;
  const trig = (key, on, title, body) => `<div class="sub-card"><label class="head check" style="padding:0"><input type="checkbox" data-act="toggle" data-k="${key}" ${on ? "checked" : ""}> ${title}</label>${on ? body : ""}</div>`;
  const steps = (M.steps || []).map((s, i) => `<div class="sub-card">
    <div class="head"><span class="faint">${i + 1}.</span>
      <select data-act="steptype" data-i="${i}" style="width:auto">${Object.entries(STEP_LABEL).map(([k, l]) => `<option value="${k}" ${s.type === k ? "selected" : ""}>${l}</option>`).join("")}</select>
      <div class="right"><button type="button" class="btn btn-sm btn-ghost" data-act="arr-move" data-path="steps" data-i="${i}" data-d="-1" ${i ? "" : "disabled"}>↑</button>
      <button type="button" class="btn btn-sm btn-ghost" data-act="arr-move" data-path="steps" data-i="${i}" data-d="1" ${i < M.steps.length - 1 ? "" : "disabled"}>↓</button>
      <button type="button" class="btn btn-sm btn-ghost btn-danger" data-act="arr-del" data-path="steps" data-i="${i}">Remove</button></div></div>
    ${field("Name", inp(`steps.${i}.name`, s.name, { ph: STEP_LABEL[s.type] }))}
    ${s.type === "command" ? `
      ${field("Input folder", inp(`steps.${i}.watch`, s.watch, { cls: "code", ph: "${recordings}" }), pathHelp)}
      ${field("File types", listInp(`steps.${i}.patterns`, s.patterns, "*.mkv, *.mp4"))}
      ${field("Wait until finished", `<div class="row">${inp(`steps.${i}.settle_seconds`, s.settle_seconds ?? (s.settle_minutes != null ? s.settle_minutes * 60 : undefined), { t: "i", type: "number", cls: "w-sm", ph: "120" })}<span class="muted">seconds</span></div>`)}
      ${field("Output folder", inp(`steps.${i}.output_dir`, s.output_dir, { cls: "code", ph: "${clips}" }), "Available as <code>{out}</code> in the command.")}
      ${field("Command", area(`steps.${i}.command`, [].concat(s.command ?? []).join("\n"), { t: "cmd", cls: "code", rows: 5, ph: "python3\n/home/me/clipper.py\n--input\n{file}\n--out\n{out}" }),
        "One argument per line, or one line for a shell command. Placeholders: <code>{file}</code> <code>{stem}</code> <code>{name}</code> <code>{dir}</code> <code>{out}</code> <code>{date}</code>")}
      ${field("Timeout", `<div class="row">${inp(`steps.${i}.timeout_minutes`, s.timeout_minutes, { t: "i", type: "number", cls: "w-sm", ph: "180" })}<span class="muted">minutes</span></div>`)}
      ${field("Ignore files before", inp(`steps.${i}.since`, s.since, { type: "date", cls: "w-md" }))}
      ${field("Options", `<div style="display:grid;gap:2px">${chk(`steps.${i}.retry_failed`, s.retry_failed, "Retry failed files automatically")}${chk(`steps.${i}.stop_on_error`, s.stop_on_error, "Stop the workflow if this step fails")}</div>`)}`
    : `${field("Channels", chBoxes(i, s.channels), "None selected = all channels.")}
      ${s.type === "upload" ? field("Upload ahead", `<div class="row">${inp(`steps.${i}.upload_ahead_days`, s.upload_ahead_days, { t: "i", type: "number", cls: "w-sm", ph: "30" })}<span class="muted">days before release, at most</span></div>`) : ""}`}
  </div>`).join("");
  const of = M.on_finish || {};
  return `${errorBox()}<div style="max-width:880px"><div class="card"><div class="card-body">
    <div class="section"><h3>General</h3><div class="fields">
      ${field("Name", inp("name", M.name, { ph: "Nightly clips" }))}
      ${field("ID", inp("id", M.id, { ro: !e.isNew, cls: "code", ph: "nightly" }))}
      ${field("Status", chk("enabled", M.enabled !== false, "Active"))}
    </div></div>
    <div class="section"><h3>When it runs</h3><p class="desc">Combine as many triggers as you like. "Run now" always works.</p>
      ${trig("at", M.at, "At fixed times", `<div class="fields">${field("Times", listInp("at", M.at, "00:00"))}${field("Days", daysCtl("days", M.days))}
        ${field("", chk("catch_up", M.catch_up !== false, "Catch up on a missed time after start-up (e.g. the PC was off)"))}</div>`)}
      ${trig("every", M.every_minutes, "Repeatedly", field("Every", `<div class="row">${inp("every_minutes", M.every_minutes, { t: "i", type: "number", cls: "w-sm" })}<span class="muted">minutes</span></div>`))}
      ${trig("watch", M.watch, "When new files are finished", `<div class="fields">
        ${field("Folders", area("watch.paths", [].concat(M.watch?.paths ?? []).join("\n"), { t: "ln", cls: "code", rows: 2, ph: "${recordings}" }), "One per line. " + pathHelp)}
        ${field("File types", listInp("watch.patterns", M.watch?.patterns, "*.mkv, *.mp4"))}
        ${field("Wait until finished", `<div class="row">${inp("watch.settle_seconds", M.watch?.settle_seconds, { t: "i", type: "number", cls: "w-sm", ph: "120" })}<span class="muted">seconds unchanged and not open for writing</span></div>`)}
        ${field("Check every", `<div class="row">${inp("watch.poll_seconds", M.watch?.poll_seconds, { t: "i", type: "number", cls: "w-sm", ph: "15" })}<span class="muted">seconds</span></div>`)}</div>`)}
    </div>
    <div class="section"><h3>Steps</h3><p class="desc">Run in this order.</p>${steps || `<div class="faint">No steps</div>`}
      <div class="btn-group" style="margin-top:10px">${Object.entries(STEP_LABEL).map(([k, l]) => `<button type="button" class="btn btn-sm" data-act="step-add" data-t="${k}">+ ${l}</button>`).join("")}</div></div>
    <div class="section"><h3>Afterwards</h3>
      ${trig("on_finish", M.on_finish, "Run a command when the workflow is done", `<div class="fields">
        ${field("Command", area("on_finish.command", [].concat(of.command ?? []).join("\n"), { t: "cmd", cls: "code", rows: 2, ph: "systemctl poweroff" }), "e.g. <code>systemctl poweroff</code> to turn the PC off. You can pause this from the Workflows page.")}
        ${field("Wait first", `<div class="row">${inp("on_finish.delay_seconds", of.delay_seconds, { t: "i", type: "number", cls: "w-sm", ph: "60" })}<span class="muted">seconds</span></div>`)}
        ${field("Only if", `<div style="display:grid;gap:2px">${chk("on_finish.only_if_idle", of.only_if_idle !== false, "nothing else is running or waiting")}${chk("on_finish.only_on_success", of.only_on_success !== false, "the run succeeded")}</div>`)}</div>`)}
    </div>
  </div></div>${savebar(e.isNew ? "" : `<button class="btn btn-danger" data-act="wf-delete">Delete workflow</button>`)}</div>`;
}

/* ------------------------------------------------------------- settings */
const SETTINGS_KEYS = ["timezone", "dry_run", "paths", "server", "google", "channels_enabled"];
function initSettingsEditor() {
  if (editor?.key === "settings") return;
  const M = {}; SETTINGS_KEYS.forEach(k => { if (C.config[k] !== undefined) M[k] = clone(C.config[k]); });
  editor = { kind: "settings", key: "settings", M, isNew: false, dirty: false, mode: "form", errors: null, yaml: C.config_yaml };
}
function vSettings() {
  const e = editor, M = e.M;
  setTop("Settings", `Saved to <span class="mono">${esc(C.config_file)}</span>`);
  if (e.mode === "yaml") return `${errorBox()}${modeTabs()}<div class="card"><div class="card-body">
      <p class="muted small" style="margin-top:0">The whole machine config, including workflows. It's checked before saving, and the previous version is kept in <code>data/backups</code>.</p>
      <textarea class="code" id="yaml" rows="34" spellcheck="false" oninput="markDirty()">${esc(e.yaml)}</textarea></div></div>${savebar()}`;
  const sel_ch = M.channels_enabled;
  const cs = C.client_secret;
  return `${errorBox()}${modeTabs()}<div style="max-width:880px"><div class="card"><div class="card-body">
    <div class="section"><h3>General</h3><div class="fields">
      ${field("Time zone", inp("timezone", M.timezone, { ph: "Europe/Berlin", list: "tzs", cls: "w-md" }) + `<datalist id="tzs">${["Europe/Berlin", "Europe/Vienna", "Europe/Zurich", "Europe/London", "Europe/Paris", "Europe/Amsterdam", "UTC"].map(z => `<option value="${z}">`).join("")}</datalist>`, "Release times and fixed workflow times use this zone.")}
      ${field("Test mode", chk("dry_run", M.dry_run !== false, "Simulate all uploads, so nothing is sent to YouTube"), "Channels can override this.")}
      ${S.dry_run ? field("Demo data", `<div class="btn-group">${demoButtons()}</div>`,
        "Fills the dashboard with every video status, channel state and workflow result so you can see how everything looks. " +
        "<b>Play live activity</b> simulates a recording being written, a folder-triggered workflow and an upload for about a minute. " +
        "Demo videos are never uploaded, and removing the demo data cleans up everything it added.") : ""}
    </div></div>
    <div class="section"><h3>Folder shortcuts</h3><p class="desc">Name your folders once and use them everywhere as <code>\${name}</code>. Each machine can point the same name to a different place.</p>
      ${kvCtl("paths", M.paths, "plain", ["name, e.g. clips", "/path/to/folder"])}
      ${Object.keys(C.resolved_paths).length ? `<div class="help" style="margin-top:8px">${Object.entries(C.resolved_paths).map(([k, v]) => `<div><code>\${${esc(k)}}</code> → <span class="mono">${esc(v)}</span></div>`).join("")}</div>` : ""}</div>
    <div class="section"><h3>Google API</h3><p class="desc">One OAuth client (type <b>Desktop app</b>) from Google Cloud Console with YouTube Data API v3 enabled. It's shared by all channels.</p><div class="fields">
      ${field("OAuth client", `${cs ? `<span class="dot s-ok">${esc(cs.type)} · <span class="mono">${esc(cs.client_id)}</span></span>` : `<span class="dot s-error">Not added yet</span>`}
        <div class="row" style="margin-top:8px"><input type="file" accept=".json,application/json" data-act="secretfile" style="padding-top:4px"></div>`, `Stored at <span class="mono">${esc(C.client_secret_path)}</span>`)}
      ${field("Daily upload limit", inp("google.daily_upload_limit", M.google?.daily_upload_limit, { t: "i", type: "number", cls: "w-sm", ph: "6" }), "All channels share one daily API quota. Uploads beyond this wait for the next day.")}
    </div></div>
    <div class="section"><h3>This machine</h3><p class="desc">Useful when the PC only clips and the NAS does the uploads.</p><div class="fields">
      ${field("Channels handled here", `<div style="display:grid;gap:4px">
        <label class="check"><input type="radio" name="chmode" data-act="chmode" value="all" ${sel_ch == null ? "checked" : ""}> All channels</label>
        <label class="check"><input type="radio" name="chmode" data-act="chmode" value="some" ${sel_ch != null ? "checked" : ""}> Only these:</label>
        ${sel_ch != null ? `<div class="row" style="flex-wrap:wrap;gap:14px;padding-left:24px">${Object.keys(C.channels).map(id => `<label class="check"><input type="checkbox" data-act="chsel" data-ch="${id}" ${sel_ch.includes(id) ? "checked" : ""}>${esc(C.channels[id].data.name || id)}</label>`).join("") || '<span class="faint">no channels</span>'}</div>` : ""}</div>`)}
      ${field("Dashboard access", sel("server.host", M.server?.host ?? "127.0.0.1", [["127.0.0.1", "Only this computer"], ["0.0.0.0", "All devices in my network (no password!)"]]), "Takes effect after restarting Nightshift.")}
      ${field("Port", inp("server.port", M.server?.port, { t: "i", type: "number", cls: "w-sm", ph: "8765" }))}
    </div></div>
  </div></div>${savebar()}</div>`;
}

/* --------------------------------------------------------------- events */
const ACT = {
  nav: el => { location.hash = el.dataset.h; },
  demo: async el => {
    const a = el.dataset.a;
    if (a === "clear" && !confirm("Remove all demo data again?")) return;
    el.disabled = true;
    try {
      const r = await post(`/api/demo/${a}`);
      toast(a === "seed" ? `Demo data loaded: ${r.items} videos, ${r.channels} extra channels, ${r.workflows} workflows`
        : a === "live" ? (r.started ? "Live demo started, watch the overview for about a minute" : "Already running") : "Demo data removed");
      C = null; if (editor?.kind === "settings") editor = null;
      await refresh(); await render();
    } catch { el.disabled = false; }
  },
  run: el => post(`/api/workflows/${el.dataset.id}/run`).then(r => { toast(r.started ? "Workflow started" : "Already running"); tick(); }),
  item: el => openItem(+el.dataset.id),
  close: () => closeDrawer(),
  watch: el => openPlayer(el.dataset.src, el.dataset.title),
  pclose: el => el.closest("dialog").close(),
  runtoggle: el => { const n = el.parentElement.dataset.run; ui.openRuns.has(n) ? ui.openRuns.delete(n) : ui.openRuns.add(n); },  // <details> toggles itself
  iact: el => post(`/api/items/${el.dataset.id}/${el.dataset.a}`).then(() => { toast("Done"); tick(); }),
  isave: el => post(`/api/items/${el.dataset.id}/edit`, { title: $("#d_title").value, description: $("#d_desc").value,
    tags: $("#d_tags").value, playlist_id: $("#d_pl").value, publish_at: $("#d_pub").value }).then(() => { toast("Saved"); tick(); }),
  ireschedule: el => $("#d_pub").value ? post(`/api/items/${el.dataset.id}/reschedule`, { publish_at: $("#d_pub").value })
    .then(() => { toast("Release changed on YouTube"); tick(); }) : toast("Pick a release time first", true),
  schedview: el => {
    const v = el.dataset.v;
    if (v === ui.sched) ui[v] = 0;   // clicking the active view jumps back to today / this week / this month
    ui.sched = v; localStorage.setItem("nightshift.sched", v); render();
  },
  schednav: el => {
    ui[ui.sched] += +el.dataset.d; render();
  },
  openday: (el, e) => {
    if (e.target.closest(".mev")) return;            // a release inside the cell opens its details instead
    const diff = Math.round((dayDate(el.dataset.k) - dayDate(dayKey(S.now))) / 864e5);
    ui.sched = "day"; ui.day = diff; localStorage.setItem("nightshift.sched", "day"); render();
  },
  legend: el => { el.checked ? ui.hidden.delete(el.dataset.id) : ui.hidden.add(el.dataset.id); render(); },
  qtab: el => { ui.qStatus = el.dataset.k; render(); },
  acttab: el => { ui.actTab = el.dataset.k; render(); },
  scan: el => post(`/api/channels/${el.dataset.id}/scan`).then(r => { toast(`${r.new} new video(s) found`); tick(); }),
  pause: el => post(`/api/channels/${el.dataset.id}/pause`, { paused: el.dataset.p === "true" }).then(tick),
  "rec-retry": el => { const r = S.recordings[+el.dataset.n];
    if (r.status !== "ok" || confirm("Run the clipper again for this recording? This creates new clips."))
      post("/api/recordings/retry", { step_key: r.step_key, path: r.path }).then(() => { toast("Started"); tick(); }); },
  onfinish: el => post("/api/on_finish", { enabled: el.dataset.e === "true" }).then(tick),
  auth: async el => {
    const win = window.open("about:blank", "_blank");
    try { const r = await post(`/api/channels/${el.dataset.id}/auth`); win ? (win.location = r.url) : (location.href = r.url); }
    catch { win?.close(); }
  },
  disconnect: el => confirm("Remove the YouTube connection for this channel?") && post(`/api/channels/${el.dataset.id}/disconnect`).then(tick),
  playlists: async el => {
    const box = $("#playlists"); box.innerHTML = `<div class="empty">Loading…</div>`;
    try {
      const r = await post(`/api/channels/${el.dataset.id}/playlists`);
      box.innerHTML = r.length ? `<table class="t"><thead><tr><th>Playlist</th><th>ID</th><th></th></tr></thead><tbody>${r.map(p =>
        `<tr><td>${esc(p.title)}</td><td class="mono small">${esc(p.id)}</td><td><button class="btn btn-sm" data-act="copy" data-v="${esc(p.id)}">Copy ID</button></td></tr>`).join("")}</tbody></table>` : `<div class="empty">No playlists on this channel</div>`;
    } catch (err) { box.innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
  },
  ttdone: async el => {
    await post(`/api/tiktok/${el.dataset.id}/done`, { done: !!el.dataset.done });
    await loadTikTok(true); render();
  },
  copy: el => navigator.clipboard.writeText(el.dataset.v).then(() => toast("Copied")),
  // ---- editors
  "ed-mode": async el => {
    if (el.dataset.m === editor.mode) return;
    if (editor.dirty && !confirm("Switching discards unsaved changes in the current view. Continue?")) return;
    editor = null; await loadConfig(); await render();   // re-init from the saved file
    if (editor) { editor.mode = el.dataset.m; rerenderView(); }
  },
  "ed-cancel": () => { if (!editor.dirty || confirm("Discard your changes?")) { const m = editor.mode; editor = null; render().then(() => { editor.mode = m; rerenderView(); }); } },
  "ed-save": () => saveEditor(),
  "ch-delete": async () => {
    if (!confirm(`Delete the channel "${editor.M.name}"? The file is backed up and its history stays in the database.`)) return;
    await post(`/api/channels/${editor.id}/delete`); editor.dirty = false; await afterSave(); go("#/overview"); toast("Channel deleted");
  },
  "wf-delete": async () => {
    if (!confirm(`Delete the workflow "${editor.M.name || editor.M.id}"?`)) return;
    await post(`/api/workflows/${editor.id}/delete`); editor.dirty = false; await afterSave(); go("#/workflows"); toast("Workflow deleted");
  },
  copyfrom: el => {
    const src = el.value ? clone(C.channels[el.value].data) : clone(NEW_CHANNEL);
    Object.assign(src, { id: "", name: "", handle: "" }); delete src.youtube_channel_id; delete src.token;
    editor.M = src; markDirty(); rerenderView(); schedulePreview(0);
  },
  "arr-add": el => {
    const p = el.dataset.path, arr = getP(editor.M, p) || [];
    arr.push(p === "sources" ? { path: "", patterns: ["*.mp4", "*.mkv"], settle_seconds: 120 } : { when: {}, set: {} });
    setP(editor.M, p, arr); markDirty(); rerenderView(); schedulePreview();
  },
  "arr-del": el => { const arr = getP(editor.M, el.dataset.path); arr.splice(+el.dataset.i, 1); markDirty(); rerenderView(); schedulePreview(); },
  "arr-move": el => {
    const arr = getP(editor.M, el.dataset.path), i = +el.dataset.i, j = i + +el.dataset.d;
    [arr[i], arr[j]] = [arr[j], arr[i]]; markDirty(); rerenderView(); schedulePreview();
  },
  day: el => {
    const p = el.dataset.path, d = el.dataset.day;
    let cur = (getP(editor.M, p) || DAYS).map(x => String(x).toLowerCase().slice(0, 3));
    cur = cur.includes(d) ? cur.filter(x => x !== d) : [...cur, d];
    cur = DAYS.filter(x => cur.includes(x));
    setP(editor.M, p, cur.length === 7 ? undefined : cur); markDirty(); rerenderView(); schedulePreview();
  },
  "kv-add": el => {
    const [a, b] = (el.dataset.ph || "name|value").split("|");
    el.parentElement.insertAdjacentHTML("beforebegin", `<div class="kvrow"><input data-k placeholder="${esc(a)}" ${el.dataset.mode === "set" ? 'list="setkeys"' : ""}><input data-v placeholder="${esc(b)}"><button type="button" class="btn btn-ghost btn-icon" data-act="kv-del">✕</button></div>`);
    el.parentElement.previousElementSibling.querySelector("[data-k]").focus();
  },
  "kv-del": el => { const box = el.closest("[data-kv]"); el.closest(".kvrow").remove(); setP(editor.M, box.dataset.kv, readKv(box)); markDirty(); schedulePreview(); },
  ins: el => {
    const t = lastTpl && document.body.contains(lastTpl) ? lastTpl : $("[data-tpl]");
    if (!t) return;
    const s = t.selectionStart ?? t.value.length, v = `{${el.dataset.v}}`;
    t.value = t.value.slice(0, s) + v + t.value.slice(t.selectionEnd ?? s);
    t.focus(); t.setSelectionRange(s + v.length, s + v.length); t.dispatchEvent(new Event("input", { bubbles: true }));
  },
  toggle: el => {
    const k = el.dataset.k, M = editor.M;
    if (k === "at") el.checked ? (M.at = ["00:00"]) : (delete M.at, delete M.days);
    if (k === "every") el.checked ? (M.every_minutes = 60) : delete M.every_minutes;
    if (k === "watch") el.checked ? (M.watch = { paths: [], patterns: ["*.mkv", "*.mp4"], settle_seconds: 120 }) : delete M.watch;
    if (k === "on_finish") el.checked ? (M.on_finish = { command: "", delay_seconds: 120 }) : delete M.on_finish;
    markDirty(); rerenderView();
  },
  "step-add": el => { (editor.M.steps ||= []).push(clone(STEP_DEFAULT[el.dataset.t])); markDirty(); rerenderView(); },
  "step-ch": el => {
    const s = editor.M.steps[+el.dataset.i], set = new Set(s.channels || []);
    el.checked ? set.add(el.dataset.ch) : set.delete(el.dataset.ch);
    s.channels = set.size ? [...set] : undefined; if (!set.size) delete s.channels; markDirty();
  },
  chmode: el => { el.value === "all" ? delete editor.M.channels_enabled : (editor.M.channels_enabled = Object.keys(C.channels)); markDirty(); rerenderView(); },
  chsel: el => {
    const set = new Set(editor.M.channels_enabled || []); el.checked ? set.add(el.dataset.ch) : set.delete(el.dataset.ch);
    editor.M.channels_enabled = [...set]; markDirty();
  },
};
let lastTpl = null;

document.addEventListener("click", e => {
  const el = e.target.closest("[data-act]");
  if (!el || ["SELECT", "INPUT"].includes(el.tagName) && !["checkbox", "radio"].includes(el.type)) return;
  const fn = ACT[el.dataset.act];
  if (fn) { if (el.tagName === "BUTTON" || el.tagName === "A") e.preventDefault(); fn(el, e); }
});
document.addEventListener("change", e => {
  const el = e.target;
  if (el.dataset.act === "qchannel") { ui.qChannel = el.value; render(); }
  else if (el.dataset.act === "level") { ui.level = el.value; render(); }
  else if (el.dataset.act === "copyfrom") ACT.copyfrom(el);
  else if (el.dataset.act === "steptype") {
    const i = +el.dataset.i, old = editor.M.steps[i];
    editor.M.steps[i] = { ...clone(STEP_DEFAULT[el.value]), ...(old.name && old.name !== STEP_LABEL[old.type] ? { name: old.name } : {}) };
    markDirty(); rerenderView();
  } else if (el.dataset.act === "secretfile" && el.files[0]) {
    el.files[0].text().then(t => post("/api/google/client_secret", { json: t })).then(async () => { toast("OAuth client saved"); await loadConfig(); rerenderView(); }).catch(() => {});
  } else onBind(e);
});
document.addEventListener("input", e => {
  if (e.target.dataset.act === "qsearch") { ui.qSearch = e.target.value; const pos = e.target.selectionStart; render().then(() => { const s = $('[data-act="qsearch"]'); s.focus(); s.setSelectionRange(pos, pos); }); return; }
  onBind(e);
});
document.addEventListener("focusin", e => { if (e.target.matches("[data-tpl]")) lastTpl = e.target; });
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && drawerItem && !$("dialog[open]")) return closeDrawer();  // Esc in the player closes only the player
});

function onBind(e) {
  if (!editor) return;
  const el = e.target;
  if (el.dataset.bind) { setP(editor.M, el.dataset.bind, parseVal(el)); markDirty(); schedulePreview(); }
  else if (el.closest("[data-kv]")) { const box = el.closest("[data-kv]"); setP(editor.M, box.dataset.kv, readKv(box)); markDirty(); schedulePreview(); }
}

async function afterSave() { await loadConfig(); await refresh(); renderSidebar(); }
async function saveEditor() {
  const e = editor;
  const yaml = e.mode === "yaml" ? $("#yaml").value : null;
  try {
    if (e.kind === "channel") {
      const body = yaml != null ? { yaml } : { data: cleanup(e.M) };
      if (body.data?.metadata?.counter && !body.data.metadata.counter.name) delete body.data.metadata.counter;
      const r = await post(e.isNew ? "/api/channels/create" : `/api/channels/${e.id}/save`, body, { quiet: true });
      e.dirty = false; e.errors = null; await afterSave(); toast(e.isNew ? "Channel created" : "Saved");
      const id = e.isNew ? r.id : e.id; editor = null;
      if (e.isNew) go(`#/channel/${id}/connection`); else render().then(() => { if (editor) editor.mode = e.mode; rerenderView(); });
    } else if (e.kind === "workflow") {
      if (yaml != null) return;
      const data = cleanup(e.M);
      await post("/api/workflows/save", { data, original_id: e.isNew ? null : e.id }, { quiet: true });
      e.dirty = false; await afterSave(); toast("Workflow saved"); editor = null; go("#/workflows");
    } else if (e.kind === "settings") {
      if (yaml != null) await post("/api/config/raw", { yaml }, { quiet: true });
      else {
        const data = {}; SETTINGS_KEYS.forEach(k => { const v = cleanup({ v: e.M[k] }).v; data[k] = v === undefined ? null : v; });
        if (Array.isArray(e.M.channels_enabled)) data.channels_enabled = e.M.channels_enabled;
        await post("/api/settings/save", { data }, { quiet: true });
      }
      e.dirty = false; await afterSave(); toast("Settings saved"); const m = e.mode; editor = null;
      await render(); editor.mode = m; rerenderView();
    }
  } catch (err) {
    e.errors = err.errors || [err.message]; toast("Couldn't save, see the details at the top", true); rerenderView(); window.scrollTo(0, 0);
  }
}

/* ----------------------------------------------------------------- poll */
async function tick() {
  if (!(await refresh())) return;
  renderSidebar();
  const [p, a, b] = route();
  const isEditor = p === "settings" || p === "channels" || (p === "workflows" && a) || (p === "channel" && b === "settings");
  const typing = document.activeElement && $("#view").contains(document.activeElement) && ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName);
  const watching = p === "clips" && $$("#view video").some(v => !v.paused);  // don't restart a playing clip
  if (!isEditor && !typing && !watching && !(p === "channel" && b === "connection" && $("#playlists table"))) {
    const y = window.scrollY, rows = Object.fromEntries($$("[data-scroll]").map(el => [el.dataset.scroll, el.scrollLeft]));
    await render({ tick: true });
    window.scrollTo(0, y);
    $$("[data-scroll]").forEach(el => { el.scrollLeft = rows[el.dataset.scroll] || 0; });
  }
  if (drawerItem && !$(".drawer")?.contains(document.activeElement)) renderDrawer();
}
render();
setInterval(tick, 5000);
