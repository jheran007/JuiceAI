// Juice.lab desktop UI. Plain JS, no build step. Talks to the bundled Python server.
"use strict";

const TAURI = window.__TAURI__;
const $ = (id) => document.getElementById(id);

const state = {
  base: "", token: "",
  chats: [], chat: null, models: null,
  provider: localStorage.getItem("provider") || "claude",
  picks: JSON.parse(localStorage.getItem("picks") || "{}"),
  ws: null, running: false, query: "",
};

// ---------- helpers ----------------------------------------------------------------------

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "html") el.innerHTML = v; // only ever given escaped/sanitised markup
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null) el.append(kid.nodeType ? kid : document.createTextNode(kid));
  return el;
}

async function api(path, opts = {}) {
  const res = await fetch(state.base + path, {
    ...opts,
    headers: { "content-type": "application/json", "x-juice-token": state.token, ...(opts.headers || {}) },
    body: opts.body && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body,
  });
  if (!res.ok) throw new Error(`${res.status} ${(await res.text()).slice(0, 300)}`);
  return res.json();
}

function openExternal(url) {
  if (!/^https?:\/\//i.test(url)) return;
  if (TAURI?.opener?.openUrl) TAURI.opener.openUrl(url);
  else window.open(url, "_blank", "noopener");
}

function when(iso) {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(now) - day(d)) / 86400000);
  if (diff === 0) return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (diff === 1) return "Yesterday";
  if (diff < 7) return d.toLocaleDateString([], { weekday: "short" });
  return d.toLocaleDateString([], { month: "short", day: "numeric" });
}

const plural = (n, w) => (n ? `${n} ${w}${n > 1 ? "s" : ""}` : "");

// Small, safe Markdown: text is escaped first, then a few patterns become tags.
function md(src) {
  const blocks = [];
  let s = esc(src).replace(/```([\w+-]*)\n?([\s\S]*?)```/g, (_, lang, code) => {
    blocks.push(`<pre><code>${code.replace(/\n$/, "")}</code></pre>`);
    return `\u0000${blocks.length - 1}\u0000`;
  });
  const inline = (t) => t
    .replace(/`([^`\n]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" data-ext>$1</a>')
    .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" data-ext>$2</a>');
  const out = [];
  for (const para of s.split(/\n{2,}/)) {
    const p = para.trim();
    if (!p) continue;
    if (/^\u0000\d+\u0000$/.test(p)) { out.push(p); continue; }
    const lines = p.split("\n");
    if (lines.every((l) => /^\s*([-*]|\d+\.)\s+/.test(l))) {
      const ordered = /^\s*\d+\./.test(lines[0]);
      const items = lines.map((l) => `<li>${inline(l.replace(/^\s*([-*]|\d+\.)\s+/, ""))}</li>`).join("");
      out.push(ordered ? `<ol>${items}</ol>` : `<ul>${items}</ul>`);
    } else if (/^#{1,3}\s/.test(p) && lines.length === 1) {
      out.push(`<h3>${inline(p.replace(/^#+\s*/, ""))}</h3>`);
    } else {
      out.push(`<p>${lines.map(inline).join("<br>")}</p>`);
    }
  }
  return out.join("").replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[+i]);
}

// ---------- models -----------------------------------------------------------------------

const CLAUDE_FULL = { "claude-opus-5-5": "claude:opus", "claude-sonnet-5-5": "claude:sonnet", "claude-haiku-5-5": "claude:haiku", "claude-fable-5-2": "claude:fable" };
const normModel = (id) => { const [k, ...rest] = String(id || "").split(":"); const m = rest.join(":"); return k === "claude" ? (CLAUDE_FULL[m] || (m ? `claude:${m}` : "claude:opus")) : id; };

function modelName(id) {
  id = normModel(id);
  const all = [...(state.models?.claude || []), ...(state.models?.local || [])];
  return all.find((m) => m.id === id)?.name || id.replace(/^local:/, "");
}

function currentModel() {
  const list = state.models?.[state.provider] || [];
  const pick = state.picks[state.provider];
  if (list.some((m) => m.id === pick)) return pick;
  if (pick && state.provider === "local" && !state.models?.local?.length) return pick;
  return list[0]?.id || (state.provider === "claude" ? "claude:opus" : "");
}

function savePrefs() {
  localStorage.setItem("provider", state.provider);
  localStorage.setItem("picks", JSON.stringify(state.picks));
}

