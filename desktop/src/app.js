// Juice.lab: a terminal launcher. Plain JS, no build step.
// Sessions run in real terminals on the Rust side; this file draws the sidebar and xterm.js.
"use strict";

const TAURI = window.__TAURI__;
const $ = (id) => document.getElementById(id);

const state = {
  sessions: [],            // SessionMeta[] newest first
  live: new Set(),         // ids with a running terminal
  current: null,           // selected session id
  terms: new Map(),        // id -> { term, fit, el, live, keep }
  settings: { presets: [], start_folder: "~", font_size: 13 },
  query: "",
};

// ---------- helpers ----------------------------------------------------------------------

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null) el.append(kid.nodeType ? kid : document.createTextNode(kid));
  return el;
}

const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const prs = (s) => s.resources.filter((r) => r.kind === "pr");
const arts = (s) => s.resources.filter((r) => r.kind === "artifact");
const glyph = (p) => (!p.command ? ">_" : p.name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase());
const active = (s) => s.resumed_at || s.started_at;
const isClaude = (s) => /^(\S*\/)?claude(\s|$)/.test(s.command || "");
const bytes = (x) => (x instanceof Uint8Array ? x : new Uint8Array(x));

function when(ms) {
  const d = new Date(ms), now = new Date();
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(now) - day(d)) / 86400000);
  if (diff === 0) return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (diff === 1) return "Yesterday";
  if (diff < 7) return d.toLocaleDateString([], { weekday: "short" });
  return d.toLocaleDateString([], { month: "short", day: "numeric" });
}

function group(ms) {
  const diff = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(ms).setHours(0, 0, 0, 0)) / 86400000);
  return diff <= 0 ? "Today" : diff === 1 ? "Yesterday" : diff < 7 ? "This week" : "Earlier";
}

