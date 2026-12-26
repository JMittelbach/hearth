/* Kopernikus web UI: shared state and helpers. Runs in the browser (served by kopernikusd)
   and inside the VS Code extension's webview (window.KOPERNIKUS_CONFIG set there).
   Every script adds to the window.Kopernikus namespace; app.js starts everything. */
(function () {
  "use strict";
  const H = (window.Kopernikus = window.Kopernikus || {});

  // ---------------------------------------------------------------- config
  const params = new URLSearchParams(location.search);
  const CFG = Object.assign({ api: "", embed: params.get("embed"), workspace: params.get("workspace"),
    theme: params.get("theme") }, window.KOPERNIKUS_CONFIG || {});
  const VS = CFG.embed === "vscode";
  const vscode = VS && typeof acquireVsCodeApi === "function" ? acquireVsCodeApi() : null;
  Object.assign(H, { CFG, VS, vscode, MD: window.KopernikusMD });

  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
  H.$ = $; H.$$ = $$;

  H.store = {
    get(k) {
      if (vscode) return (vscode.getState() || {})[k];
      try { return JSON.parse(localStorage.getItem("kopernikus:" + k)); } catch { return null; }
    },
    set(k, v) {
      if (vscode) { vscode.setState(Object.assign({}, vscode.getState() || {}, { [k]: v })); return; }
      try { localStorage.setItem("kopernikus:" + k, JSON.stringify(v)); } catch { /* private mode */ }
    },
  };

  // ---------------------------------------------------------------- state
  H.S = {
    config: null, engine: null, online: true, home: null,
    sessions: [], agents: [], runs: [], projects: [], project: null,
    view: "chat", panel: "chats",
    sid: null, session: null, items: [], byId: new Map(), queue: [], run: { state: "idle" }, es: null,
    nodes: new Map(), expanded: new Set(), stick: true,
    agentId: null,
  };

  // ---------------------------------------------------------------- tiny event bus
  const listeners = {};
  H.on = (name, fn) => { (listeners[name] = listeners[name] || []).push(fn); };
  H.emit = (name, ...args) => { for (const fn of listeners[name] || []) { try { fn(...args); } catch (e) { console.error(e); } } };

  // ---------------------------------------------------------------- icons
  const ICONS = {
    plus: '<path d="M12 5v14M5 12h14"/>',
    mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
    sidebar: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M9.5 4v16"/>',
    menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
    "chevron-up": '<path d="m18 15-6-6-6 6"/>',
    "chevron-down": '<path d="m6 9 6 6 6-6"/>',
    "chevron-right": '<path d="m9 18 6-6-6-6"/>',
    "arrow-up": '<path d="M12 19V5M5.5 11.5 12 5l6.5 6.5"/>',
    "arrow-down": '<path d="M12 5v14M18.5 12.5 12 19l-6.5-6.5"/>',
    "arrow-left": '<path d="M19 12H5M11.5 5.5 5 12l6.5 6.5"/>',
    image: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><circle cx="9" cy="10" r="1.6"/><path d="m20.5 16-4.8-4.8L6 19.5"/>',
    eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
    zap: '<path d="M13 3 5 13.5h6L10.5 21 19 10.5h-6z"/>',
    "corner": '<path d="M9 10 4 15l5 5"/><path d="M20 4v7a4 4 0 0 1-4 4H4"/>',
    stop: '<rect x="7" y="7" width="10" height="10" rx="2"/>',
    folder: '<path d="M3 7.5A2.5 2.5 0 0 1 5.5 5H9l2 2.2h7.5A2.5 2.5 0 0 1 21 9.7v7.8a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5z"/>',
    "folder-open": '<path d="M3 17.5V7.5A2.5 2.5 0 0 1 5.5 5H9l2 2.2h6.5A2.5 2.5 0 0 1 20 9.7V11"/><path d="M3.5 19.5 6.3 12a2 2 0 0 1 1.9-1.3H21l-3 8a2 2 0 0 1-1.9 1.3H5.4a2 2 0 0 1-1.9-1.5z"/>',
    file: '<path d="M14 3H7.5A2.5 2.5 0 0 0 5 5.5v13A2.5 2.5 0 0 0 7.5 21h9a2.5 2.5 0 0 0 2.5-2.5V8z"/><path d="M14 3v5h5"/>',
    files: '<path d="M15 3H9.5A2.5 2.5 0 0 0 7 5.5v10A2.5 2.5 0 0 0 9.5 18h7a2.5 2.5 0 0 0 2.5-2.5V7z"/><path d="M15 3v4h4"/><path d="M4 8v10.5A2.5 2.5 0 0 0 6.5 21H14"/>',
    "folder-plus": '<path d="M3 7.5A2.5 2.5 0 0 1 5.5 5H9l2 2.2h7.5A2.5 2.5 0 0 1 21 9.7v7.8a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5z"/><path d="M12 10.8v5.4M9.3 13.5h5.4"/>',
    collapse: '<rect x="7.5" y="7.5" width="12.5" height="12.5" rx="2"/><path d="M4 15.5V6a2 2 0 0 1 2-2h9.5M10.8 13.75h5.9"/>',
    more: '<path d="M6 12h.01M12 12h.01M18 12h.01" stroke-width="2.6"/>',
    "file-plus": '<path d="M14 3H7.5A2.5 2.5 0 0 0 5 5.5v13A2.5 2.5 0 0 0 7.5 21h9a2.5 2.5 0 0 0 2.5-2.5V8z"/><path d="M14 3v5h5M12 11.5v6M9 14.5h6"/>',
    search: '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>',
    pencil: '<path d="M16.5 3.5a2.4 2.4 0 0 1 3.4 3.4L8 18.8 3.5 20.5 5.2 16z"/>',
    terminal: '<path d="m5 16.5 5-4.5-5-4.5M12.5 18h6.5"/>',
    check: '<path d="M20 6.5 9.5 17 4 11.5"/>',
    x: '<path d="M18 6 6 18M6 6l12 12"/>',
    trash: '<path d="M4 7h16M9.5 7V4.5h5V7M18 7l-.8 12.2a2 2 0 0 1-2 1.8H8.8a2 2 0 0 1-2-1.8L6 7"/>',
    tool: '<path d="M14.5 6.2a4.2 4.2 0 0 0-5.6 5.3L3.5 17a1.8 1.8 0 0 0 2.5 2.5l5.5-5.4a4.2 4.2 0 0 0 5.3-5.6l-2.6 2.6-2.3-.5-.5-2.3z"/>',
    spark: '<path d="M12 3.5 13.8 9 19.5 11l-5.7 1.9L12 18.5l-1.8-5.6L4.5 11l5.7-2z"/>',
    up: '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5V20"/>',
    alert: '<circle cx="12" cy="12" r="9"/><path d="M12 7.5v5M12 16.2v.3"/>',
    shield: '<path d="M12 3 5 6v5.5c0 4.3 3 7.9 7 9.5 4-1.6 7-5.2 7-9.5V6z"/>',
    cpu: '<rect x="6" y="6" width="12" height="12" rx="2.5"/><path d="M9.5 2.5v3.5M14.5 2.5v3.5M9.5 18v3.5M14.5 18v3.5M2.5 9.5H6M2.5 14.5H6M18 9.5h3.5M18 14.5h3.5"/>',
    flask: '<path d="M9 3h6"/><path d="M10 3v6.2L4.9 18.3A1.8 1.8 0 0 0 6.5 21h11a1.8 1.8 0 0 0 1.6-2.7L14 9.2V3"/><path d="M7.2 15h9.6"/>',
    chat: '<path d="M20 12.5a7.5 7.5 0 0 1-11 6.6L4 20l1-4.4A7.5 7.5 0 1 1 20 12.5z"/>',
    bot: '<rect x="4.5" y="8" width="15" height="11" rx="3"/><path d="M12 8V4.5M9 13h.01M15 13h.01M9.5 16.5h5"/><circle cx="12" cy="4" r="1"/>',
    branch: '<circle cx="6.5" cy="5.5" r="2"/><circle cx="6.5" cy="18.5" r="2"/><circle cx="17.5" cy="7.5" r="2"/><path d="M6.5 7.5v9M17.5 9.5a6 6 0 0 1-6 6h-3"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
    play: '<path d="M7 5.5v13a1 1 0 0 0 1.5.9l10.4-6.5a1 1 0 0 0 0-1.8L8.5 4.6A1 1 0 0 0 7 5.5z"/>',
    refresh: '<path d="M20 11a8 8 0 0 0-14.6-4.5L4 8M4 4v4h4M4 13a8 8 0 0 0 14.6 4.5L20 16m0 4v-4h-4"/>',
    clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    queue: '<path d="M4 6h11M4 12h11M4 18h7M18 15v6M15 18h6"/>',
    send: '<path d="M4.5 12 20 4.5 15.5 20l-3.5-6.5z"/><path d="m12 13.5 8-9"/>',
    external: '<path d="M14 4h6v6M20 4l-9 9M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10"/>',
    finder: '<rect x="3.5" y="4" width="17" height="16" rx="3"/><path d="M12 4c-1.5 3-1.7 8.5-.5 16M8 9v1.5M16 9v1.5M8 15.5c2.5 1.8 5.5 1.8 8 0"/>',
    "at": '<circle cx="12" cy="12" r="3.5"/><path d="M15.5 12v1.5a2.5 2.5 0 0 0 5 0V12A8.5 8.5 0 1 0 17 18.8"/>',
    commit: '<circle cx="12" cy="12" r="3.5"/><path d="M3 12h5.5M15.5 12H21"/>',
    download: '<path d="M12 4v11M7 10.5l5 5 5-5M5 19.5h14"/>',
    upload: '<path d="M12 15V4M7 8.5l5-5 5 5M5 19.5h14"/>',
    moon: '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5M12 7.8v.2"/>',
    compress: '<path d="M4 9h16M4 15h16M12 3v4M9.5 5 12 7.5 14.5 5M12 21v-4M9.5 19l2.5-2.5 2.5 2.5"/>',
    maximize: '<path d="M14.5 4H20v5.5M9.5 20H4v-5.5M20 4l-6.5 6.5M4 20l6.5-6.5"/>',
    minimize: '<path d="M4.5 14H10v5.5M19.5 10H14V4.5M10 14l-6.5 6.5M14 10l6.5-6.5"/>',
    copy: '<rect x="8.5" y="8.5" width="11.5" height="11.5" rx="2.5"/><path d="M15.5 8.5V6A2.5 2.5 0 0 0 13 3.5H6A2.5 2.5 0 0 0 3.5 6v7A2.5 2.5 0 0 0 6 15.5h2.5"/>',
  };
  /** Trusted markup made by this file (icons). h() inserts it as HTML; everything else is text. */
  class Raw {
    constructor(html) { this.html = html; }
    toString() { return this.html; }
  }
  H.icon = (name, cls = "") => new Raw(`<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg>`);
  H.Raw = Raw;
  H.hydrateIcons = (root = document) => {
    root.querySelectorAll("[data-icon]").forEach((el) => {
      el.insertAdjacentHTML("afterbegin", H.icon(el.dataset.icon).html);
      el.removeAttribute("data-icon");
    });
  };

  // ---------------------------------------------------------------- DOM builder
  H.h = function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "html") el.innerHTML = String(v);
      else if (k === "style" && typeof v === "object") {
        for (const [sk, sv] of Object.entries(v)) {
          if (sk.startsWith("--")) el.style.setProperty(sk, sv); else el.style[sk] = sv;
        }
      }
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (k === "value") el.value = v;
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const c of kids.flat(Infinity)) {
      if (c == null || c === false) continue;
      if (c instanceof Raw) el.insertAdjacentHTML("beforeend", c.html);
      else el.append(c.nodeType ? c : document.createTextNode(String(c)));
    }
    return el;
  };
  const h = H.h;

  // ---------------------------------------------------------------- formatting
  H.num = (n) => Number(n || 0).toLocaleString("en-US");
  H.fmtBytes = (b) => {
    b = Number(b || 0);
    if (b === 0) return "0 KB";
    if (b < 1000) return `${b} bytes`;
    const [v, unit] = b < 1e6 ? [b / 1e3, "KB"] : b < 1e9 ? [b / 1e6, "MB"] : [b / 1e9, "GB"];
    return `${v.toLocaleString("en-US", { maximumFractionDigits: v < 10 ? 1 : 0 })} ${unit}`;
  };
  H.secs = (s) => Number(s || 0).toLocaleString("en-US", { maximumFractionDigits: 1, minimumFractionDigits: s < 10 ? 1 : 0 });
  H.kTok = (n) => (n >= 1000 ? (n / 1000).toLocaleString("en-US", { maximumFractionDigits: 1 }) + "k" : String(n || 0));
  H.base = (p) => (p || "").replace(/\/+$/, "").split("/").pop() || p;
  H.dir = (p) => { const i = (p || "").lastIndexOf("/"); return i > 0 ? p.slice(0, i) : ""; };
  H.shortModel = (m) => (m || "").replace(/^mlx-community\//, "");
  H.tildify = (p) => (H.S.home && p && p.startsWith(H.S.home) ? "~" + p.slice(H.S.home.length) : p);
  /** 14:32 for today, "Mon 14:32" this week, "Dec 3, 14:32" before. */
  H.clock = (t) => {
    if (!t) return "";
    const d = new Date(t * 1000), now = new Date();
    const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    if (d.toDateString() === now.toDateString()) return time;
    if (now - d < 6 * 864e5) return d.toLocaleDateString("en-US", { weekday: "short" }) + " " + time;
    return d.toLocaleDateString("en-US", { month: "short", day: "numeric" }) + ", " + time;
  };
  H.duration = (s) => {
    s = Math.max(0, Math.round(s || 0));
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60), r = s % 60;
    if (m < 60) return r ? `${m}m ${r}s` : `${m}m`;
    return `${Math.floor(m / 60)}h ${m % 60}m`;
  };
  H.ago = (ts) => {
    if (!ts) return "";
    const s = Date.now() / 1000 - ts;
    if (s < 45) return "now";
    if (s < 3600) return `${Math.round(s / 60)}m`;
    if (s < 86400) return `${Math.round(s / 3600)}h`;
    if (s < 86400 * 7) return `${Math.round(s / 86400)}d`;
    return new Date(ts * 1000).toLocaleDateString("en-US", { month: "short", day: "numeric" });
  };
  H.when = (ts) => {
    if (!ts) return "";
    const d = new Date(ts * 1000), now = new Date();
    const time = d.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hour12: false });
    const days = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) -
      new Date(now.getFullYear(), now.getMonth(), now.getDate())) / 86400000);
    if (days === 0) return `today ${time}`;
    if (days === 1) return `tomorrow ${time}`;
    if (days === -1) return `yesterday ${time}`;
    return d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" }) + " " + time;
  };
  H.plural = (n, word, many) => `${n} ${n === 1 ? word : many || word + "s"}`;
  // Shortcut labels are written with Mac symbols; elsewhere they read Ctrl+, Alt+, Shift+.
  H.mac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || "");
  H.keys = (s) => (H.mac ? s : String(s).replace(/[⌘⌃]/g, "Ctrl+").replace(/⌥/g, "Alt+").replace(/⇧/g, "Shift+"));
  H.revealLabel = H.mac ? "Reveal in Finder" : "Show in folder";

  // ---------------------------------------------------------------- API
  // Inside VS Code the extension passes a per-install token: the service only answers
  // webviews that know it, so other extensions' webviews cannot drive it.
  H.auth = CFG.token ? { "X-Kopernikus-Token": CFG.token } : {};
  H.withToken = (url) => CFG.token ? url + (url.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(CFG.token) : url;
  H.api = async function api(method, path, body) {
    const r = await fetch(CFG.api + path, {
      method, headers: Object.assign(body ? { "Content-Type": "application/json" } : {}, H.auth),
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) {
      const err = new Error(data.error || `${r.status} ${r.statusText}`);
      err.status = r.status;
      err.data = data;
      throw err;
    }
    return data;
  };
  H.q = (obj) => "?" + new URLSearchParams(Object.entries(obj).filter(([, v]) => v != null && v !== "")).toString();

  // ---------------------------------------------------------------- toasts, layer, dialogs
  H.toast = function toast(msg, kind = "") {
    const el = h("div", { class: "toast " + kind, role: "status" }, msg);
    $("#toasts").append(el);
    setTimeout(() => el.classList.add("out"), kind === "error" ? 5600 : 2600);
    setTimeout(() => el.remove(), kind === "error" ? 6000 : 3000);
  };
  let activeModal = null;
  H.closeLayer = () => {
    if (activeModal) { const m = activeModal; activeModal = null; m.dispose(); }
    $("#layer").textContent = "";
  };
  H.layerOpen = () => !!$("#layer").firstChild;

  /** Popover anchored to an element. items: [{label, sub, icon, onclick, checked, danger}] or DOM nodes. */
  H.popover = function popover(anchor, content, { align = "left", above = false, width } = {}) {
    if ($("#layer .popover") && $("#layer .popover").dataset.anchor === anchor.id && anchor.id) { H.closeLayer(); return null; }
    H.closeLayer();
    const pop = h("div", { class: "popover", role: "menu" });
    if (anchor.id) pop.dataset.anchor = anchor.id;
    if (width) pop.style.width = width + "px";
    for (const c of [].concat(content)) pop.append(c);
    $("#layer").append(pop);
    const r = anchor.getBoundingClientRect();
    const pw = pop.offsetWidth, ph = pop.offsetHeight;
    let left = align === "right" ? r.right - pw : r.left;
    left = Math.max(8, Math.min(left, innerWidth - pw - 8));
    let top = above ? r.top - ph - 6 : r.bottom + 6;
    if (!above && top + ph > innerHeight - 8) top = r.top - ph - 6;
    if (top < 8) top = 8;
    pop.style.left = left + "px";
    pop.style.top = top + "px";
    return pop;
  };
  H.popItem = ({ label, sub, icon, onclick, checked, danger, disabled }) =>
    h("button", { class: "pop-item" + (danger ? " danger" : ""), type: "button", disabled,
      onclick: (e) => { H.closeLayer(); onclick && onclick(e); } },
    icon ? h("span", { class: "pi-icon", html: H.icon(icon) }) : null,
    h("span", { class: "pi-main" }, h("span", { class: "pi-name" }, label), sub ? h("span", { class: "pi-sub" }, sub) : null),
    checked ? h("span", { class: "check", html: H.icon("check") }) : null);

  document.addEventListener("mousedown", (e) => {
    const pop = $("#layer .popover");
    if (pop && !pop.contains(e.target) && !(pop.dataset.anchor && e.target.closest("#" + pop.dataset.anchor))) H.closeLayer();
  });

  /** Modal dialog. Returns {el, close}. */
  H.modal = function modal({ title, text, body, actions = [], wide = false, onclose, focus }) {
    H.closeLayer();
    let closed = false;
    const finish = () => {
      closed = true;
      document.removeEventListener("keydown", onKey, true);
      if (activeModal === handle) activeModal = null;
    };
    // Replaced by another dialog or popover: clean up, report "cancelled".
    const handle = { dispose: () => { if (!closed) { finish(); onclose && onclose(null); } } };
    const close = (val) => {
      if (closed) return;
      finish();
      $("#layer").textContent = "";
      onclose && onclose(val);
    };
    const onKey = (e) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(null); }
    };
    document.addEventListener("keydown", onKey, true);
    const foot = actions.length ? h("div", { class: "modal-foot" }, actions.map((a) =>
      h("button", { class: "btn " + (a.kind || ""), type: a.submit ? "submit" : "button",
        onclick: a.submit ? null : () => (a.onclick ? a.onclick(close) : close(a.value)) }, a.label))) : null;
    const form = h("form", { class: "modal" + (wide ? " wide" : ""), role: "dialog", "aria-modal": "true",
      onsubmit: (e) => { e.preventDefault(); const s = actions.find((a) => a.submit); s && (s.onclick ? s.onclick(close) : close(s.value)); } },
    h("div", { class: "modal-head" }, h("h3", {}, title), text ? h("p", {}, text) : null),
    body ? h("div", { class: "modal-body" }, body) : null, foot);
    const scrim = h("div", { class: "scrim", onmousedown: (e) => { if (e.target === scrim) close(null); } }, form);
    $("#layer").append(scrim);
    activeModal = handle;
    // focus: a selector of what gets the focus first (by default the first field).
    setTimeout(() => { const f = form.querySelector(focus || "input, textarea, select, button.primary"); f && f.focus(); }, 30);
    return { el: form, close };
  };

  /** Confirmation dialog (window.confirm does not work in VS Code webviews). */
  H.confirm = (title, text, { ok = "OK", danger = false } = {}) => new Promise((resolve) => {
    H.modal({ title, text, onclose: (v) => resolve(v === true), actions: [
      { label: "Cancel", kind: "ghost", value: false },
      { label: ok, kind: danger ? "danger" : "primary", value: true, submit: true },
    ] });
  });

  // ---------------------------------------------------------------- theme
  H.applyTheme = function applyTheme() {
    const pref = (H.S.config && H.S.config.theme) || "dark";
    let dark;
    if (VS) dark = (CFG.theme || "dark") === "dark";
    else if (pref === "system") dark = matchMedia("(prefers-color-scheme: dark)").matches;
    else dark = pref !== "light";
    document.documentElement.classList.toggle("dark", dark);
    document.documentElement.classList.toggle("light", !dark);
    document.documentElement.dataset.accent = (H.S.config && H.S.config.accent) || "violet";
    const meta = $('meta[name="theme-color"]');
    if (meta) meta.content = dark ? "#121314" : "#ffffff";
  };
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => H.applyTheme());
})();