async function loadModels() {
  // On macOS the first read of the keychain shows a system prompt; until it's answered
  // the server waits, so tell the user where to look instead of hanging silently.
  const hint = setTimeout(() => {
    $("model-name").textContent = "Waiting for keychain…";
    setStatus("", "Allow Juice in the keychain prompt");
  }, 4000);
  try { state.models = await api("/api/models"); } catch (e) { state.models = { claude: [], local: [], local_error: String(e) }; }
  finally {
    clearTimeout(hint);
    if (/keychain/i.test($("status").textContent)) setStatus("ok", "Connected");
  }
  if (!localStorage.getItem("provider") && state.models.default) {
    const d = normModel(state.models.default);
    state.provider = d.startsWith("local:") ? "local" : "claude";
    state.picks[state.provider] = d;
  }
  renderModelBar();
}

function setModel(id, { persist = true } = {}) {
  id = normModel(id);
  state.provider = id.startsWith("local:") ? "local" : "claude";
  state.picks[state.provider] = id;
  savePrefs();
  renderModelBar();
  if (persist && state.chat && !state.running && normModel(state.chat.model) !== id) {
    api(`/api/chats/${state.chat.id}`, { method: "PATCH", body: { model: id } })
      .then((c) => { state.chat.model = c.model; renderHeader(); }).catch(() => {});
  }
}

function renderModelBar() {
  $("seg-claude").classList.toggle("on", state.provider === "claude");
  $("seg-local").classList.toggle("on", state.provider === "local");
  const id = currentModel();
  $("model-name").textContent = id ? modelName(id) : "No local models found";
  $("model-dot").classList.toggle("local", state.provider === "local");
  if (!state.chat) renderHeader();
  renderMenu();
}

function renderMenu() {
  const menu = $("model-menu");
  const isLocal = state.provider === "local";
  const list = state.models?.[state.provider] || [];
  const cur = currentModel();
  menu.replaceChildren(
    h("span", { class: "menu-label" }, isLocal ? "Local models" : "Claude models"),
    ...list.map((m) => h("button", { class: "opt", role: "option", type: "button", "aria-selected": String(m.id === cur), onclick: () => { setModel(m.id); toggleMenu(false); } },
      h("span", { class: "check" }, m.id === cur ? "✓" : ""),
      h("span", { class: "txt" }, h("span", { class: "name" }, m.name), h("span", { class: "note" }, m.note)))),
    isLocal && state.models?.local_error
      ? h("span", { class: "foot err" }, `Can't reach ${state.models.local_url}. Check the URL in Settings. (${state.models.local_error})`)
      : h("span", { class: "foot" }, isLocal ? `From ${state.models?.local_url || "your local server"}` : "Uses your Anthropic API key"),
  );
}

function toggleMenu(open) {
  const menu = $("model-menu");
  open = open ?? menu.hidden;
  menu.hidden = !open;
  $("model-btn").setAttribute("aria-expanded", String(open));
  if (open) { if (state.provider === "local") loadModels(); menu.querySelector(".opt")?.focus(); }
}

// ---------- chats ------------------------------------------------------------------------

async function loadChats() {
  try {
    state.chats = await api(`/api/chats?q=${encodeURIComponent(state.query)}`);
  } catch { state.chats = []; }
  renderChatList();
}

function renderChatList() {
  const list = $("chat-list");
  if (!state.chats.length) {
    list.replaceChildren(h("div", { class: "none" }, state.query ? "No chats match." : "No chats yet. Start one below."));
    return;
  }
  list.replaceChildren(...state.chats.map((c) => {
    const n = c.counts || {};
    const counts = [plural(n.prs, "PR"), plural(n.artifacts, "artifact"), plural(n.files, "file"), plural(n.links, "link")].filter(Boolean).join(" · ") || modelName(c.model);
    return h("button", { class: `chatrow${state.chat?.id === c.id ? " on" : ""}`, type: "button", onclick: () => openChat(c.id), "aria-current": state.chat?.id === c.id ? "true" : null },
      h("span", { class: "row1" }, h("span", { class: "t" }, c.title), h("span", { class: "time" }, when(c.last_at))),
      h("span", { class: "sub" }, counts));
  }));
}

async function openChat(id) {
  if (state.running) return;
  try { state.chat = await api(`/api/chats/${id}`); } catch (e) { return showError(String(e)); }
  setModel(state.chat.model, { persist: false });
  renderChat();
  renderChatList();
  $("input").focus();
}