function openUrl(url) {
  if (!/^https?:\/\//i.test(url)) return;
  if (TAURI) TAURI.core.invoke("open_link", { url }).catch((e) => console.error("open_link", e));
  else window.open(url, "_blank", "noopener");
}

// Badge click: open the only link, or show a small list to pick from.
function openResources(anchor, list) {
  closePop();
  if (list.length === 1) return openUrl(list[0].url);
  const r = anchor.getBoundingClientRect();
  const pop = h("div", { class: "menu pop", role: "menu", id: "pop", style: `left:${Math.round(r.left)}px;top:${Math.round(r.bottom + 6)}px` },
    h("span", { class: "menu-label" }, list[0].kind === "pr" ? "Pull requests" : "Artifacts"),
    list.map((x) => h("button", { class: "opt", type: "button", role: "menuitem", title: x.url, onclick: () => { closePop(); openUrl(x.url); } },
      h("span", { class: "txt" }, h("span", { class: "name" }, x.kind === "pr" ? x.title : x.title.replace(/^Artifact /, "")), h("span", { class: "cmd" }, x.url.replace(/^https:\/\//, ""))))));
  document.body.append(pop);
  pop.querySelector(".opt")?.focus();
}
function closePop() { $("pop")?.remove(); }

// ---------- backend (Tauri, or a small fake for UI work in a browser) ----------------------

const be = TAURI ? {
  invoke: (cmd, args) => TAURI.core.invoke(cmd, args),
  start(args, onData) {
    const ch = new TAURI.core.Channel();
    ch.onmessage = (m) => onData(bytes(m));
    return TAURI.core.invoke("start_session", { ...args, onData: ch });
  },
  listen: (ev, fn) => TAURI.event.listen(ev, (e) => fn(e.payload)),
} : fakeBackend();

// ---------- sidebar ----------------------------------------------------------------------

async function refresh() {
  const r = await be.invoke("list_sessions");
  state.sessions = r.sessions.sort((a, b) => active(b) - active(a));
  state.live = new Set(r.live);
  renderList();
}

function upsert(meta) {
  const i = state.sessions.findIndex((s) => s.id === meta.id);
  if (i >= 0) state.sessions[i] = meta; else state.sessions.unshift(meta);
  state.sessions.sort((a, b) => active(b) - active(a));
  renderList();
  if (meta.id === state.current) renderHeader();
}

function renderList() {
  const q = state.query.toLowerCase();
  const list = state.sessions.filter((s) => !q || `${s.title} ${s.command} ${s.cwd} ${s.resources.map((r) => r.title).join(" ")}`.toLowerCase().includes(q));
  const box = $("list");
  const totalPr = state.sessions.reduce((a, s) => a + prs(s).length, 0);
  const totalArt = state.sessions.reduce((a, s) => a + arts(s).length, 0);
  $("totals").textContent = state.sessions.length
    ? `${plural(state.sessions.length, "session")} · ${plural(totalPr, "PR")} · ${plural(totalArt, "artifact")}`
    : "No sessions yet";
  if (!list.length) {
    box.replaceChildren(h("div", { class: "none" }, q ? "No sessions match." : "Your sessions will show here, with the PRs and artifacts each one produced."));
    return;
  }
  const out = [];
  let last = "";
  for (const s of list) {
    const g = state.live.has(s.id) ? "Running" : group(active(s));
    if (g !== last) { out.push(h("div", { class: "group" }, g)); last = g; }
    const p = prs(s).length, a = arts(s).length;
    const badge = (list, cls, word) => h("button", {
      class: `badge${cls}`, type: "button", title: list.length === 1 ? `Open ${list[0].url}` : `Show ${plural(list.length, word)}`,
      onclick: (e) => { e.stopPropagation(); openResources(e.currentTarget, list); },
    }, plural(list.length, word));
    out.push(h("div", { class: `row${s.id === state.current ? " on" : ""}` },
      h("button", {
        class: "row-main", type: "button", "aria-current": s.id === state.current ? "true" : null, title: "Double-click to rename",
        onclick: () => select(s.id),
        ondblclick: (e) => startRename(e.currentTarget, s),
      }, h("span", { class: "r1" }, h("span", { class: "t" }, s.title), h("span", { class: "time" }, when(active(s))))),
      h("span", { class: "r2", onclick: () => select(s.id) },
        state.live.has(s.id) ? h("span", { class: "live", title: "Running" }) : null,
        p ? badge(prs(s), "", "PR") : null,
        a ? badge(arts(s), " art", "artifact") : null,
        !p && !a ? h("span", { class: "cmdline" }, s.cwd.replace(/^\/Users\/[^/]+|^\/home\/[^/]+/, "~")) : null,
        !state.live.has(s.id) ? h("button", { class: "resume", type: "button", title: "Resume this session", "aria-label": `Resume ${s.title}`,
          onclick: (e) => { e.stopPropagation(); resume(s); } }, "↻ Resume") : null)));
  }
  box.replaceChildren(...out);
}

function startRename(row, s) {
  const t = row.querySelector(".t");
  if (!t) return;
  const input = h("input", { class: "rename", value: s.title, "aria-label": "Session name" });
  t.replaceWith(input);
  input.focus(); input.select();
  let finished = false;
  const done = async (save) => {
    if (finished) return;
    finished = true;
    const v = input.value.trim();
    if (save && v && v !== s.title) await be.invoke("rename_session", { id: s.id, title: v });
    await refresh();
    if (s.id === state.current) renderHeader();
  };
  input.onkeydown = (e) => { e.stopPropagation(); if (e.key === "Enter") done(true); if (e.key === "Escape") done(false); };
  input.onclick = (e) => e.stopPropagation();
  input.onblur = () => done(true);
}

// ---------- terminals --------------------------------------------------------------------

const THEME = {
  background: "#0d1117", foreground: "#e6edf3", cursor: "#6cb6ff", cursorAccent: "#0d1117",
  selectionBackground: "rgba(56,139,253,0.35)",
  black: "#484f58", red: "#ff7b72", green: "#3fb950", yellow: "#d29922", blue: "#58a6ff", magenta: "#bc8cff", cyan: "#39c5cf", white: "#b1bac4",
  brightBlack: "#6e7681", brightRed: "#ffa198", brightGreen: "#56d364", brightYellow: "#e3b341", brightBlue: "#79c0ff", brightMagenta: "#d2a8ff", brightCyan: "#56d4dd", brightWhite: "#ffffff",
};

function makeTerm({ readOnly = false } = {}) {
  const el = h("div", { class: "term" });
  $("terms").append(el);
  const term = new Terminal({
    fontFamily: '"SF Mono", Menlo, "Cascadia Code", Consolas, "DejaVu Sans Mono", monospace',
    fontSize: state.settings.font_size || 13,
    lineHeight: 1.15, cursorBlink: !readOnly, disableStdin: readOnly, scrollback: 10000,
    allowProposedApi: true, macOptionIsMeta: true, theme: THEME,
  });
  const fit = new FitAddon.FitAddon();
  term.loadAddon(fit);
  term.loadAddon(new WebLinksAddon.WebLinksAddon((_e, url) => openUrl(url)));
  try { term.loadAddon(new Unicode11Addon.Unicode11Addon()); term.unicode.activeVersion = "11"; } catch {}
  term.open(el);
  fit.fit();
  return { term, fit, el, live: false, keep: false };
}

function showTerm(id) {
  for (const [tid, t] of state.terms) t.el.hidden = tid !== id;
  const t = id && state.terms.get(id);
  $("welcome").hidden = !!t;
  $("terms").hidden = !t;
  if (t) requestAnimationFrame(() => { t.fit.fit(); if (t.live) t.term.focus(); });
}

async function launch(preset, cwd, resumeId) {
  $("welcome").hidden = true; $("terms").hidden = false;
  for (const [, o] of state.terms) o.el.hidden = true;
  let saved = null;
  if (resumeId) {
    // Replace the read-only view with a live terminal that starts with the saved output.
    const old = state.terms.get(resumeId);
    if (old) { old.term.dispose(); old.el.remove(); state.terms.delete(resumeId); }
    try { saved = bytes(await be.invoke("session_log", { id: resumeId })); } catch {}
  }
  const t = makeTerm();
  if (saved) t.term.write(saved);
  let id = null;
  const pending = [];
  let meta;
  try {
    meta = await be.start({ name: preset.name, command: preset.command, cwd: cwd || null, resume: resumeId || null, cols: t.term.cols, rows: t.term.rows },
      (b) => (id ? t.term.write(b) : pending.push(b)));
  } catch (e) {
    t.term.write(`\r\n\x1b[31mCouldn't start ${preset.name}: ${e}\x1b[0m\r\n`);
    return;
  }
  id = meta.id;
  if (resumeId) t.term.write("\r\n\x1b[2m--- resumed ---\x1b[0m\r\n\x1b[?25h");
  pending.forEach((b) => t.term.write(b));
  t.live = true;
  state.terms.set(id, t);
  t.term.onData((data) => be.invoke("write_session", { id, data }).catch(() => {}));
  t.term.onResize(({ cols, rows }) => be.invoke("resize_session", { id, cols, rows }).catch(() => {}));
  state.live.add(id);
  upsert(meta);
  await select(id);
}

const resume = (s) => launch({ name: s.preset, command: s.command }, s.cwd, s.id);

async function select(id) {
  // Drop read-only views of past sessions we're leaving; keep running terminals alive.
  for (const [tid, t] of state.terms) {
    if (tid !== id && !t.live && !t.keep) { t.term.dispose(); t.el.remove(); state.terms.delete(tid); }
  }
  state.current = id;
  if (!state.terms.has(id)) {
    const t = makeTerm({ readOnly: true });
    state.terms.set(id, t);
    try { t.term.write(bytes(await be.invoke("session_log", { id }))); } catch {}
  }
  showTerm(id);
  renderHeader();
  renderList();
}

function onEnded(id) {
  state.live.delete(id);
  const t = state.terms.get(id);
  if (t) { t.live = false; t.keep = true; t.term.options.cursorBlink = false; t.term.write("\r\n\x1b[2m[session ended]\x1b[0m\r\n\x1b[?25l"); }
  renderList();
  if (id === state.current) renderHeader();
}

function renderHeader() {
  const s = state.sessions.find((x) => x.id === state.current);
  if (!s) {
    $("title").textContent = "Juice.lab";
    $("sub").textContent = "Start a session to open a terminal";
    $("links").hidden = true; $("ended").hidden = true;
    return;
  }
  const running = state.live.has(s.id);
  $("title").textContent = s.title;
  $("sub").textContent = `${s.cwd} · ${running ? "running" : s.exit_code != null ? `exited ${s.exit_code}` : "ended"} · ${new Date(s.started_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}`;

  const links = $("links");
  if (s.resources.length) {
    links.hidden = false;
    links.replaceChildren(h("span", { class: "lbl" }, "In this session"),
      ...[...prs(s), ...arts(s)].map((r) => h("a", {
        class: `chip${r.kind === "artifact" ? " art" : ""}`, href: r.url, title: r.url,
        onclick: (e) => { e.preventDefault(); openUrl(r.url); },
      }, h("span", { class: "k" }, r.kind === "pr" ? "PR" : "Artifact"), r.kind === "pr" ? r.title : r.title.replace(/^Artifact /, ""))));
  } else links.hidden = true;

  const ended = $("ended");
  if (running) { ended.hidden = true; return; }
  ended.hidden = false;
  ended.replaceChildren(
    h("span", { class: "grow" }, isClaude(s)
      ? "This session has ended. Resume picks up the same Claude Code conversation."
      : "This session has ended. Resume reopens it here and runs its command again."),
    h("button", { class: "btn primary", type: "button", onclick: () => resume(s) }, "Resume"),
    h("button", { class: "btn", type: "button", title: "Start a fresh session with the same launcher and folder", onclick: () => launch({ name: s.preset, command: s.command }, s.cwd) }, "New session here"),
    h("button", { class: "btn danger", type: "button", onclick: () => remove(s.id) }, "Delete"));
}

async function remove(id) {
  try { await be.invoke("delete_session", { id }); } catch (e) { return; }
  const t = state.terms.get(id);
  if (t) { t.term.dispose(); t.el.remove(); state.terms.delete(id); }
  state.current = null;
  await refresh();
  const next = state.sessions[0];
  if (next) await select(next.id); else { showTerm(null); renderHeader(); }
}

// ---------- launcher + welcome -----------------------------------------------------------

function renderLauncher() {
  const p = state.settings.presets;
  $("launch-label").textContent = p[0] ? p[0].name : "Shell";
  $("launch-menu").replaceChildren(
    h("span", { class: "menu-label" }, "New session"),
    ...p.map((x) => h("button", { class: "opt", type: "button", role: "menuitem", onclick: () => { toggleMenu(false); launch(x); } },
      h("span", { class: "glyph" }, glyph(x)),
      h("span", { class: "txt" }, h("span", { class: "name" }, x.name), h("span", { class: "cmd" }, x.command || "login shell")))),
    h("span", { class: "foot" }, `Opens in ${state.settings.start_folder || "~"}. Edit launchers in Settings.`));
  $("welcome").replaceChildren(
    h("h1", {}, "Juice", h("span", {}, ".lab")),
    h("p", {}, "Open a terminal and run your agents. Each session is saved on the left with the pull requests and artifacts it produced."),
    h("div", { class: "cards" }, p.map((x) => h("button", { class: "card", type: "button", onclick: () => launch(x) },
      h("span", { class: "glyph" }, glyph(x)),
      h("span", { class: "txt" }, h("span", { class: "name" }, x.name), h("span", { class: "cmd" }, x.command || "login shell"))))));
}

function toggleMenu(open) {
  const m = $("launch-menu");
  open = open ?? m.hidden;
  m.hidden = !open;
  $("launch-more").setAttribute("aria-expanded", String(open));
  if (open) m.querySelector(".opt")?.focus();
}

// ---------- settings ---------------------------------------------------------------------

function presetRow(p = { name: "", command: "" }) {
  const row = h("div", { class: "preset" },
    h("input", { value: p.name, placeholder: "Name", "aria-label": "Launcher name" }),
    h("input", { value: p.command, placeholder: "Command (empty = shell)", "aria-label": "Command", spellcheck: "false" }),
    h("button", { type: "button", "aria-label": "Remove launcher", onclick: () => row.remove() }, "×"));
  return row;
}

function openSettings() {
  $("presets").replaceChildren(...state.settings.presets.map(presetRow));
  $("set-folder").value = state.settings.start_folder;
  $("set-font").value = state.settings.font_size;
  $("settings").showModal();
}

async function saveSettings() {
  const presets = [...$("presets").children]
    .map((r) => ({ name: r.children[0].value.trim(), command: r.children[1].value.trim() }))
    .filter((p) => p.name);
  const font = Math.min(24, Math.max(9, parseInt($("set-font").value, 10) || 13));
  state.settings = await be.invoke("save_settings", { settings: { presets, start_folder: $("set-folder").value.trim() || "~", font_size: font } });
  for (const [, t] of state.terms) { t.term.options.fontSize = font; t.fit.fit(); }
  renderLauncher();
}

// ---------- startup ----------------------------------------------------------------------

function wire() {
  document.documentElement.classList.add(TAURI ? (/Mac/.test(navigator.userAgent) ? "mac" : "native") : "browser");
  $("launch-main").onclick = () => launch(state.settings.presets[0] || { name: "Shell", command: "" });
  $("launch-more").onclick = (e) => { e.stopPropagation(); toggleMenu(); };
  document.addEventListener("click", (e) => {
    if (!$("launch-menu").contains(e.target)) toggleMenu(false);
    if (!e.target.closest?.("#pop, .badge")) closePop();
  });
  $("list").addEventListener("scroll", closePop);
  $("settings-btn").onclick = openSettings;
  $("add-preset").onclick = () => $("presets").append(presetRow());
  $("settings").addEventListener("close", () => { if ($("settings").returnValue === "save") saveSettings(); });
  $("search").addEventListener("input", (e) => { state.query = e.target.value; renderList(); });
  document.addEventListener("keydown", (e) => {
    const mod = e.metaKey || e.ctrlKey;
    if (mod && !e.shiftKey && e.key.toLowerCase() === "t") { e.preventDefault(); $("launch-main").click(); }
    if (mod && e.key === ",") { e.preventDefault(); openSettings(); }
    if (e.key === "Escape") { toggleMenu(false); closePop(); }
  }, true);
  new ResizeObserver(() => { const t = state.terms.get(state.current); if (t && !t.el.hidden) t.fit.fit(); }).observe($("terms"));
  be.listen("session-updated", upsert);
  be.listen("session-ended", onEnded);
}

(async function main() {
  wire();
  state.settings = await be.invoke("get_settings");
  renderLauncher();
  await refresh();
  if (state.sessions[0]) await select(state.sessions[0].id);
  else { showTerm(null); renderHeader(); }
})();

// ---------- browser-only fake backend (for working on the UI without Tauri) ----------------

function fakeBackend() {
  const enc = new TextEncoder();
  const listeners = {};
  const now = Date.now();
  const res = (kind, url, title) => ({ kind, url, title });
  const sessions = [
    { id: "a1", title: "Desktop app PR", preset: "Claude Code", command: "claude", cwd: "/Users/juice/Documents/JuiceAI", started_at: now - 3600e3, ended_at: now - 3000e3, exit_code: 0,
      resources: [res("pr", "https://github.com/jheran007/JuiceAI/pull/5", "jheran007/JuiceAI#5"), res("artifact", "https://claude.ai/artifact/Cww5jd3eTQAz6PGXPLfJU3", "Artifact Cww5jd3eTQ")] },
    { id: "b2", title: "Bicep hub VNet", preset: "Claude Code", command: "claude", cwd: "/Users/juice/Documents/azure-lab-infra", started_at: now - 26 * 3600e3, ended_at: now - 25 * 3600e3, exit_code: 0,
      resources: [res("pr", "https://github.com/jheran007/azure-lab-infra/pull/12", "jheran007/azure-lab-infra#12"), res("pr", "https://github.com/jheran007/azure-lab-infra/pull/13", "jheran007/azure-lab-infra#13")] },
    { id: "c3", title: "Ollama · ollama list", preset: "Ollama", command: "ollama list", cwd: "/Users/juice", started_at: now - 3 * 86400e3, ended_at: now - 3 * 86400e3, exit_code: 0, resources: [] },
  ];
  const logs = { a1: "\x1b[38;5;173m✻\x1b[0m \x1b[1mWelcome to Claude Code!\x1b[0m\r\n\r\n> open a PR for the desktop app\r\n\r\n\x1b[32m●\x1b[0m Opened https://github.com/jheran007/JuiceAI/pull/5\r\n" };
  let settings = { presets: [{ name: "Claude Code", command: "claude" }, { name: "Shell", command: "" }, { name: "Ollama", command: "ollama list" }, { name: "Hermes", command: "hermes" }, { name: "Juice agent", command: "juice --help" }], start_folder: "~", font_size: 13 };
  const live = new Set();
  const streams = {};
  return {
    async invoke(cmd, a = {}) {
      switch (cmd) {
        case "list_sessions": return { sessions: [...sessions].sort((x, y) => y.started_at - x.started_at), live: [...live] };
        case "get_settings": return settings;
        case "save_settings": settings = a.settings; return settings;
        case "session_log": return enc.encode(logs[a.id] || "");
        case "rename_session": sessions.find((s) => s.id === a.id).title = a.title; return null;
        case "delete_session": sessions.splice(sessions.findIndex((s) => s.id === a.id), 1); return null;
        case "write_session": streams[a.id]?.(enc.encode(a.data === "\r" ? "\r\n" : a.data)); return null;
        default: return null;
      }
    },
    async start(a, onData) {
      if (a.resume) {
        const m = sessions.find((s) => s.id === a.resume);
        m.ended_at = null; m.exit_code = null; m.resumed_at = Date.now(); live.add(m.id); streams[m.id] = onData;
        setTimeout(() => onData(enc.encode(`juice@mbp ~ % ${m.command === "claude" ? "claude --resume 3f2c…" : m.command}\r\n`)), 30);
        return { ...m };
      }
      const id = Math.random().toString(16).slice(2, 14);
      const meta = { id, title: a.command ? `${a.name} · ${a.command}` : a.name, preset: a.name, command: a.command, cwd: a.cwd || "/Users/juice", started_at: Date.now(), ended_at: null, exit_code: null, resources: [] };
      sessions.push(meta); live.add(id); streams[id] = onData;
      setTimeout(() => onData(enc.encode(`juice@mbp ~ % ${a.command}\r\n`)), 30);
      if (a.command === "claude") setTimeout(() => {
        onData(enc.encode("\x1b[38;5;173m✻\x1b[0m \x1b[1mWelcome to Claude Code!\x1b[0m\r\n\r\n  /help for help, /status for your current setup\r\n\r\n\x1b[2m>\x1b[0m Fix the NAS backup script and open a PR\r\n\r\n\x1b[32m●\x1b[0m Read(Backup-Nas.ps1)\r\n\x1b[32m●\x1b[0m Update(Backup-Nas.ps1)  +18 −6\r\n\x1b[32m●\x1b[0m Opened https://github.com/jheran007/homelab-scripts/pull/42\r\n\r\n\x1b[2m>\x1b[0m "));
        meta.resources.push(res("pr", "https://github.com/jheran007/homelab-scripts/pull/42", "jheran007/homelab-scripts#42"));
        listeners["session-updated"]?.({ ...meta, resources: [...meta.resources] });
      }, 120);
      return meta;
    },
    listen(ev, fn) { listeners[ev] = fn; },
  };
}
