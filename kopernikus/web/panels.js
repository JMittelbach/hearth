/* Kopernikus web UI: side panels (chats, files, source control), the preview panel on the
   right, project selection and the folder picker. */
(function () {
  "use strict";
  const H = window.Kopernikus;
  const { $, h, icon, S, api, toast, CFG, VS } = H;
  const MD = window.KopernikusMD;

  // ---------------------------------------------------------------- projects
  H.refreshProjects = async function refreshProjects() {
    try {
      const d = await api("GET", "/api/projects");
      S.projects = d.projects;
      if (S.project && !S.projects.some((p) => p.path === S.project)) S.project = null;
      if (!S.project && S.projects.length) S.project = H.store.get("project") || S.projects[0].path;
      if (S.project && !S.projects.some((p) => p.path === S.project)) S.project = S.projects[0].path;
    } catch { /* offline */ }
  };

  H.setProject = function setProject(path, { quiet = false } = {}) {
    if (!path || path === S.project) return;
    S.project = path;
    H.store.set("project", path);
    S.tree = null;
    S.git = null;
    if (!quiet) H.emit("project-changed", path);
  };

  function projectSwitcher() {
    const p = S.projects.find((x) => x.path === S.project);
    const btn = h("button", { class: "proj-switch", type: "button", id: "proj-switch-" + Math.random().toString(36).slice(2, 7),
      title: p ? H.tildify(p.path) : "Choose a project" },
    icon("folder"), h("span", { class: "ps-name" }, p ? p.name : "No project"), icon("chevron-down"));
    btn.addEventListener("click", () => {
      const items = S.projects.map((x) => H.popItem({ label: x.name, sub: H.tildify(x.path), icon: "folder",
        checked: x.path === S.project, onclick: () => H.setProject(x.path) }));
      H.popover(btn, [h("div", { class: "pop-label" }, "Projects"), ...items, h("div", { class: "pop-sep" }),
        H.popItem({ label: "Open folder…", icon: "folder-open", onclick: () => H.pickProject() })], { width: 300 });
    });
    return btn;
  }

  function panelHead(title, ...actions) {
    return h("div", { class: "panel-head" }, h("span", { class: "ph-title" }, title), h("span", { class: "grow" }), ...actions);
  }
  function iconBtn(name, title, onclick, extra = {}) {
    return h("button", Object.assign({ class: "icon-btn sm", type: "button", title, "aria-label": title, onclick, html: icon(name) }, extra));
  }

  // ---------------------------------------------------------------- folder picker
  H.pickFolder = function pickFolder({ title = "Open a project folder", ok = "Open this folder" } = {}) {
    return new Promise((resolve) => {
      let current = null;
      const pathInput = h("input", { class: "input mono", spellcheck: "false", placeholder: "/path/to/project" });
      const list = h("div", { class: "dir-list" });
      let m;
      async function go(path) {
        try {
          const d = await api("GET", "/api/fs" + H.q({ path }));
          current = d.path; S.home = d.home; pathInput.value = H.tildify(d.path);
          list.textContent = "";
          if (d.recent.length && !path) {
            list.append(h("div", { class: "pop-label" }, "Recent"));
            for (const r of d.recent) list.append(h("button", { class: "dir", type: "button", ondblclick: () => m.close(r), onclick: () => go(r) },
              icon("folder"), h("span", {}, H.tildify(r))));
            list.append(h("div", { class: "pop-label" }, H.base(d.path) || d.path));
          }
          if (d.parent) list.append(h("button", { class: "dir up", type: "button", onclick: () => go(d.parent) }, icon("up"), h("span", {}, "Parent folder")));
          for (const name of d.dirs) {
            const p = d.path.replace(/\/$/, "") + "/" + name;
            list.append(h("button", { class: "dir", type: "button", onclick: () => go(p), ondblclick: () => m.close(p) }, icon("folder"), h("span", {}, name)));
          }
          if (!d.dirs.length) list.append(h("div", { class: "pop-note" }, "No subfolders."));
          list.scrollTop = 0;
        } catch (e) { toast(e.message, "error"); }
      }
      pathInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); go(pathInput.value.replace(/^~/, S.home || "~")); }
      });
      m = H.modal({
        title, text: "Kopernikus reads, writes and runs commands only inside this folder.",
        body: [h("div", { class: "path-row" }, pathInput), list],
        onclose: (v) => resolve(v || null),
        actions: [
          { label: "Cancel", kind: "ghost", value: null },
          { label: ok, kind: "primary", onclick: (close) => close(current) },
        ],
      });
      m.el.classList.add("picker");
      go("");
      setTimeout(() => pathInput.focus(), 40);
    });
  };

  H.pickProject = async function pickProject() {
    const ws = await H.pickFolder();
    if (!ws) return null;
    try {
      await H.createSession(ws);
      await H.refreshProjects();
      H.setProject(ws);
      H.setView("chat");
      $("#input").focus();
      return ws;
    } catch (e) { toast(e.message, "error"); return null; }
  };

  H.workspaceForNewChat = async function workspaceForNewChat() {
    if (VS) {
      if (!CFG.workspace) toast("Open a folder in VS Code first.", "error");
      return CFG.workspace || null;
    }
    if (S.project) return S.project;
    return H.pickFolder();
  };

  H.newChat = function newChat(ws) {
    if (ws) H.setProject(ws);
    H.setView("chat");
    H.openSession(null);
    H.closeDrawer && H.closeDrawer();
    setTimeout(() => $("#input").focus(), 30);
  };

  // ---------------------------------------------------------------- chats panel
  S.chatFilter = "";
  H.refreshSessions = async function refreshSessions() {
    const q = VS && CFG.workspace ? H.q({ workspace: CFG.workspace }) : "";
    const d = await api("GET", "/api/sessions" + q);
    S.sessions = d.sessions;
    renderChats();
    H.emit("sessions", S.sessions);
  };

  function chatRow(s) {
    const del = h("button", { class: "row-act", type: "button", title: "Delete chat", "aria-label": "Delete chat", html: icon("trash"),
      onclick: async (e) => {
        e.stopPropagation();
        if (!(await H.confirm("Delete this chat?", `“${s.title}” will be deleted. This cannot be undone.`, { ok: "Delete", danger: true }))) return;
        try {
          await api("DELETE", "/api/sessions/" + s.id);
          if (S.sid === s.id) H.openSession(null);
          await H.refreshSessions();
        } catch (err) { toast(err.message, "error"); }
      } });
    const status = s.running
      ? (s.phase === "approval" ? h("span", { class: "needs-dot", title: "Waiting for your approval" }) : h("span", { class: "live-dot", title: "Working" }))
      : null;
    return h("div", { class: "chat-row" + (s.id === S.sid ? " active" : ""), role: "button", tabindex: "0", title: s.title,
      onclick: () => { H.setView("chat"); H.openSession(s.id); H.closeDrawer && H.closeDrawer(); },
      onkeydown: (e) => { if (e.key === "Enter") { H.setView("chat"); H.openSession(s.id); } } },
    status, h("span", { class: "cr-title" }, s.title),
    s.queued ? h("span", { class: "pill", title: `${s.queued} queued` }, `+${s.queued}`) : null,
    h("span", { class: "cr-time" }, H.ago(s.updated)), del);
  }

  function renderChats() {
    const panel = $("#panel-chats");
    if (!panel) return;
    let list = panel.querySelector(".panel-body");
    if (!list) {
      const search = h("input", { class: "input search", type: "search", placeholder: "Search chats", "aria-label": "Search chats",
        value: S.chatFilter, oninput: (e) => { S.chatFilter = e.target.value; renderChats(); } });
      panel.append(panelHead("Chats", iconBtn("folder-open", "Open folder…", () => H.pickProject()),
        iconBtn("plus", H.keys("New chat (⌘K)"), () => H.newChat())),
      h("div", { class: "panel-search" }, icon("search"), search),
      h("div", { class: "panel-body" }));
      list = panel.querySelector(".panel-body");
    }
    list.textContent = "";
    const f = S.chatFilter.trim().toLowerCase();
    const chats = S.sessions.filter((s) => s.kind !== "agent" && (!f || s.title.toLowerCase().includes(f)));
    const groups = new Map();
    for (const p of S.projects) groups.set(p.path, []);
    for (const s of chats) { if (!groups.has(s.workspace)) groups.set(s.workspace, []); groups.get(s.workspace).push(s); }
    const collapsed = new Set(H.store.get("collapsed") || []);
    let shown = 0;
    for (const [ws, items] of groups) {
      if (!items.length && f) continue;
      const proj = S.projects.find((p) => p.path === ws);
      const isOpen = !collapsed.has(ws);
      const head = h("div", { class: "group-head" + (ws === S.project ? " current" : ""), title: H.tildify(ws) },
        h("button", { class: "gh-toggle", type: "button", onclick: () => {
          if (collapsed.has(ws)) collapsed.delete(ws); else collapsed.add(ws);
          H.store.set("collapsed", [...collapsed]); renderChats();
        } }, h("span", { class: "chev" + (isOpen ? " open" : ""), html: icon("chevron-right") }), h("span", { class: "gh-name" }, H.base(ws)),
        proj && proj.branch ? h("span", { class: "gh-branch" }, proj.branch) : null),
        h("button", { class: "row-act", type: "button", title: `New chat in ${H.base(ws)}`, html: icon("plus"), onclick: () => H.newChat(ws) }));
      list.append(head);
      if (isOpen) {
        for (const s of items) list.append(chatRow(s));
        if (!items.length) list.append(h("div", { class: "empty-row" }, "No chats yet"));
      }
      shown += items.length;
    }
    if (!groups.size) {
      list.append(h("div", { class: "panel-empty" }, h("p", {}, "No chats yet."),
        h("button", { class: "btn primary sm", type: "button", onclick: () => H.pickProject() }, icon("folder-open"), "Open folder…")));
    } else if (f && !shown) list.append(h("div", { class: "panel-empty" }, h("p", {}, "No chats match.")));
    if (S.view === "history") renderHistory();
  }
  H.renderChats = renderChats;

  /** The chat list of the VS Code panel (behind the back arrow, like Codex). */
  function renderHistory() {
    const view = $("#view-history");
    view.textContent = "";
    const ws = CFG.workspace || S.project;
    const f = (S.historyFilter || "").trim().toLowerCase();
    const chats = S.sessions.filter((s) => (!ws || s.workspace === ws) && (s.kind !== "agent" || s.running) &&
      (!f || s.title.toLowerCase().includes(f)));
    const search = h("input", { class: "input search", type: "search", placeholder: "Search chats", value: S.historyFilter || "",
      oninput: (e) => { S.historyFilter = e.target.value; renderHistory(); const el = $("#view-history .search"); el.focus(); el.setSelectionRange(el.value.length, el.value.length); } });
    view.append(
      h("header", { class: "topbar hist-top" },
        h("button", { class: "icon-btn", type: "button", title: "Back to the chat", html: icon("arrow-left"), onclick: () => H.setView("chat") }),
        h("div", { class: "hist-title" }, "Chats"),
        h("button", { class: "btn primary sm", type: "button", onclick: () => { H.setView("chat"); H.newChat(); } }, icon("plus"), "New chat")),
      h("div", { class: "hist-body" },
        h("div", { class: "panel-search" }, icon("search"), search),
        chats.length ? h("div", { class: "hist-list" }, chats.map(chatRow))
          : h("div", { class: "panel-empty" }, h("div", { html: H.mascot(40, "plain") }), h("p", {}, f ? "No chats match." : "No chats in this folder yet."))));
  }
  H.renderHistory = renderHistory;

  // ---------------------------------------------------------------- files panel
  const LANG = { py: "python", js: "javascript", mjs: "javascript", cjs: "javascript", jsx: "jsx", ts: "typescript", tsx: "tsx",
    sh: "sh", bash: "bash", zsh: "zsh", json: "json5", css: "css", scss: "scss", html: "text", md: "markdown", rs: "rust", go: "go",
    swift: "swift", c: "c", h: "c", cpp: "cpp", hpp: "cpp", java: "java", kt: "kotlin", rb: "ruby", yaml: "yaml", yml: "yaml",
    toml: "toml", r: "r", R: "r", php: "php", cs: "cs", dart: "dart", zig: "zig", lua: "text", sql: "text", txt: "text" };
  const langOf = (p) => LANG[(p.split(".").pop() || "").toLowerCase()] || (/(^|\/)(Makefile|Dockerfile)$/.test(p) ? "makefile" : "text");

  // ---------------------------------------------------------------- explorer
  // Looks and works like VS Code's Explorer: compact folders ("doc / manuscript"), file
  // icons, git colors with a letter on files and a dot on folders, indent guides, arrow
  // keys, New File / New Folder, and a context menu.
  const GIT_LABEL = { M: "Modified", A: "Added", U: "Untracked", D: "Deleted", R: "Renamed", C: "Copied", "!": "Conflict" };
  const saveOpen = () => H.store.set("open:" + S.tree.root, [...S.tree.open]);

  function mention(rel, dir) {
    H.setView("chat");
    H.insertText("`" + rel + (dir ? "/" : "") + "` ");
  }
  H.mention = mention;

  async function loadDir(rel, fresh) {
    const d = await api("GET", "/api/files" + H.q({ root: S.tree.root, path: rel, fresh: fresh ? 1 : null }));
    S.tree.cache.set(rel, d.entries);
    if (d.truncated) S.tree.truncated.add(rel); else S.tree.truncated.delete(rel);
    return d.entries;
  }

  H.refreshFiles = async function refreshFiles({ fresh = false } = {}) {
    if (!S.project) { renderFiles(); return; }
    if (!S.tree || S.tree.root !== S.project) {
      S.tree = { root: S.project, open: new Set(H.store.get("open:" + S.project) || []), cache: new Map(),
        truncated: new Set(), sel: null, rootOpen: true, creating: null, rows: [] };
    }
    try {
      await loadDir("", fresh);
      await Promise.all([...S.tree.open].map((d) => loadDir(d).catch(() => { S.tree.open.delete(d); })));
      S.tree.error = null;
    } catch (e) { S.tree.error = e.message; }
    renderFiles();
  };

  const childRel = (rel, e) => (rel ? rel + "/" : "") + [e.name, ...(e.chain || [])].join("/");
  const indent = (depth) => h("span", { class: "tw-indent" }, Array.from({ length: depth }, () => h("i")));

  async function toggle(rel, want) {
    const open = S.tree.open.has(rel);
    if (want === undefined) want = !open;
    if (want === open) return;
    if (want) {
      S.tree.open.add(rel);
      if (!S.tree.cache.has(rel)) {
        try { await loadDir(rel); } catch (err) { S.tree.open.delete(rel); toast(err.message, "error"); }
      }
    } else S.tree.open.delete(rel);
    saveOpen();
    renderFiles();
  }

  function select(rel) {
    S.tree.sel = rel;
    const body = $("#panel-files .tree");
    if (!body) return;
    body.querySelectorAll(".tree-row.sel").forEach((r) => r.classList.remove("sel"));
    const row = [...body.querySelectorAll(".tree-row")].find((r) => r.dataset.rel === rel);
    if (row) { row.classList.add("sel"); row.scrollIntoView({ block: "nearest" }); }
  }

  function activate(item) {
    select(item.rel);
    if (item.e.dir) toggle(item.rel);
    else H.preview.openFile(S.tree.root, item.rel);
  }

  function collapseAll() {
    if (!S.tree) return;
    S.tree.open.clear();
    saveOpen();
    renderFiles();
  }

  function copyText(text) {
    navigator.clipboard.writeText(text).then(() => toast("Copied"), () => toast("Could not copy", "error"));
  }

  function fileRow(item) {
    const { e, rel, depth } = item;
    const open = e.dir && S.tree.open.has(rel);
    const code = e.ignored ? null : e.git;
    const cls = ["tree-row", e.dir ? "dir" : "file"];
    if (open) cls.push("open");
    if (e.ignored) cls.push("ignored");
    if (code) cls.push("git-" + (code === "!" ? "X" : code));
    if (S.tree.sel === rel) cls.push("sel");
    const label = h("span", { class: "tw-name" });
    [e.name, ...(e.chain || [])].forEach((n, i) => {
      if (i) label.append(h("span", { class: "tw-sep" }, "/"));
      label.append(n);
    });
    const what = code ? GIT_LABEL[code] + (e.dir ? " changes inside" : "") : e.ignored ? "Ignored by git" : "";
    return h("div", { class: cls.join(" "), role: "treeitem", "aria-level": depth + 1, "aria-selected": String(S.tree.sel === rel),
      "aria-expanded": e.dir ? String(open) : null, "data-rel": rel, title: rel + (what ? " · " + what : ""),
      onclick: () => activate(item),
      oncontextmenu: (ev) => { ev.preventDefault(); select(rel); contextMenu(ev, item); } },
    indent(depth),
    h("span", { class: "tw-chev", html: e.dir ? icon("chevron-right") : "" }),
    e.dir ? null : h("span", { class: "tw-ficon", html: H.fileIcon(e.name) }),
    label,
    h("button", { class: "row-act", type: "button", title: "Mention in chat", tabindex: "-1", html: icon("at"),
      onclick: (ev) => { ev.stopPropagation(); mention(rel, e.dir); } }),
    code ? (e.dir ? h("span", { class: "tw-dot" }) : h("span", { class: "tw-git" }, code)) : null);
  }

  // ---- New File / New Folder: a name field in the tree, as in VS Code
  async function startCreate(dir, parent) {
    if (!S.project || !S.tree) return;
    if (parent === undefined) {
      const sel = S.tree.rows.find((x) => x.rel === S.tree.sel);
      parent = sel ? (sel.e.dir ? sel.rel : sel.parent) : "";
    }
    S.tree.rootOpen = true;
    S.tree.creating = { dir, parent: parent || "" };
    if (parent && !S.tree.open.has(parent)) await toggle(parent, true);
    else renderFiles();
  }

  function createRow(depth) {
    const c = S.tree.creating;
    const ficon = h("span", { class: "tw-ficon", html: c.dir ? "" : H.fileIcon("") });
    const input = h("input", { class: "tw-input", spellcheck: "false", autocomplete: "off",
      "aria-label": c.dir ? "Name of the new folder" : "Name of the new file",
      placeholder: c.dir ? "folder name" : "file name" });
    let done = false;
    async function finish(ok) {
      if (done) return;
      done = true;
      S.tree.creating = null;
      const name = input.value.trim();
      if (!ok || !name) { renderFiles(); return; }
      try {
        const r = await api("POST", "/api/files", { root: S.tree.root, path: (c.parent ? c.parent + "/" : "") + name, dir: c.dir });
        const parts = r.path.split("/");
        for (let k = 1; k < parts.length + (c.dir ? 1 : 0); k++) S.tree.open.add(parts.slice(0, k).join("/"));
        saveOpen();
        S.tree.sel = r.path;
        await H.refreshFiles({ fresh: true });
        if (!c.dir) H.preview.openFile(S.tree.root, r.path);
        H.refreshGit();
      } catch (err) { toast(err.message, "error"); renderFiles(); }
    }
    input.addEventListener("input", () => { if (!c.dir) ficon.innerHTML = H.fileIcon(input.value.trim()).html; });
    input.addEventListener("keydown", (ev) => {
      ev.stopPropagation();
      if (ev.key === "Enter") { ev.preventDefault(); finish(true); }
      else if (ev.key === "Escape") { ev.preventDefault(); finish(false); }
    });
    input.addEventListener("blur", () => finish(true));
    return h("div", { class: "tree-row creating" + (c.dir ? " dir" : " file") }, indent(depth),
      h("span", { class: "tw-chev", html: c.dir ? icon("chevron-right") : "" }), c.dir ? null : ficon, input);
  }

  // ---- menus
  function contextMenu(ev, item) {
    const { e, rel } = item;
    const abs = S.tree.root.replace(/\/$/, "") + "/" + rel;
    const at = { id: "", getBoundingClientRect: () => ({ left: ev.clientX, right: ev.clientX, top: ev.clientY, bottom: ev.clientY }) };
    const sep = () => h("div", { class: "pop-sep" });
    const items = e.dir ? [
      H.popItem({ label: "New file…", icon: "file-plus", onclick: () => startCreate(false, rel) }),
      H.popItem({ label: "New folder…", icon: "folder-plus", onclick: () => startCreate(true, rel) }), sep(),
    ] : [
      H.popItem({ label: "Open preview", icon: "eye", onclick: () => H.preview.openFile(S.tree.root, rel) }),
      H.popItem({ label: "Open in VS Code", icon: "external", onclick: () => openIn(S.tree.root, rel, "vscode") }), sep(),
    ];
    items.push(
      H.popItem({ label: "Mention in chat", icon: "at", onclick: () => mention(rel, e.dir) }),
      H.popItem({ label: H.revealLabel, icon: "finder", onclick: () => openIn(S.tree.root, rel, "finder") }), sep(),
      H.popItem({ label: "Copy path", icon: "copy", onclick: () => copyText(abs) }),
      H.popItem({ label: "Copy relative path", icon: "copy", onclick: () => copyText(rel) }));
    H.popover(at, items, { width: 232 });
  }

  function moreMenu(btn) {
    const sep = () => h("div", { class: "pop-sep" });
    H.popover(btn, [
      H.popItem({ label: "New file…", icon: "file-plus", onclick: () => startCreate(false) }),
      H.popItem({ label: "New folder…", icon: "folder-plus", onclick: () => startCreate(true) }), sep(),
      H.popItem({ label: "Refresh", icon: "refresh", onclick: () => H.refreshFiles({ fresh: true }) }),
      H.popItem({ label: "Collapse folders", icon: "collapse", onclick: collapseAll }),
      H.popItem({ label: H.revealLabel, icon: "finder", onclick: () => S.project && openIn(S.project, "", "finder") }), sep(),
      h("div", { class: "pop-label" }, "Projects"),
      ...S.projects.map((x) => H.popItem({ label: x.name, sub: H.tildify(x.path), icon: "folder",
        checked: x.path === S.project, onclick: () => H.setProject(x.path) })),
      H.popItem({ label: "Open folder…", icon: "folder-open", onclick: () => H.pickProject() }),
    ], { width: 290, align: "right" });
  }

  // ---- keys: ↑ ↓ move, → opens, ← closes or goes to the parent, Enter opens
  function onTreeKey(ev) {
    const items = S.tree.rows;
    if (!items.length || ev.target.closest("input")) return;
    let i = items.findIndex((x) => x.rel === S.tree.sel);
    const cur = items[i];
    switch (ev.key) {
      case "ArrowDown": i = Math.min(items.length - 1, i + 1); break;
      case "ArrowUp": i = i < 0 ? 0 : Math.max(0, i - 1); break;
      case "Home": i = 0; break;
      case "End": i = items.length - 1; break;
      case "ArrowRight":
        if (!cur || !cur.e.dir) return;
        if (!S.tree.open.has(cur.rel)) { ev.preventDefault(); toggle(cur.rel, true); return; }
        i = Math.min(items.length - 1, i + 1);
        break;
      case "ArrowLeft":
        if (!cur) return;
        if (cur.e.dir && S.tree.open.has(cur.rel)) { ev.preventDefault(); toggle(cur.rel, false); return; }
        if (cur.parent) i = items.findIndex((x) => x.rel === cur.parent);
        break;
      case "Enter": case " ":
        if (cur) { ev.preventDefault(); activate(cur); }
        return;
      default: return;
    }
    ev.preventDefault();
    if (items[i]) select(items[i].rel);
  }

  function renderFiles() {
    const panel = $("#panel-files");
    const old = panel.querySelector(".tree");
    const scroll = old ? old.scrollTop : 0;
    const focused = old && old.contains(document.activeElement) && !document.activeElement.closest("input");
    panel.textContent = "";
    panel.append(panelHead("Explorer", iconBtn("more", "More actions…", (ev) => moreMenu(ev.currentTarget), { id: "files-more" })));
    if (!S.project) {
      panel.append(h("div", { class: "panel-body" }, h("div", { class: "panel-empty" }, h("p", {}, "Open a project to see its files."),
        h("button", { class: "btn primary sm", type: "button", onclick: () => H.pickProject() }, icon("folder-open"), "Open folder…"))));
      return;
    }
    if (!S.tree || S.tree.root !== S.project) { H.refreshFiles(); panel.append(h("div", { class: "panel-empty" }, h("span", { class: "spin" }))); return; }
    const p = S.projects.find((x) => x.path === S.project);
    const act = (name, title, fn) => iconBtn(name, title, (ev) => { ev.stopPropagation(); fn(); });
    panel.append(h("div", { class: "tree-root" + (S.tree.rootOpen ? " open" : ""), title: H.tildify(S.project),
      onclick: () => { S.tree.rootOpen = !S.tree.rootOpen; renderFiles(); } },
    h("span", { class: "tw-chev", html: icon("chevron-right") }),
    h("span", { class: "tr-name" }, p ? p.name : H.base(S.project)),
    h("span", { class: "tr-acts" },
      act("file-plus", "New file…", () => startCreate(false)),
      act("folder-plus", "New folder…", () => startCreate(true)),
      act("refresh", "Refresh explorer", () => H.refreshFiles({ fresh: true })),
      act("collapse", "Collapse folders in explorer", collapseAll))));
    const body = h("div", { class: "panel-body tree", role: "tree", "aria-label": "Files", tabindex: "0", onkeydown: onTreeKey });
    panel.append(body);
    S.tree.rows = [];
    if (!S.tree.rootOpen) return;
    if (S.tree.error) { body.append(h("div", { class: "panel-empty" }, h("p", {}, S.tree.error))); return; }
    const walk = (rel, depth) => {
      const entries = S.tree.cache.get(rel);
      if (!entries) return;
      if (S.tree.creating && S.tree.creating.parent === rel) body.append(createRow(depth));
      for (const e of entries) {
        const item = { e, rel: childRel(rel, e), depth, parent: rel };
        S.tree.rows.push(item);
        body.append(fileRow(item));
        if (e.dir && S.tree.open.has(item.rel)) walk(item.rel, depth + 1);
      }
      if (S.tree.truncated.has(rel)) body.append(h("div", { class: "tree-row more" }, indent(depth), h("span", { class: "tw-chev" }), h("span", { class: "tw-name" }, "More files are not shown")));
    };
    walk("", 0);
    if (!(S.tree.cache.get("") || []).length && !S.tree.creating) body.append(h("div", { class: "panel-empty" }, h("p", {}, "This folder is empty.")));
    body.scrollTop = scroll;
    const input = body.querySelector(".tw-input");
    if (input) { input.focus(); input.scrollIntoView({ block: "nearest" }); }
    else if (focused) body.focus({ preventScroll: true });
  }
  H.renderFiles = renderFiles;

  async function openIn(root, path, app) {
    try { await api("POST", "/api/open", { root, path, app }); }
    catch (e) { toast(e.message, "error"); }
  }

  // ---------------------------------------------------------------- source control
  H.refreshGit = async function refreshGit() {
    if (!S.project) { S.git = null; renderGit(); return; }
    const root = S.project;
    try {
      const st = await api("GET", "/api/git" + H.q({ root }));
      if (root !== S.project) return;
      const prevSel = S.git && S.git.root === st.root ? S.git.unchecked : new Set();
      S.git = Object.assign(st, { project: root, unchecked: prevSel });
      S.gitError = null;
    } catch (e) { S.git = null; S.gitError = e.message; }
    if (S.git && S.git.repo) S.branch = { ws: root, name: S.git.branch };
    renderGit();
    H.renderHeader();
    const badge = $("#git-badge");
    const n = S.git && S.git.repo ? S.git.files.length : 0;
    badge.textContent = n ? (n > 99 ? "99+" : String(n)) : "";
    badge.classList.toggle("show", n > 0);
  };

  async function gitAction(action, body = {}, busyBtn) {
    const root = S.project;
    if (busyBtn) { busyBtn.disabled = true; busyBtn.classList.add("busy"); }
    try {
      const r = await api("POST", "/api/git/" + action, Object.assign({ root }, body));
      if (r.message) toast(r.message);
      return r;
    } catch (e) { toast(e.message, "error"); return null; }
    finally {
      if (busyBtn) { busyBtn.disabled = false; busyBtn.classList.remove("busy"); }
      H.refreshGit(); if (S.tree) H.refreshFiles();
      H.preview.refresh();
    }
  }

  function branchMenu(anchor) {
    const g = S.git;
    const items = (g.branches || []).slice(0, 30).map((b) => H.popItem({ label: b.name, icon: "branch", checked: b.current,
      onclick: () => { if (!b.current) gitAction("switch", { branch: b.name }); } }));
    H.popover(anchor, [h("div", { class: "pop-label" }, "Switch branch"), ...items, h("div", { class: "pop-sep" }),
      H.popItem({ label: "Create branch…", icon: "plus", onclick: () => createBranch() })], { width: 280 });
  }

  function createBranch() {
    const name = h("input", { class: "input mono", placeholder: "feature/my-change", spellcheck: "false" });
    H.modal({ title: "Create a branch", text: "Creates the branch from the current commit and switches to it. Your uncommitted changes come along.",
      body: name, actions: [
        { label: "Cancel", kind: "ghost", value: null },
        { label: "Create", kind: "primary", submit: true, onclick: (close) => {
          const v = name.value.trim();
          if (!v) return;
          close(true);
          gitAction("switch", { branch: v, create: true });
        } },
      ] });
  }

  async function suggestMessage(btn, box) {
    btn.disabled = true;
    const label = btn.innerHTML;
    btn.innerHTML = '<span class="spin"></span>Writing…';
    try {
      const r = await api("POST", "/api/git/suggest", { root: S.project });
      box.value = r.message;
      S.commitDraft = r.message;
      box.dispatchEvent(new Event("input"));
    } catch (e) { toast(e.message, "error"); }
    finally { btn.disabled = false; btn.innerHTML = label; }
  }

  function renderGit() {
    const panel = $("#panel-git");
    const focused = document.activeElement && document.activeElement.id === "commit-msg";
    panel.textContent = "";
    panel.append(panelHead("Source Control", iconBtn("refresh", "Refresh", () => H.refreshGit())),
      h("div", { class: "panel-proj" }, projectSwitcher()));
    const body = h("div", { class: "panel-body git" });
    panel.append(body);
    if (!S.project) {
      body.append(h("div", { class: "panel-empty" }, h("p", {}, "Open a project to use git."),
        h("button", { class: "btn primary sm", type: "button", onclick: () => H.pickProject() }, icon("folder-open"), "Open folder…")));
      return;
    }
    if (S.gitError) { body.append(h("div", { class: "panel-empty" }, h("p", {}, S.gitError))); return; }
    const g = S.git;
    if (!g || g.project !== S.project) { body.append(h("div", { class: "panel-empty" }, h("span", { class: "spin" }))); if (!g) H.refreshGit(); return; }
    if (!g.repo) {
      body.append(h("div", { class: "panel-empty" }, h("p", {}, "This folder is not a git repository yet."),
        h("button", { class: "btn primary sm", type: "button", onclick: (e) => gitAction("init", {}, e.currentTarget) }, icon("branch"), "Initialize repository")));
      return;
    }
    // branch row
    const branchBtn = h("button", { class: "branch-btn", type: "button", title: "Switch branch" }, icon("branch"),
      h("span", {}, g.detached ? "detached HEAD" : g.branch || "main"), icon("chevron-down"));
    branchBtn.addEventListener("click", () => branchMenu(branchBtn));
    const hasRemote = (g.remotes || []).length > 0;
    const sync = h("span", { class: "sync" }, g.upstream ? [g.behind ? h("span", { title: `${g.behind} to pull` }, `↓${g.behind}`) : null,
      g.ahead ? h("span", { title: `${g.ahead} to push` }, `↑${g.ahead}`) : null] : null);
    body.append(h("div", { class: "git-branch" }, branchBtn, sync, h("span", { class: "grow" }),
      !hasRemote ? h("span", { class: "muted small-note", title: "Add one with: git remote add origin <url>" }, "No remote") : null,
      hasRemote ? h("button", { class: "btn sm ghost", type: "button", disabled: !g.upstream, title: g.upstream ? `Pull from ${g.upstream}` : "No upstream branch",
        onclick: (e) => gitAction("pull", {}, e.currentTarget) }, icon("download"), "Pull") : null,
      !hasRemote ? null : h("button", { class: "btn sm ghost", type: "button", disabled: !g.has_commits,
        title: !hasRemote ? "No remote configured" : g.upstream ? `Push to ${g.upstream}` : "Publish this branch",
        onclick: async (e) => {
          if (!(await H.confirm(g.upstream ? "Push your commits?" : "Publish this branch?",
            g.upstream ? `Pushes ${H.plural(g.ahead || 0, "commit")} to ${g.upstream}.` : `Pushes ${g.branch} to ${(g.remotes || [])[0]} and sets it as upstream.`,
            { ok: g.upstream ? "Push" : "Publish" }))) return;
          gitAction("push", {}, e.currentTarget);
        } }, icon("upload"), g.upstream ? "Push" : "Publish")));

    // commit box
    const files = g.files || [];
    const box = h("textarea", { id: "commit-msg", class: "input commit-msg", rows: "3", placeholder: H.keys("Commit message (⌘Enter to commit)"), spellcheck: "true" });
    box.value = S.commitDraft || "";
    const checked = () => files.filter((f) => !g.unchecked.has(f.path));
    const commitBtn = h("button", { class: "btn primary sm", type: "button" }, icon("check"), "Commit");
    const doCommit = async () => {
      const msg = box.value.trim();
      if (!msg) { toast("Write a commit message first", "error"); box.focus(); return; }
      const sel = checked();
      if (!sel.length) { toast("Select at least one change", "error"); return; }
      commitBtn.disabled = true;
      try {
        const r = await api("POST", "/api/git/commit", { root: S.project, message: msg, paths: sel.length === files.length ? null : sel.map((f) => f.path) });
        toast(`Committed ${r.hash}: ${r.subject}`);
        S.commitDraft = "";
        g.unchecked.clear();
      } catch (e) { toast(e.message, "error"); }
      finally { commitBtn.disabled = false; H.refreshGit(); if (S.tree) H.refreshFiles(); H.preview.refresh(); }
    };
    commitBtn.addEventListener("click", doCommit);
    box.addEventListener("input", () => { S.commitDraft = box.value; });
    box.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); doCommit(); } });
    const gen = h("button", { class: "btn sm", type: "button", title: "Let the local model write a message for the selected changes", disabled: !files.length },
      icon("spark"), "Generate");
    gen.addEventListener("click", () => suggestMessage(gen, box));
    body.append(h("div", { class: "commit" }, box, h("div", { class: "commit-actions" }, gen, h("span", { class: "grow" }), commitBtn)));
    if (focused) setTimeout(() => box.focus(), 0);

    // changes
    const head = h("div", { class: "sec-head" }, h("span", {}, `Changes`), h("span", { class: "count" }, String(files.length)), h("span", { class: "grow" }),
      files.length ? h("button", { class: "link-btn", type: "button", onclick: () => {
        if (g.unchecked.size) g.unchecked.clear(); else files.forEach((f) => g.unchecked.add(f.path));
        renderGit();
      } }, g.unchecked.size ? "Select all" : "Select none") : null,
      files.length ? h("button", { class: "link-btn", type: "button", onclick: () => H.preview.openDiff(S.project, null) }, "View all") : null);
    body.append(head);
    if (!files.length) body.append(h("div", { class: "empty-row" }, g.has_commits ? "No changes. Working tree clean." : "No files yet."));
    for (const f of files) {
      const cb = h("input", { type: "checkbox", checked: !g.unchecked.has(f.path), title: "Include in commit",
        onclick: (e) => e.stopPropagation(),
        onchange: (e) => { if (e.target.checked) g.unchecked.delete(f.path); else g.unchecked.add(f.path); renderGit(); } });
      body.append(h("div", { class: "change-row git-" + f.code + (S.gitSel === f.path ? " sel" : ""), role: "button", tabindex: "0", title: f.path,
        onclick: () => { S.gitSel = f.path; renderGit(); H.preview.openDiff(S.project, f.path); } },
      cb, h("span", { class: "tw-ficon", html: f.path.endsWith("/") ? icon("folder") : H.fileIcon(H.base(f.path)) }),
      h("span", { class: "cg-name" }, H.base(f.path.replace(/\/$/, ""))), h("span", { class: "cg-dir" }, H.dir(f.path.replace(/\/$/, ""))),
      h("span", { class: "grow" }),
      h("span", { class: "tw-git", title: { M: "Modified", U: "Untracked", A: "Added", D: "Deleted", R: "Renamed", C: "Copied", "!": "Conflict" }[f.code] || f.code }, f.code)));
    }
    if (g.truncated) body.append(h("div", { class: "empty-row" }, "Only the first 2,000 changes are shown."));

    // log
    if ((g.log || []).length) {
      body.append(h("div", { class: "sec-head" }, h("span", {}, "Recent commits")));
      for (const c of g.log) {
        body.append(h("div", { class: "commit-row", title: `${c.hash} · ${c.author}` },
          h("span", { class: "cm-hash" }, c.hash), h("span", { class: "cm-subj" }, c.subject), h("span", { class: "cm-time" }, H.ago(c.time))));
      }
    }
  }
  H.renderGit = renderGit;

  // ---------------------------------------------------------------- preview (right)
  const pv = () => $("#preview");
  H.preview = {
    current: null,
    refresh() {
      const c = this.current;
      if (!c) return;
      if (c.kind === "diff") this.openDiff(c.root, c.rel);
      else this.openFile(c.root, c.rel);
    },
    close() {
      $("#app").classList.remove("with-preview");
      pv().textContent = "";
      this.current = null;
      if (S.tree) { S.tree.sel = null; renderFiles(); }
      S.gitSel = null;
      if (S.git) renderGit();
    },
    frame(title, sub, actions, body) {
      const el = pv();
      el.textContent = "";
      el.append(h("div", { class: "pv-head" },
        h("div", { class: "pv-title" }, h("span", { class: "pv-name" }, title), sub ? h("span", { class: "pv-sub" }, sub) : null),
        ...actions, iconBtn("x", "Close (Esc)", () => this.close())), body);
      $("#app").classList.add("with-preview");
    },
    async openFile(root, rel, line) {
      this.current = { kind: "file", root, rel };
      const actions = [
        iconBtn("at", "Mention in chat", () => mention(rel)),
        iconBtn("external", "Open in VS Code", () => openIn(root, rel, "vscode")),
        iconBtn("finder", H.revealLabel, () => openIn(root, rel, "finder")),
      ];
      const body = h("div", { class: "pv-body" }, h("div", { class: "panel-empty" }, h("span", { class: "spin" })));
      this.frame(H.base(rel), H.dir(rel), actions, body);
      try {
        const f = await api("GET", "/api/file" + H.q({ root, path: rel }));
        if (!this.current || this.current.rel !== rel) return;
        body.textContent = "";
        if (f.binary) { body.append(h("div", { class: "panel-empty" }, h("p", {}, `Binary file · ${fmtSize(f.size)}. It cannot be previewed.`))); return; }
        const lang = langOf(rel);
        const big = f.content.length > 200000;
        const html = big ? MD.esc(f.content) : MD.highlight(f.content, lang);
        const lines = html.split("\n");
        if (lines.length > 1 && lines[lines.length - 1] === "") lines.pop();
        const code = h("div", { class: "code-view" });
        code.innerHTML = lines.map((l, i) => `<div class="cl" data-n="${i + 1}">${l || " "}</div>`).join("");
        body.append(code);
        if (f.truncated) body.append(h("div", { class: "pv-note" }, `Showing the first 1 MB of ${fmtSize(f.size)}.`));
        if (line) {
          const target = code.children[line - 1];
          if (target) { target.classList.add("hl"); target.scrollIntoView({ block: "center" }); }
        }
      } catch (e) { body.textContent = ""; body.append(h("div", { class: "panel-empty" }, h("p", {}, e.message))); }
    },
    async openDiff(root, path) {
      this.current = { kind: "diff", root, rel: path };
      const actions = path ? [
        iconBtn("file", "Open file", () => { const f = (S.git && S.git.files || []).find((x) => x.path === path); if (f && f.code !== "D") this.openFile(root, relToProject(f.abs, root)); }),
        iconBtn("external", "Open in VS Code", () => { const f = (S.git && S.git.files || []).find((x) => x.path === path); if (f) openIn(root, relToProject(f.abs, root), "vscode"); }),
      ] : [];
      const body = h("div", { class: "pv-body" }, h("div", { class: "panel-empty" }, h("span", { class: "spin" })));
      const dir = path ? H.dir(path.replace(/\/$/, "")) : "";
      this.frame(path ? H.base(path.replace(/\/$/, "")) : "All changes", path ? "Changes" + (dir ? " · " + dir : "") : H.base(root), actions, body);
      try {
        const d = await api("GET", "/api/git/diff" + H.q({ root, path }));
        if (!this.current || this.current.rel !== path) return;
        body.textContent = "";
        if (!d.diff.trim()) { body.append(h("div", { class: "panel-empty" }, h("p", {}, "No changes."))); return; }
        body.append(fullDiff(d.diff));
      } catch (e) { body.textContent = ""; body.append(h("div", { class: "panel-empty" }, h("p", {}, e.message))); }
    },
  };

  function relToProject(abs, root) {
    const r = root.replace(/\/$/, "") + "/";
    return abs.startsWith(r) ? abs.slice(r.length) : abs;
  }

  function fullDiff(diff) {
    const box = h("div", { class: "diff full" });
    let n = 0;
    for (const line of diff.split("\n")) {
      if (++n > 6000) { box.append(h("div", { class: "h" }, "… (cut)")); break; }
      if (line.startsWith("diff --git")) {
        const m = / b\/(.*)$/.exec(line);
        box.append(h("div", { class: "fh" }, m ? m[1] : line));
        continue;
      }
      if (line.startsWith("index ") || line.startsWith("---") || line.startsWith("+++") || line.startsWith("new file mode") || line.startsWith("deleted file mode") || line.startsWith("similarity") || line.startsWith("rename ")) continue;
      const cls = line.startsWith("@@") ? "h" : line[0] === "+" ? "a" : line[0] === "-" ? "d" : "";
      box.append(h("div", { class: cls }, line || " "));
    }
    return box;
  }

  function fmtSize(n) {
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
    return `${(n / 1024 / 1024).toFixed(1)} MB`;
  }
})();