function newChat() {
  if (state.running) return;
  state.chat = null;
  renderChat();
  renderChatList();
  $("input").focus();
}

// ---------- conversation -----------------------------------------------------------------

function renderHeader() {
  const c = state.chat;
  $("chat-title").textContent = c ? c.title : "New chat";
  const total = c ? Object.values(c.resources || {}).reduce((a, l) => a + l.length, 0) : 0;
  $("chat-sub").textContent = c ? [modelName(c.model), total ? plural(total, "item") : ""].filter(Boolean).join(" · ") : modelName(currentModel());
}

function toolNode(t) {
  const args = t.arguments && Object.keys(t.arguments).length
    ? Object.values(t.arguments).map((v) => (typeof v === "string" ? v : JSON.stringify(v))).join(" ") : "";
  return h("div", { class: `tool${t.error ? " err" : ""}`, title: JSON.stringify(t.arguments || {}) },
    h("span", { class: "ps" }, "PS>"), h("span", { class: "cmd" }, `${t.name}${args ? "  " + args : ""}`));
}

function msgNode(m) {
  if (m.role === "user") return h("div", { class: "msg user" }, m.text);
  if (m.role === "tool") return toolNode(m);
  if (m.role === "error") return h("div", { class: "msg err" }, m.text);
  return h("div", { class: "msg bot", html: md(m.text) });
}

const IDEAS = [
  "List the files in my Documents folder and tell me what stands out.",
  "Find a README in my workspace and summarise it.",
  "Explain how to deploy a hub VNet with Bicep, with a sample module.",
  "Write a PowerShell script that checks free disk space on all drives.",
];

function renderChat() {
  renderHeader();
  renderInspector();
  const box = $("messages");
  const msgs = state.chat?.messages || [];
  if (!msgs.length && !state.running) {
    box.replaceChildren(h("div", { class: "empty" },
      h("h1", {}, "Juice", h("span", {}, ".lab")),
      h("p", {}, "Ask the agent to do something in the lab. It can read files in your workspace and fetch web pages. Pick Claude or a local model at the top."),
      h("div", { class: "ideas" }, IDEAS.map((t) => h("button", { type: "button", onclick: () => { $("input").value = t; autosize(); $("input").focus(); } }, t)))));
    return;
  }
  box.replaceChildren(...msgs.map(msgNode));
  scrollDown();
}

function scrollDown() { const b = $("messages"); b.scrollTop = b.scrollHeight; }

function addLive(node) {
  const box = $("messages");
  if (box.querySelector(".empty")) box.replaceChildren();
  box.querySelector(".working")?.remove();
  box.append(node);
  if (state.running) box.append(h("div", { class: "working", "aria-label": "Working" }, h("i"), h("i"), h("i")));
  scrollDown();
}

function showError(text) { addLive(h("div", { class: "msg err" }, text)); }

function setRunning(on) {
  state.running = on;
  $("send").disabled = on;
  $("input").placeholder = on ? "Working…" : "Ask the agent to do something in the lab";
  if (!on) $("messages").querySelector(".working")?.remove();
}

async function send(text) {
  text = text.trim();
  if (!text || state.running) return;
  const model = currentModel();
  if (!model) return showError("No local model available. Check the local server URL in Settings, or switch to Claude.");
  if (!state.chat) {
    try { state.chat = await api("/api/chats", { method: "POST", body: { model } }); }
    catch (e) { return showError(`Couldn't start a chat: ${e}`); }
  }
  const chatId = state.chat.id;
  setRunning(true);
  addLive(msgNode({ role: "user", text }));
  $("input").value = ""; autosize();

  const wsBase = state.base.replace(/^http/, "ws");
  const ws = new WebSocket(`${wsBase}/api/chats/${chatId}/ws?token=${encodeURIComponent(state.token)}`);
  state.ws = ws;
  let finished = false;
  ws.onopen = () => ws.send(JSON.stringify({ type: "send", text, model }));
  ws.onmessage = (ev) => {
    const e = JSON.parse(ev.data);
    if (e.type === "text" && e.text) addLive(msgNode({ role: "assistant", text: e.text }));
    else if (e.type === "tool") addLive(toolNode(e));
    else if (e.type === "tool_done" && e.error) $("messages").querySelector(".tool:last-of-type")?.classList.add("err");
    else if (e.type === "error") { finished = true; setRunning(false); showError(friendly(e.message)); ws.close(); refreshChat(chatId); }
    else if (e.type === "done") {
      finished = true;
      setRunning(false);
      if (state.chat?.id === chatId) { state.chat = e.chat; renderHeader(); renderInspector(); }
      addLive(h("div", { class: "meta" }, `${modelName(e.chat.model)} · ${e.steps} step${e.steps > 1 ? "s" : ""} · ${e.input_tokens + e.output_tokens} tokens${e.stop === "step_limit" ? " · stopped at step limit" : ""}`));
      ws.close();
      loadChats();
    }
  };
  ws.onclose = () => { if (!finished) { setRunning(false); showError("Lost the connection to the agent."); } };
  loadChats();
}

