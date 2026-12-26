/* Kopernikus web UI: start-up, navigation between views and panels, status polling,
   keyboard shortcuts and the VS Code bridge. Loaded last. */
(function () {
  "use strict";
  const H = window.Kopernikus;
  const { $, $$, S, api, toast, CFG, VS, vscode } = H;
  const NARROW = matchMedia("(max-width: 820px)");
  const WIDE = matchMedia("(min-width: 1180px)");

  H.closeDrawer = () => $("#app").classList.remove("drawer");

  // ---------------------------------------------------------------- views and panels
  H.setView = function setView(view, focus) {
    S.view = view;
    $$(".view").forEach((v) => v.classList.toggle("active", v.dataset.view === view));
    if (view === "settings") { S.settingsFocus = focus || null; H.renderSettings(); }
    if (view === "agents") { H.renderAgentsView(); H.refreshAgents(); }
    if (view === "history") { H.renderHistory(); H.refreshSessions().then(() => S.view === "history" && H.renderHistory()).catch(() => {}); }
    if (view !== "chat" && H.preview.current && !WIDE.matches) H.preview.close();
    updateActivity();
    updateHash();
    if (view === "chat") setTimeout(() => !VS && document.activeElement === document.body && $("#input").focus(), 0);
  };

  function sideVisible() {
    return NARROW.matches ? $("#app").classList.contains("drawer") : !$("#app").classList.contains("no-side");
  }

  H.showPanel = function showPanel(panel, project) {
    if (VS) return;
    if (project) H.setProject(project);
    S.panel = panel;
    H.store.set("panel", panel);
    if (NARROW.matches) $("#app").classList.add("drawer");
    else { $("#app").classList.remove("no-side"); H.store.set("side", true); }
    renderPanel();
    updateActivity();
  };

  function renderPanel() {
    $$(".panel").forEach((p) => p.classList.toggle("active", p.dataset.panel === S.panel));
    if (S.panel === "files") (S.tree && S.tree.root === S.project ? H.renderFiles() : H.refreshFiles());
    else if (S.panel === "git") H.refreshGit();
    else if (S.panel === "agents") { H.renderAgentsPanel(); H.refreshAgents(); }
    else H.renderChats();
  }

  function toggleSide() {
    if (NARROW.matches) { $("#app").classList.toggle("drawer"); return; }
    const hide = !$("#app").classList.contains("no-side");
    $("#app").classList.toggle("no-side", hide);
    H.store.set("side", !hide);
    updateActivity();
  }

  function onActivity(panel) {
    if (panel === S.panel && sideVisible() && (panel !== "agents" || S.view === "agents")) { toggleSide(); return; }
    H.showPanel(panel);
    if (panel === "agents") H.setView("agents");
    else if (S.view === "settings" || (panel === "chats" && S.view === "agents")) H.setView("chat");
  }

  function updateActivity() {
    const visible = sideVisible();
    $$(".ab-item[data-panel]").forEach((b) => b.classList.toggle("active", visible && b.dataset.panel === S.panel));
    $("#ab-settings").classList.toggle("active", S.view === "settings");
  }

  function updateHash() {
    if (VS) return;
    const want = S.view === "agents" ? "#agents" : S.view === "settings" ? "#settings" : S.sid ? "#s=" + S.sid : "";
    if ((location.hash || "") !== want) history.replaceState(null, "", want || location.pathname + location.search);
  }

  function route() {
    const hash = location.hash;
    if (hash === "#agents") { H.setView("agents"); return; }
    if (hash === "#settings") { H.setView("settings"); return; }
    const m = /#s=(\w+)/.exec(hash);
    const sid = m ? m[1] : null;
    H.setView("chat");
    if (sid !== S.sid || !S.es) H.openSession(sid && S.sessions.some((s) => s.id === sid) ? sid : null);
  }

  // ---------------------------------------------------------------- status
  let offlineTimer = 0;
  H.pollStatus = async function pollStatus() {
    try {
      const s = await api("GET", "/api/status");
      const first = !S.engine;
      const wasDownloading = S.engine && S.engine.state === "downloading";
      S.engine = s.engine; S.version = s.version; S.system = s.system; S.sandbox = s.sandbox;
      S.memory = s.memory; if (H.renderMemory) H.renderMemory();
      if (!S.online) { S.online = true; location.reload(); return; }
      if (H.onDownloads) H.onDownloads(s.downloads);
      if (s.engine.local === false && H.loadModels && !H.modelsData()) H.loadModels();
      H.renderModelChip();
      if (H.refreshLoading) H.refreshLoading();
      if (first || wasDownloading || s.engine.state === "downloading" || s.engine.local === false) H.renderWelcome();
    } catch {
      if (S.online) { S.online = false; H.renderModelChip(); H.renderWelcome(); }
    }
  };

  let refreshing = null;
  function refreshSoon() {
    if (refreshing) return;
    refreshing = setTimeout(async () => {
      refreshing = null;
      try {
        await H.refreshSessions();
        if (S.sessions.some((s) => !S.projects.some((p) => p.path === s.workspace))) { await H.refreshProjects(); H.renderChats(); }
      } catch { /* offline */ }
    }, 150);
  }

  // ---------------------------------------------------------------- events between modules
  H.on("sessions-changed", refreshSoon);
  H.on("session-open", (sid) => {
    H.renderChats();
    H.renderAgentsPanel();
    updateHash();
    if (!sid) H.renderHeader();
  });
  H.on("session-meta", (meta) => {
    const s = S.sessions.find((x) => x.id === meta.id);
    if (s && s.title !== meta.title) { s.title = meta.title; H.renderChats(); }
    if (!VS && meta.workspace && meta.workspace !== S.project && S.projects.some((p) => p.path === meta.workspace)) H.setProject(meta.workspace);
  });
  H.on("project-changed", () => {
    if (S.panel === "files") H.refreshFiles();
    if (S.panel === "git") H.refreshGit(); else H.refreshGit();
    H.renderChats();
    H.renderHeader();
    if (!S.sid) H.renderWelcome();
  });
  let touched = 0;
  H.on("workspace-touched", () => {
    clearTimeout(touched);
    touched = setTimeout(() => {
      if (S.panel === "files" && sideVisible()) H.refreshFiles({ fresh: true });
      H.refreshGit();
    }, 600);
  });

  // ---------------------------------------------------------------- side panel width
  function bindSash() {
    const sash = $("#sash");
    const w = H.store.get("side-w");
    if (w) document.documentElement.style.setProperty("--side-w", w + "px");
    sash.addEventListener("mousedown", (e) => {
      e.preventDefault();
      const start = e.clientX;
      const startW = $("#sidepanel").getBoundingClientRect().width;
      document.body.classList.add("resizing");
      const move = (ev) => {
        const nw = Math.max(200, Math.min(520, startW + ev.clientX - start));
        document.documentElement.style.setProperty("--side-w", nw + "px");
      };
      const up = () => {
        document.body.classList.remove("resizing");
        window.removeEventListener("mousemove", move);
        window.removeEventListener("mouseup", up);
        H.store.set("side-w", Math.round($("#sidepanel").getBoundingClientRect().width));
      };
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", up);
    });
    sash.addEventListener("dblclick", () => { document.documentElement.style.removeProperty("--side-w"); H.store.set("side-w", null); });
  }

  // ---------------------------------------------------------------- wiring
  function bind() {
    $$(".ab-item[data-panel]").forEach((b) => b.addEventListener("click", () => onActivity(b.dataset.panel)));
    $("#ab-settings").addEventListener("click", () => H.setView(S.view === "settings" ? "chat" : "settings"));
    $("#ab-terminal").addEventListener("click", () => H.terminal.toggle());
    $(".ab-logo").addEventListener("click", () => { H.setView("chat"); });
    $("#toggle-side").addEventListener("click", toggleSide);
    $("#model-chip").addEventListener("click", H.openModelMenu);
    $("#embed-back").addEventListener("click", () => H.setView("history"));
    $("#embed-chats").addEventListener("click", () => H.setView(S.view === "history" ? "chat" : "history"));
    $("#embed-new").addEventListener("click", () => H.newChat());
    $("#embed-agents").addEventListener("click", () => H.setView(S.view === "agents" ? "chat" : "agents"));
    $("#embed-settings").addEventListener("click", () => H.setView(S.view === "settings" ? "chat" : "settings"));
    $("#app").addEventListener("click", (e) => { if (e.target === $("#app")) H.closeDrawer(); });
    NARROW.addEventListener("change", () => { H.closeDrawer(); updateActivity(); });
    window.addEventListener("hashchange", route);
    document.addEventListener("keydown", (e) => {
      const mod = e.metaKey || e.ctrlKey;
      if (e.key === "Escape" && !e.defaultPrevented) {
        if ($("#layer .popover")) { H.closeLayer(); e.preventDefault(); return; }
        if (H.layerOpen()) return;
        if ($("#app").classList.contains("drawer")) { e.preventDefault(); H.closeDrawer(); return; }
        if (H.preview.current && !WIDE.matches) { e.preventDefault(); H.preview.close(); return; }
        // Typing in the editor or a terminal: Escape belongs to them, it never stops the agent.
        const at = document.activeElement;
        if (at && at.closest && at.closest("#preview, #termpanel")) return;
        if (H.dictating && H.dictating()) { e.preventDefault(); H.cancelDictation(); return; }
        if (H.running() && S.view === "chat") { e.preventDefault(); H.stop(); return; }
        if (S.view !== "chat") { H.setView("chat"); return; }
      }
      if (!VS && e.ctrlKey && !e.metaKey && !e.altKey && (e.code === "Backquote" || e.key === "`")) {
        e.preventDefault();
        H.terminal.toggle();
        return;
      }
      if (!mod || e.altKey) return;
      const k = e.key.toLowerCase();
      if (k === "s" && !e.shiftKey && !VS) { e.preventDefault(); H.preview.save(); }
      else if (k === "k" && !VS) { e.preventDefault(); H.newChat(); }
      else if (k === "b" && !VS) { e.preventDefault(); toggleSide(); }
      else if (k === "," && !VS) { e.preventDefault(); H.setView("settings"); }
      else if (!VS && ["1", "2", "3", "4"].includes(k)) {
        e.preventDefault();
        onActivity(["chats", "files", "git", "agents"][+k - 1]);
      }
    });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) { refreshSoon(); H.pollStatus(); } });
    if (vscode) {
      window.addEventListener("message", (e) => {
        const m = e.data || {};
        if (m.type === "insert" && m.text) { H.setView("chat"); H.insertText(m.text); }
        else if (m.type === "newSession") H.newChat();
        else if (m.type === "theme") { CFG.theme = m.theme; H.applyTheme(); }
        else if (m.type === "focus") { H.setView("chat"); $("#input").focus(); }
        else if (m.type === "agents") H.setView("agents");
        else if (m.type === "settings") H.setView("settings");
      });
    }
    bindSash();
  }

  async function init() {
    if (VS) document.body.classList.add("vscode");
    H.applyTheme();
    H.hydrateIcons();
    if (!H.mac) for (const el of document.querySelectorAll("[title*='⌘'], [title*='⌃']")) el.title = H.keys(el.title);
    H.bindChat();
    bind();
    H.renderRun();
    try {
      const [cfg, st, fs] = await Promise.all([api("GET", "/api/config"), api("GET", "/api/status"), api("GET", "/api/fs")]);
      S.config = cfg; S.engine = st.engine; S.version = st.version; S.system = st.system; S.sandbox = st.sandbox; S.home = fs.home; S.memory = st.memory;
      if (H.onDownloads) H.onDownloads(st.downloads);
      if (st.engine.local === false && H.loadModels) H.loadModels();
      H.applyTheme();
      await H.refreshProjects();
      await H.refreshSessions();
    } catch {
      S.online = false;
      H.renderModelChip(); H.renderWelcome();
      offlineTimer = setInterval(() => api("GET", "/api/status").then(() => { clearInterval(offlineTimer); if (vscode) vscode.postMessage({ type: "reload" }); else location.reload(); }, () => {}), 3000);
      return;
    }
    H.renderModelChip();
    if (VS && CFG.workspace) S.project = CFG.workspace;
    if (!VS) {
      if (H.store.get("side") === false && !NARROW.matches) $("#app").classList.add("no-side");
      S.panel = H.store.get("panel") || "chats";
      renderPanel();
      H.refreshGit();
      H.preview.init();
      H.terminal.start();
    }
    S.view = "chat";
    const fromHash = !VS && location.hash;
    if (fromHash && fromHash !== "#") route();
    else {
      const last = H.store.get("last:" + (CFG.workspace || ""));
      H.setView("chat");
      H.openSession(last && S.sessions.some((s) => s.id === last) ? last : null);
    }
    if (!VS && S.panel === "agents" && S.view !== "agents") H.refreshAgents();
    updateActivity();
    setInterval(H.pollStatus, 2500);
    setInterval(() => { if (!document.hidden) refreshSoon(); }, 4000);
    setInterval(() => { if (!document.hidden && (S.view === "agents" || S.panel === "agents")) H.refreshAgents(); }, 15000);
    if (!VS) $("#input").focus();
  }

  init();
})();