async function refreshChat(id) {
  try { const c = await api(`/api/chats/${id}`); if (state.chat?.id === id) { state.chat = c; renderHeader(); renderInspector(); } } catch {}
  loadChats();
}

function friendly(msg) {
  if (/AuthenticationError|api_key|x-api-key|401/i.test(msg) && /anthropic|claude/i.test(msg + currentModel()))
    return `Claude needs an API key. Add it in Settings (gear icon, top right).\n\n${msg}`;
  if (/APIConnectionError|ConnectError|Connection refused/i.test(msg))
    return `Couldn't reach the model server. If this is a local model, check the URL in Settings.\n\n${msg}`;
  if (/NotFoundError|404/.test(msg) && currentModel().startsWith("local:"))
    return `The local server answered 404. The URL in Settings probably needs to end in /v1.\n\n${msg}`;
  return msg;
}

// ---------- inspector --------------------------------------------------------------------

const ICON_FILE = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/></svg>';

function renderInspector() {
  const r = state.chat?.resources || {};
  const total = Object.values(r).reduce((a, l) => a + l.length, 0);
  $("insp-count").textContent = plural(total, "item") || "0 items";
  const body = $("insp-body");
  if (!total) {
    body.replaceChildren(h("p", { class: "insp-empty" }, "Nothing yet. Pull requests, artifacts, files and links this chat works with will collect here."));
    return;
  }
  const secs = [];
  const sec = (title, ...kids) => h("section", { class: "sec" }, h("h2", {}, title), ...kids);
  const link = (ref) => (/^https?:/.test(ref) ? { href: ref, onclick: (e) => { e.preventDefault(); openExternal(ref); } } : {});
  if (r.pr?.length) secs.push(sec("Pull requests", r.pr.map((p) => h("a", { class: "res-card", ...link(p.ref) },
    h("span", { class: "title" }, p.title), h("span", { class: "sub" }, p.ref.replace(/^https:\/\/github\.com\//, "").replace(/\/pull\/.*/, "")),
    p.status ? h("span", { class: `pill ${/merged/i.test(p.status) ? "purple" : /fail/i.test(p.status) ? "orange" : "blue"}` }, p.status) : null))));
  if (r.artifact?.length) secs.push(sec("Artifacts", r.artifact.map((a) => h("a", { class: "res-card", ...link(a.ref) },
    h("span", { class: "title" }, a.title), h("span", { class: "sub" }, `${a.status || "Artifact"} · ${when(a.updated_at)}`)))));
  if (r.file?.length) secs.push(sec("Files", h("div", { class: "files" }, r.file.map((f) => h("div", { class: "res-row", title: f.ref },
    h("span", { html: ICON_FILE }), h("span", { class: "fname" }, f.title), h("span", { class: "status" }, f.status || ""))))));
  if (r.link?.length) secs.push(sec("Links", r.link.map((l) => {
    let domain = l.ref; try { domain = new URL(l.ref).hostname; } catch {}
    return h("a", { class: "res-link", ...link(l.ref) }, h("span", { class: "lt" }, l.title), h("span", { class: "ld" }, domain));
  })));
  body.replaceChildren(...secs);
}

// ---------- settings ---------------------------------------------------------------------

async function openSettings() {
  let cfg;
  try { cfg = await api("/api/config"); } catch (e) { return showError(`Couldn't load settings: ${e}`); }
  const s = cfg.settings;
  $("set-local-url").value = s.openai_compat_base_url.source === "default" ? "" : s.openai_compat_base_url.value;
  $("set-local-url").placeholder = s.openai_compat_base_url.source === "default" ? s.openai_compat_base_url.value : "";
  $("set-local-src").textContent = s.openai_compat_base_url.source === "env"
    ? "Currently overridden by the JUICE_OPENAI_COMPAT_BASE_URL environment variable." : "";
  $("set-workspace").value = s.workspace.source === "config" ? s.workspace.value : "";
  for (const [id, key] of [["key-anthropic", "anthropic"], ["key-local", "openai_compat"]]) {
    $(id).textContent = cfg.secrets[key] ? "· saved" : "· not set";
    $(id).classList.toggle("set", cfg.secrets[key]);
  }
  $("set-anthropic").value = ""; $("set-local-key").value = "";
  $("set-datadir").textContent = `Data folder: ${cfg.data_dir}`;
  $("settings").showModal();
}

async function saveSettings() {
  try {
    await api("/api/config", { method: "PUT", body: { openai_compat_base_url: $("set-local-url").value.trim() || null, workspace: $("set-workspace").value.trim() || null } });
    if ($("set-anthropic").value.trim()) await api("/api/secrets/anthropic", { method: "PUT", body: { value: $("set-anthropic").value } });
    if ($("set-local-key").value.trim()) await api("/api/secrets/openai_compat", { method: "PUT", body: { value: $("set-local-key").value } });
  } catch (e) { showError(`Couldn't save settings: ${e}`); }
  $("set-anthropic").value = ""; $("set-local-key").value = "";
  loadModels();
}

// ---------- startup ----------------------------------------------------------------------

function autosize() { const t = $("input"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 200) + "px"; }

function setStatus(kind, text) {
  $("status").replaceChildren(h("span", { class: `status-dot ${kind}` }), text);
}

async function connect() {
  if (TAURI?.core?.invoke) {
    const info = await TAURI.core.invoke("server_info");
    state.base = info.url; state.token = info.token;
  } else {
    const p = new URLSearchParams(location.search);
    state.base = p.get("api") || "http://127.0.0.1:8765";
    state.token = p.get("token") || "";
  }
  // The bundled server takes a few seconds to unpack on first launch.
  for (let i = 0; i < 120; i++) {
    try {
      const r = await fetch(state.base + "/api/health");
      if (r.ok) { const j = await r.json(); setStatus("ok", `Connected · v${j.version}`); return true; }
    } catch {}
    setStatus("", i < 5 ? "Starting the agent…" : "Still starting…");
    await new Promise((r) => setTimeout(r, 500));
  }
  setStatus("bad", "Agent didn't start");
  showError("The Juice agent didn't start. Quit and reopen the app. If it keeps happening, run `juice serve` in a terminal to see the error.");
  return false;
}

function wire() {
  const ua = navigator.userAgent;
  document.documentElement.classList.add(TAURI ? (/Mac/.test(ua) ? "mac" : "native") : "browser");
  $("seg-claude").onclick = () => setModel(state.picks.claude || "claude:opus");
  $("seg-local").onclick = () => { state.provider = "local"; savePrefs(); renderModelBar(); const id = currentModel(); if (id) setModel(id); loadModels(); };
  $("model-btn").onclick = (e) => { e.stopPropagation(); toggleMenu(); };
  document.addEventListener("click", (e) => { if (!$("model-menu").contains(e.target)) toggleMenu(false); });
  $("new-btn").onclick = newChat;
  $("settings-btn").onclick = openSettings;
  $("settings").addEventListener("close", () => { if ($("settings").returnValue === "save") saveSettings(); });
  $("composer").onsubmit = (e) => { e.preventDefault(); send($("input").value); };
  $("input").addEventListener("input", autosize);
  $("input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send($("input").value); }
  });
  let t;
  $("search").addEventListener("input", (e) => { clearTimeout(t); t = setTimeout(() => { state.query = e.target.value; loadChats(); }, 150); });
  $("messages").addEventListener("click", (e) => {
    const a = e.target.closest("a[data-ext]");
    if (a) { e.preventDefault(); openExternal(a.getAttribute("href")); }
  });
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "n") { e.preventDefault(); newChat(); }
    if ((e.metaKey || e.ctrlKey) && e.key === ",") { e.preventDefault(); openSettings(); }
    if (e.key === "Escape") toggleMenu(false);
  });
}

(async function main() {
  wire();
  renderModelBar();
  renderChat();
  if (!(await connect())) return;
  await Promise.all([loadModels(), loadChats()]);
  if (state.chats[0]) await openChat(state.chats[0].id);
  else renderChat();
})();
