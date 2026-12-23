/* Kopernikus web UI: the editor on the right (web app only; VS Code has its own).
   Tabs as in VS Code: a file opens in a preview tab (name in italics) that the next file
   replaces, until you edit it or double-click it. Text is edited in place and saved with
   ⌘S. Markdown and SVG show a preview beside the text, LaTeX compiles to a PDF beside the
   source; PDFs and pictures are shown as they are. Files that change on disk (the agent,
   a terminal) reload by themselves unless you have unsaved edits. */
(function () {
  "use strict";
  const H = window.Kopernikus;
  const { $, h, icon, S, api, toast, VS } = H;
  const MD = window.KopernikusMD;
  const WIDE = matchMedia("(min-width: 1180px)");
  const BIG = 200000;             // characters: longer files are edited as plain text, without colors
  const LIVE = 60000;             // characters: up to this the colors follow every key, beyond once a frame
  const WRAPPED = new Set(["md", "markdown", "tex", "ltx", "bib", "txt", "rst", "adoc", "org", "log", ""]);
  const PICTURES = new Set(["png", "jpg", "jpeg", "gif", "webp", "avif", "bmp", "ico", "svg"]);
  const OPENERS = /[{[(]$/;
  const VIEWS = ["code", "split", "preview"];
  const VIEW_NAMES = { md: ["Code", "Split", "Preview"], tex: ["Code", "Split", "PDF"], svg: ["Code", "Split", "Picture"] };
  const DEFAULT_VIEW = { md: "preview", tex: "code", svg: "preview" };

  const ext = (p) => { const b = H.base(p || ""); const i = b.lastIndexOf("."); return i > 0 ? b.slice(i + 1).toLowerCase() : ""; };
  const docOf = (p) => ({ md: "md", markdown: "md", tex: "tex", ltx: "tex", svg: "svg" })[ext(p)] || null;
  const rawUrl = (root, rel, v) => H.withToken("/api/raw" + H.q({ root, path: rel, v }));
  const autoOn = (doc) => H.store.get("auto:" + doc) !== false;
  const pane = () => $("#preview");
  const isDirty = (t) => !!(t && t.ta && t.loaded && t.ta.value !== t.saved);
  const projectName = (root) => { const p = (S.projects || []).find((x) => x.path === root); return p ? p.name : H.base(root); };
  const iconBtn = (name, title, onclick, extra = {}) =>
    h("button", Object.assign({ class: "icon-btn sm", type: "button", title, "aria-label": title, onclick, html: icon(name) }, extra));

  let tabs = [];
  let active = null;
  let seq = 0;
  let hidden = false;         // the tabs stay open, the editor is out of the way
  const parts = {};

  // ---------------------------------------------------------------- the pane
  function build() {
    if (parts.body) return;
    const el = pane();
    el.textContent = "";
    parts.sash = h("div", { class: "pv-sash", title: "Drag to resize, double-click for the default width" });
    parts.tablist = h("div", { class: "ed-tablist", role: "tablist", "aria-label": "Open files" });
    parts.tabActs = h("div", { class: "ed-tabacts" });
    parts.bar = h("div", { class: "ed-bar" });
    parts.banner = h("div", { class: "ed-banner hidden", role: "status" });
    parts.body = h("div", { class: "ed-body" });
    el.append(parts.sash, h("div", { class: "ed-tabs" }, parts.tablist, parts.tabActs), parts.bar, parts.banner, parts.body);
    parts.tablist.addEventListener("wheel", (e) => {
      if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) { parts.tablist.scrollLeft += e.deltaY; e.preventDefault(); }
    }, { passive: false });
    bindSash(parts.sash);
  }

  function updateLayout() {
    const app = $("#app");
    app.classList.toggle("with-preview", tabs.length > 0 && !hidden);
    if (!tabs.length || hidden) app.classList.remove("editor-max");
    const btn = $("#editor-show");
    if (btn) {
      btn.classList.toggle("hidden", !(tabs.length && hidden));
      btn.title = `Show the editor (${H.plural(tabs.length, "open file")})`;
      const n = btn.querySelector(".es-count");
      if (n) n.textContent = tabs.length;
    }
  }

  function bindSash(sash) {
    const w = H.store.get("editor-w");
    if (w) document.documentElement.style.setProperty("--preview-w", w + "px");
    sash.addEventListener("mousedown", (e) => {
      if (!WIDE.matches || $("#app").classList.contains("editor-max")) return;
      e.preventDefault();
      const start = e.clientX;
      const startW = pane().getBoundingClientRect().width;
      const side = $("#app").classList.contains("no-side") ? 0 : $("#sidepanel").getBoundingClientRect().width;
      const max = Math.max(380, innerWidth - 48 - side - 380);
      document.body.classList.add("resizing");
      const move = (ev) => {
        const nw = Math.max(340, Math.min(max, startW - (ev.clientX - start)));
        document.documentElement.style.setProperty("--preview-w", nw + "px");
      };
      const up = () => {
        document.body.classList.remove("resizing");
        window.removeEventListener("mousemove", move);
        window.removeEventListener("mouseup", up);
        H.store.set("editor-w", Math.round(pane().getBoundingClientRect().width));
      };
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", up);
    });
    sash.addEventListener("dblclick", () => { document.documentElement.style.removeProperty("--preview-w"); H.store.set("editor-w", null); });
  }

  function toggleMax() {
    const app = $("#app");
    app.classList.toggle("editor-max");
    H.store.set("editor-max", app.classList.contains("editor-max"));
    renderTabs();
  }

  function hide() {
    hidden = true;
    updateLayout();
    remember();
  }

  function reveal() {
    if (!tabs.length) return;
    hidden = false;
    if (H.store.get("editor-max") && WIDE.matches) $("#app").classList.add("editor-max");
    updateLayout();
    remember();
  }

  // ---------------------------------------------------------------- tabs
  function makeTab(o) {
    const t = Object.assign({ id: "t" + (++seq), kind: "file", pinned: false, loaded: false, view: null, wrap: null }, o);
    if (!t.name) t.name = H.base(t.rel || "") || "file";
    t.el = h("div", { class: "ed-page", role: "tabpanel" });
    return t;
  }

  function place(t, pin) {
    const prev = tabs.find((x) => !x.pinned && !isDirty(x));
    if (prev && !pin) {
      tabs[tabs.indexOf(prev)] = t;
      dispose(prev);
    } else {
      const i = active ? tabs.indexOf(active) : -1;
      tabs.splice(i + 1, 0, t);
    }
  }

  function dispose(t) {
    t.disposed = true;
    t.el.remove();
    if (t.blob) URL.revokeObjectURL(t.blob);
    clearTimeout(t.sideTimer);
  }

  function activate(t, { keepHidden = false } = {}) {
    if (!t || t.disposed) return;
    build();
    active = t;
    if (!keepHidden) hidden = false;
    if (!t.el.parentNode) parts.body.append(t.el);
    for (const x of tabs) x.el.classList.toggle("active", x === t);
    // a tab that could not load (the server was away) tries again when you come back to it
    if ((!t.loaded || (t.error && t.kind !== "diff")) && !t.loading) (t.kind === "diff" ? loadDiff(t) : load(t));
    else if (t.stale) { t.stale = false; if (t.kind === "diff") loadDiff(t); }
    renderTabs();
    renderBar();
    renderBanner();
    updateLayout();
    remember();
  }

  function tabTitle(t) {
    if (t.kind === "diff") return "Changes · " + (t.rel || "all files") + " · " + projectName(t.root);
    return H.tildify(t.root.replace(/\/$/, "") + "/" + t.rel) + (isDirty(t) ? " · unsaved" : "") + (t.pinned ? "" : " · preview (double-click to keep it open)");
  }

  function renderTabs() {
    build();
    const list = parts.tablist;
    list.textContent = "";
    const count = new Map();
    for (const t of tabs) count.set(t.name, (count.get(t.name) || 0) + 1);
    for (const t of tabs) {
      const dirty = isDirty(t);
      const sub = t.kind === "diff" ? "changes" : count.get(t.name) > 1 ? (H.dir(t.rel) || projectName(t.root)) : "";
      list.append(h("div", { class: "ed-tab" + (t === active ? " active" : "") + (t.pinned ? "" : " preview") + (dirty ? " dirty" : ""),
        role: "tab", "aria-selected": String(t === active), title: tabTitle(t), "data-rel": t.rel,
        onclick: () => activate(t),
        ondblclick: () => { t.pinned = true; renderTabs(); remember(); },
        onauxclick: (e) => { if (e.button === 1) { e.preventDefault(); closeTab(t); } },
        oncontextmenu: (e) => { e.preventDefault(); tabMenu(e, t); } },
      h("span", { class: "et-icon", html: t.kind === "diff" ? icon("branch") : H.fileIcon(t.name) }),
      h("span", { class: "et-name" }, t.name),
      sub ? h("span", { class: "et-sub" }, sub) : null,
      h("button", { class: "et-x", type: "button", title: dirty ? "Close (unsaved changes)" : "Close", "aria-label": "Close " + t.name,
        html: icon("x"), onclick: (e) => { e.stopPropagation(); closeTab(t); } })));
    }
    const on = list.querySelector(".ed-tab.active");
    if (on) {
      const l = on.offsetLeft, r = l + on.offsetWidth;
      if (l < list.scrollLeft) list.scrollLeft = l;
      else if (r > list.scrollLeft + list.clientWidth) list.scrollLeft = r - list.clientWidth;
    }
    const maxed = $("#app").classList.contains("editor-max");
    parts.tabActs.textContent = "";
    parts.tabActs.append(...[      // append() would write "null" for a missing button
      WIDE.matches ? iconBtn(maxed ? "minimize" : "maximize", maxed ? "Show the chat again" : "Use the whole window for the editor", toggleMax) : null,
      iconBtn("x", "Hide the editor (your files stay open)", hide)].filter(Boolean));
  }

  function tabMenu(ev, t) {
    const at = { id: "", getBoundingClientRect: () => ({ left: ev.clientX, right: ev.clientX, top: ev.clientY, bottom: ev.clientY }) };
    H.popover(at, [
      H.popItem({ label: "Close", icon: "x", onclick: () => closeTab(t) }),
      H.popItem({ label: "Close others", onclick: () => closeMany(tabs.filter((x) => x !== t)) }),
      H.popItem({ label: "Close saved", onclick: () => closeMany(tabs.filter((x) => !isDirty(x))) }),
      H.popItem({ label: "Close all", onclick: () => closeMany(tabs.slice()) }),
      h("div", { class: "pop-sep" }),
      t.pinned ? null : H.popItem({ label: "Keep open", icon: "check", onclick: () => { t.pinned = true; renderTabs(); remember(); } }),
      t.kind === "file" ? H.popItem({ label: "Copy relative path", icon: "copy", onclick: () => H.copyText(t.rel) }) : null,
    ].filter(Boolean), { width: 210 });
  }

  function askSave(names) {
    return new Promise((resolve) => {
      const one = names.length === 1;
      H.modal({
        title: one ? `Save the changes to ${names[0]}?` : `Save the changes to ${names.length} files?`,
        text: one ? "Your changes are lost if you don't save them." : names.join(", "),
        onclose: (v) => resolve(v == null ? null : v),
        actions: [
          { label: "Cancel", kind: "ghost", value: null },
          { label: "Don't save", kind: "ghost", value: "discard" },
          { label: one ? "Save" : "Save all", kind: "primary", value: "save", submit: true },
        ],
      });
    });
  }

  async function closeTab(t, { ask = true } = {}) {
    if (ask && isDirty(t)) {
      const choice = await askSave([t.name]);
      if (choice === null) return false;
      if (choice === "save" && !(await save(t))) return false;
    }
    const i = tabs.indexOf(t);
    if (i < 0) return true;
    tabs.splice(i, 1);
    dispose(t);
    if (active === t) active = tabs[i] || tabs[i - 1] || null;
    if (active) activate(active, { keepHidden: true });
    else { renderTabs(); renderBar(); renderBanner(); updateLayout(); remember(); }
    return true;
  }

  async function closeMany(list) {
    const dirty = list.filter(isDirty);
    if (dirty.length) {
      const choice = await askSave(dirty.map((t) => t.name));
      if (choice === null) return false;
      if (choice === "save") for (const t of dirty) if (!(await save(t))) return false;
    }
    for (const t of list) await closeTab(t, { ask: false });
    return true;
  }

  // ---------------------------------------------------------------- opening
  async function openFile(root, rel, line, { pin = false } = {}) {
    if (VS || !root || !rel) return;
    rel = rel.replace(/^\.\//, "");
    build();
    let t = tabs.find((x) => x.kind === "file" && x.root === root && x.rel === rel);
    if (!t) {
      t = makeTab({ root, rel, pinned: pin });
      place(t, pin);
    } else if (pin && !t.pinned) t.pinned = true;
    activate(t);
    if (line) {
      if (t.loading) await t.loading;
      goToLine(t, line);
    }
  }

  function openDiff(root, path) {
    if (VS || !root) return;
    build();
    const rel = path || "";
    let t = tabs.find((x) => x.kind === "diff" && x.root === root && x.rel === rel);
    if (!t) {
      t = makeTab({ kind: "diff", root, rel, name: path ? H.base(path.replace(/\/$/, "")) : "All changes" });
      place(t, false);
    } else t.stale = true;
    activate(t);
  }

  async function load(t) {
    t.el.textContent = "";
    t.el.append(h("div", { class: "panel-empty" }, h("span", { class: "spin" })));
    let done;
    t.loading = new Promise((r) => { done = r; });
    try {
      const f = await api("GET", "/api/file" + H.q({ root: t.root, path: t.rel }));
      if (t.disposed) return;
      t.loaded = true;
      t.error = null;
      t.version = f.version;
      t.size = f.size;
      t.type = f.kind === "pdf" || f.kind === "image" ? f.kind : f.binary ? "binary" : "text";
      t.el.textContent = "";
      if (t.type === "pdf") showPdfFile(t);
      else if (t.type === "image") showPicture(t);
      else if (t.type === "binary") showBinary(t);
      else showText(t, f);
    } catch (e) {
      if (t.disposed) return;
      t.loaded = true;
      t.error = e.message;
      t.type = "error";
      t.el.textContent = "";
      t.el.append(h("div", { class: "panel-empty" }, h("p", {}, e.message)));
    } finally {
      t.loading = null;
      done();
      if (t === active) { renderTabs(); renderBar(); renderBanner(); }
    }
  }

  async function loadDiff(t) {
    const body = h("div", { class: "ed-scroll" }, h("div", { class: "panel-empty" }, h("span", { class: "spin" })));
    t.el.textContent = "";
    t.el.append(body);
    try {
      const d = await api("GET", "/api/git/diff" + H.q({ root: t.root, path: t.rel || null }));
      if (t.disposed) return;
      t.loaded = true;
      body.textContent = "";
      body.append(d.diff.trim() ? H.fullDiff(d.diff) : h("div", { class: "panel-empty" }, h("p", {}, "No changes.")));
    } catch (e) {
      t.loaded = true;
      body.textContent = "";
      body.append(h("div", { class: "panel-empty" }, h("p", {}, e.message)));
    }
  }

  // ---------------------------------------------------------------- viewers
  function showPdfFile(t) {
    t.frame = h("iframe", { class: "ed-pdf", title: t.name, src: rawUrl(t.root, t.rel, t.version) });
    t.el.append(t.frame);
  }

  function showPicture(t) {
    const info = h("div", { class: "ed-imginfo" }, H.fmtSize(t.size || 0));
    const img = h("img", { alt: t.name, src: rawUrl(t.root, t.rel, t.version),
      onload: () => { info.textContent = `${img.naturalWidth} × ${img.naturalHeight} · ${H.fmtSize(t.size || 0)} · click for the actual size`; },
      onerror: () => { info.textContent = "This picture cannot be shown."; } });
    const box = h("div", { class: "ed-image", onclick: () => box.classList.toggle("actual") }, img);
    t.img = img;
    t.el.append(box, info);
  }

  function showBinary(t) {
    t.el.append(h("div", { class: "panel-empty" },
      h("p", {}, `${t.name} is a binary file (${H.fmtSize(t.size || 0)}). It is not shown here.`),
      h("button", { class: "btn ghost sm", type: "button", onclick: () => H.openIn(t.root, t.rel, "finder") }, icon("finder"), H.revealLabel)));
  }

  function refreshViewer(t) {
    if (t.frame && t.type === "pdf") t.frame.src = rawUrl(t.root, t.rel, t.version);
    if (t.img) t.img.src = rawUrl(t.root, t.rel, t.version);
  }

  // ---------------------------------------------------------------- the text editor
  // A textarea over a colored copy of the text: the textarea does the editing (caret,
  // selection, undo, IME), the copy below shows colors and line numbers.
  // The textarea turns \r\n into \n; so does the editor, and the file keeps its line
  // ends on save (t.eol). Otherwise a Windows file would look changed as soon as it opens.
  const lf = (text) => text.replace(/\r\n?/g, "\n");

  function showText(t, f) {
    f = { ...f, content: lf(f.content) };
    t.doc = docOf(t.rel);
    t.lang = H.langOf(t.rel);
    t.saved = f.content;
    t.eol = f.eol || "lf";
    t.editable = !!f.editable;
    t.unit = indentUnit(f.content, t.lang);
    if (t.view == null) t.view = t.doc ? (H.store.get("view:" + t.doc) || DEFAULT_VIEW[t.doc]) : "code";
    if (!t.doc) t.view = "code";
    if (t.wrap == null) t.wrap = WRAPPED.has(ext(t.rel));
    const ta = h("textarea", { class: "ed-ta", spellcheck: "false", autocomplete: "off", autocapitalize: "off",
      "aria-label": "Text of " + t.rel, wrap: t.wrap ? "soft" : "off" });
    ta.value = f.content;
    ta.readOnly = !t.editable;
    const hl = h("div", { class: "ed-hl", "aria-hidden": "true" });
    const stack = h("div", { class: "ed-stack" + (t.wrap ? " wrap" : "") }, hl, ta);
    const code = h("div", { class: "ed-code" }, stack);
    const side = h("div", { class: "ed-side" });
    const docEl = h("div", { class: "ed-doc v-" + t.view }, code, side);
    t.problems = h("div", { class: "ed-problems hidden" });
    Object.assign(t, { ta, hl, stack, code, side, docEl, lines: null, plain: false });
    t.el.append(docEl, t.problems);
    if (!t.editable) {
      t.el.append(h("div", { class: "ed-note" }, f.truncated ? `Read-only: showing the first 1 MB of ${H.fmtSize(f.size)}.`
        : "Read-only: this file is not UTF-8 text, so saving it here could change it."));
    }
    if (f.content.length > BIG) setPlain(t, true);
    else paint(t);
    bindText(t);
    if (t.doc === "tex") findPdf(t);
    if (t.view !== "code") renderSide(t, true);
  }

  function bindText(t) {
    const { ta, code } = t;
    let frame = 0;
    ta.addEventListener("input", () => {
      if (ta.value.length < LIVE) paint(t);
      else if (!frame) frame = requestAnimationFrame(() => { frame = 0; paint(t); });
      changed(t);
    });
    ta.addEventListener("keydown", (e) => onKey(t, e));
    code.addEventListener("scroll", () => {
      if (t.view !== "split" || t.doc !== "md") return;
      const r = code.scrollTop / Math.max(1, code.scrollHeight - code.clientHeight);
      t.side.scrollTop = r * (t.side.scrollHeight - t.side.clientHeight);
    }, { passive: true });
    t.side.addEventListener("click", (e) => {
      const btn = e.target.closest(".cb-copy");
      if (!btn) return;
      H.copyText(btn.closest(".codeblock").querySelector("code").textContent);
    });
  }

  let tabsFrame = 0;
  function changed(t) {
    const dirty = isDirty(t);
    if (!t.pinned && dirty) t.pinned = true;
    if (dirty !== t.wasDirty) {
      t.wasDirty = dirty;
      if (!tabsFrame) tabsFrame = requestAnimationFrame(() => { tabsFrame = 0; renderTabs(); renderBar(); remember(); });
    }
    if ((t.doc === "md" && autoOn("md")) || t.doc === "svg") {
      clearTimeout(t.sideTimer);
      t.sideTimer = setTimeout(() => renderSide(t), t.doc === "svg" ? 250 : 120);
    }
  }

  function indentUnit(text, lang) {
    if (/^\t/m.test(text)) return "\t";
    let best = 0;
    const rx = /^( +)\S/gm;
    let m, seen = 0;
    while ((m = rx.exec(text)) && seen < 400) {
      seen++;
      const n = m[1].length;
      if (n >= 2 && (best === 0 || n < best)) best = n;
    }
    if (best === 2 || best === 4 || best === 3 || best === 8) return " ".repeat(best);
    return lang === "python" || lang === "rust" || lang === "go" || lang === "java" ? "    " : "  ";
  }

  // ---- colors. The shared highlighter knows code; Markdown, LaTeX and XML get their own.
  const HL = {
    tex: /(\\[a-zA-Z@]+\*?|\\[^a-zA-Z@\n])|(%[^\n]*)|(\$[^$\n]+\$)/g,
    md: /(^#{1,6}[ \t][^\n]*)|(^(?:```|~~~)[^\n]*)|(`[^`\n]+`)|(\*\*[^*\n]+\*\*|__[^_\n]+__)|(^[ \t]*(?:[-*+]|\d{1,9}[.)])(?=[ \t]))|(!?\[[^\]\n]*\]\([^)\n]*\))/gm,
    xml: /(<!--[\s\S]*?-->)|(<\/?[\w:.-]+|\/?>)|("[^"\n]*"|'[^'\n]*')/g,
  };
  const CLS = { tex: ["tk-k", "tk-c", "tk-s"], md: ["tk-k", "tk-c", "tk-s", "tk-f", "tk-n", "tk-f"], xml: ["tk-c", "tk-k", "tk-s"] };
  function colorize(text, t) {
    const kind = t.doc === "tex" ? "tex" : t.doc === "md" ? "md" : /^(svg|xml|html|htm|vue|xsl|plist)$/.test(ext(t.rel)) ? "xml" : null;
    if (!kind) return MD.highlight(text, t.lang);
    const rx = HL[kind], cls = CLS[kind];
    rx.lastIndex = 0;
    let out = "", last = 0, m;
    while ((m = rx.exec(text))) {
      if (m[0] === "") { rx.lastIndex++; continue; }
      let g = 1;
      while (g < m.length && m[g] === undefined) g++;
      out += MD.esc(text.slice(last, m.index)) + `<span class="${cls[g - 1]}">${MD.esc(m[0])}</span>`;
      last = rx.lastIndex;
    }
    return out + MD.esc(text.slice(last));
  }

  // One <div> per line; a colored span that goes on over several lines (a comment, a
  // string) is closed at each line end and opened again on the next line.
  function splitLines(html) {
    const out = [];
    let open = "";
    for (const part of html.split("\n")) {
      let cur = open;
      const rx = /<span class="([^"]*)">|<\/span>/g;
      let m;
      while ((m = rx.exec(part))) cur = m[1] !== undefined ? `<span class="${m[1]}">` : "";
      out.push(open + part + (cur ? "</span>" : ""));
      open = cur;
    }
    return out;
  }

  function paint(t) {
    if (t.plain) return;
    const text = t.ta.value;
    if (text.length > BIG) { setPlain(t, true); return; }
    const lines = splitLines(colorize(text, t));
    const old = t.lines || [];
    const n = Math.min(old.length, lines.length);
    let a = 0;
    while (a < n && old[a] === lines[a]) a++;
    let b = 0;
    while (b < n - a && old[old.length - 1 - b] === lines[lines.length - 1 - b]) b++;
    const kids = t.hl.children;
    for (let i = old.length - b - 1; i >= a; i--) kids[i].remove();
    const frag = document.createDocumentFragment();
    for (let i = a; i < lines.length - b; i++) {
      const d = document.createElement("div");
      d.className = "el";
      d.innerHTML = lines[i];
      frag.append(d);
    }
    t.hl.insertBefore(frag, kids[a] || null);
    t.lines = lines;
  }

  function setPlain(t, on) {
    t.plain = on;
    t.stack.classList.toggle("plain", on);
    if (on) { t.hl.textContent = ""; t.lines = null; }
    else paint(t);
  }

  function toggleWrap(t) {
    if (!t.ta) return;
    t.wrap = !t.wrap;
    t.stack.classList.toggle("wrap", t.wrap);
    t.ta.setAttribute("wrap", t.wrap ? "soft" : "off");
    remember();
  }

  function goToLine(t, line) {
    if (!t.ta || !line) return;
    const v = t.ta.value;
    let i = 0;
    for (let n = 1; n < line && i >= 0; n++) { i = v.indexOf("\n", i); if (i >= 0) i++; }
    if (i < 0) i = v.length;
    t.ta.focus({ preventScroll: true });
    t.ta.setSelectionRange(i, i);
    const row = !t.plain && t.hl.children[line - 1];
    if (row) {
      row.scrollIntoView({ block: "center" });
      row.classList.remove("flash");
      void row.offsetWidth;
      row.classList.add("flash");
    } else {
      t.code.scrollTop = Math.max(0, (line - 1) * 20 - t.code.clientHeight / 2);
    }
  }

  // ---- keys
  function insert(ta, text) {
    ta.focus();
    if (!document.execCommand("insertText", false, text)) {
      ta.setRangeText(text, ta.selectionStart, ta.selectionEnd, "end");
      ta.dispatchEvent(new Event("input"));
    }
  }

  function onKey(t, e) {
    const mod = e.metaKey || e.ctrlKey;
    const k = e.key;
    if (mod && !e.altKey && k.toLowerCase() === "s") { e.preventDefault(); e.stopPropagation(); save(t); return; }
    if (mod && k === "Enter") {
      e.preventDefault();
      if (t.doc === "tex") compile(t);
      else if (t.doc) { if (t.view === "code") setView(t, "split"); else renderSide(t, true); }
      return;
    }
    if (e.altKey && !mod && e.code === "KeyZ") { e.preventDefault(); toggleWrap(t); return; }
    if (t.ta.readOnly || e.isComposing) return;
    if (k === "Tab" && !mod && !e.altKey) { e.preventDefault(); indent(t, e.shiftKey); return; }
    if (k === "Enter" && !mod && !e.altKey && !e.shiftKey) { e.preventDefault(); newline(t); }
  }

  function indent(t, out) {
    const ta = t.ta, v = ta.value, unit = t.unit;
    const s = ta.selectionStart, e = ta.selectionEnd;
    if (!out && s === e) { insert(ta, unit); return; }
    const a = v.lastIndexOf("\n", s - 1) + 1;
    const last = e > s && v[e - 1] === "\n" ? e - 1 : e;
    const z = v.indexOf("\n", last) < 0 ? v.length : v.indexOf("\n", last);
    const lines = v.slice(a, z).split("\n");
    const strip = new RegExp("^(\\t| {1," + (unit === "\t" ? 4 : unit.length) + "})");
    const next = lines.map((l) => (out ? l.replace(strip, "") : l.length ? unit + l : l));
    const text = next.join("\n");
    if (text === lines.join("\n")) return;
    const first = next[0].length - lines[0].length;
    ta.setSelectionRange(a, z);
    insert(ta, text);
    if (s === e) ta.setSelectionRange(Math.max(a, s + first), Math.max(a, s + first));
    else ta.setSelectionRange(Math.max(a, s + first), e + (text.length - (z - a)));
  }

  function newline(t) {
    const ta = t.ta, v = ta.value, s = ta.selectionStart;
    const a = v.lastIndexOf("\n", s - 1) + 1;
    const before = v.slice(a, s);
    let ind = before.match(/^[ \t]*/)[0];
    if (t.doc === "md") {
      const m = before.match(/^([ \t]*)([-*+]|(\d{1,9})([.)]))([ \t]+)(\[[ xX]\][ \t]+)?(.*)$/);
      const end = v.indexOf("\n", s);
      const rest = v.slice(s, end < 0 ? v.length : end);
      if (m) {
        if (!m[7].trim() && !rest.trim() && ta.selectionStart === ta.selectionEnd) {   // an empty item ends the list
          ta.setSelectionRange(a, s);
          insert(ta, m[1]);
          return;
        }
        const marker = m[3] ? String(+m[3] + 1) + m[4] : m[2];
        insert(ta, "\n" + m[1] + marker + m[5] + (m[6] ? "[ ] " : ""));
        return;
      }
    } else if (!t.doc || t.doc === "svg") {
      const tail = before.trimEnd();
      if (OPENERS.test(tail) || (t.lang === "python" && /:$/.test(tail))) ind += t.unit;
    }
    insert(ta, "\n" + ind);
  }

  // ---------------------------------------------------------------- previews
  function setView(t, view) {
    if (!t.doc || !VIEWS.includes(view)) return;
    t.view = view;
    H.store.set("view:" + t.doc, view);
    t.docEl.className = "ed-doc v-" + view;
    if (view !== "code") renderSide(t, true);
    renderBar();
    remember();
    if (view !== "preview") t.ta.focus({ preventScroll: true });
  }

  function pictureUrl(t, src) {
    if (/^data:image\//i.test(src)) return src;
    if (/^[a-z][\w+.-]*:/i.test(src) || src.startsWith("//")) return null;      // not from the internet
    let path;
    try { path = decodeURIComponent(src.split(/[?#]/)[0]); } catch { return null; }
    const parts = (path.startsWith("/") ? [] : H.dir(t.rel).split("/").filter(Boolean));
    for (const p of path.split("/")) {
      if (!p || p === ".") continue;
      if (p === "..") { if (!parts.length) return null; parts.pop(); } else parts.push(p);
    }
    const rel = parts.join("/");
    return PICTURES.has(ext(rel)) ? rawUrl(t.root, rel, t.version) : null;
  }

  function renderSide(t, force) {
    if (!t.side || t.view === "code") return;
    if (t.doc === "md") {
      if (!force && !autoOn("md")) return;
      const top = t.side.scrollTop;
      t.side.innerHTML = '<div class="md ed-md">' + MD.render(t.ta.value, { image: (src) => pictureUrl(t, src) }) + "</div>";
      t.side.scrollTop = top;
    } else if (t.doc === "svg") {
      if (t.blob) URL.revokeObjectURL(t.blob);
      t.blob = URL.createObjectURL(new Blob([t.ta.value], { type: "image/svg+xml" }));
      let img = t.side.querySelector("img");
      if (!img) {
        t.side.textContent = "";
        img = h("img", { alt: t.name });
        t.side.append(h("div", { class: "ed-image" }, img));
      }
      img.src = t.blob;
    } else if (t.doc === "tex") showPdfBeside(t);
  }

  // ---- LaTeX
  async function findPdf(t) {
    const rel = t.rel.replace(/\.(tex|ltx)$/i, ".pdf");
    try {
      const m = await api("GET", "/api/file" + H.q({ root: t.root, path: rel, meta: 1 }));
      if (m.exists && !t.pdf) { t.pdf = { rel, v: m.version, version: m.version }; if (t.view !== "code") showPdfBeside(t); }
    } catch { /* no PDF yet */ }
  }

  function showPdfBeside(t) {
    if (!t.pdf) {
      if (t.side.querySelector(".ed-nopdf")) return;
      t.side.textContent = "";
      t.side.append(h("div", { class: "panel-empty ed-nopdf" },
        h("p", {}, "No PDF yet."),
        h("button", { class: "btn primary sm", type: "button", onclick: () => compile(t) }, icon("play"), "Compile")));
      return;
    }
    const src = rawUrl(t.root, t.pdf.rel, t.pdf.v);
    let frame = t.side.querySelector("iframe");
    if (!frame) {
      t.side.textContent = "";
      frame = h("iframe", { class: "ed-pdf", title: "PDF of " + t.name });
      t.side.append(frame);
    }
    if (frame.dataset.src !== src) { frame.dataset.src = src; frame.src = src; }
  }

  async function compile(t) {
    if (!t || t.doc !== "tex") return;
    if (t.compiling) { t.compileAgain = true; return; }
    if (isDirty(t) && !(await save(t, { compile: false }))) return;
    t.compiling = true;
    if (t === active) renderBar();
    try {
      const r = await api("POST", "/api/latex", { root: t.root, path: t.rel });
      t.result = r;
      t.showProblems = !r.ok;
      if (r.pdf && (r.fresh || !t.pdf)) t.pdf = { rel: r.pdf, v: Date.now() };
      if (r.ok && t.view === "code") setView(t, "split");
      else if (t.view !== "code") showPdfBeside(t);
    } catch (e) {
      t.result = { ok: false, errors: [{ file: null, line: null, message: e.message }], log: "" };
      t.showProblems = true;
    } finally {
      t.compiling = false;
      renderProblems(t);
      if (t === active) renderBar();
      if (t.compileAgain) { t.compileAgain = false; compile(t); }
    }
  }

  function renderProblems(t) {
    const box = t.problems, r = t.result;
    box.textContent = "";
    if (!r || !t.showProblems) { box.classList.add("hidden"); return; }
    box.classList.remove("hidden");
    const close = iconBtn("x", "Close", () => { t.showProblems = false; renderProblems(t); });
    if (r.missing) {
      box.append(h("div", { class: "ep-head" }, h("span", { class: "ep-icon", html: icon("info") }),
        h("span", { class: "grow" }, "This computer has no LaTeX yet. ", h("span", { class: "muted" }, r.hint)), close));
      return;
    }
    const errs = r.errors || [];
    const what = r.ok ? `Compiled with ${r.engine} in ${H.secs(r.seconds)} s`
      : (errs.length ? H.plural(errs.length, "problem") : "It did not compile") + (r.pdf && !r.fresh ? " · showing the last PDF" : "");
    box.append(h("div", { class: "ep-head" },
      h("span", { class: "ep-icon " + (r.ok ? "ok" : "err"), html: icon(r.ok ? "check" : "alert") }),
      h("span", { class: "grow" }, what),
      r.log != null ? h("button", { class: "link-btn", type: "button", onclick: () => { t.showLog = !t.showLog; renderProblems(t); } },
        t.showLog ? "Hide log" : "Show log") : null,
      close));
    if (errs.length) {
      box.append(h("div", { class: "ep-list" }, errs.map((x) => h("button", { class: "ep-row", type: "button",
        disabled: !x.line && !x.file, onclick: () => jumpTo(t, x) },
      x.file || x.line ? h("span", { class: "ep-loc" }, (x.file || t.rel) + (x.line ? ":" + x.line : "")) : null,
      h("span", { class: "ep-msg" }, x.message)))));
    }
    if (t.showLog) box.append(h("pre", { class: "ep-log" }, r.log || "(no output)"));
  }

  function jumpTo(t, x) {
    if (x.file && x.file !== t.rel) openFile(t.root, x.file, x.line, { pin: true });
    else goToLine(t, x.line);
  }

  // ---------------------------------------------------------------- saving
  async function save(t, { force = false, compile: andCompile = true } = {}) {
    if (!t || t.kind !== "file" || !t.ta || !t.editable) return false;
    if (t.saving) await t.saving.catch(() => {});
    if (!force && !isDirty(t) && !t.gone) return true;
    const content = t.ta.value;
    const run = (async () => {
      try {
        const r = await api("POST", "/api/file/save", { root: t.root, path: t.rel, content, version: t.version, eol: t.eol, force });
        t.saved = content;
        t.version = r.version;
        t.gone = false;
        t.disk = null;
        t.wasDirty = isDirty(t);
        if (t === active) { renderTabs(); renderBar(); renderBanner(); } else renderTabs();
        if (t.doc === "md" && !autoOn("md")) renderSide(t, true);
        H.emit("workspace-touched");
        if (t.doc === "tex" && andCompile && autoOn("tex")) compile(t);
        return true;
      } catch (e) {
        if (e.status === 409) {
          t.disk = { kind: e.data && e.data.version ? "changed" : "deleted", conflict: true, version: e.data && e.data.version };
          activate(t);
          return false;
        }
        toast(e.message, "error");
        return false;
      }
    })();
    t.saving = run;
    try { return await run; } finally { if (t.saving === run) t.saving = null; }
  }

  // auto: the file changed on disk and the tab has no edits. If you type or save while
  // it is fetched, the reload is dropped (your text wins; the next check looks again).
  async function reload(t, auto = false) {
    if (t.kind === "diff") { loadDiff(t); return; }
    if (!t.ta) { await load(t); return; }
    const before = t.ta.value, version = t.version;
    let f;
    try { f = await api("GET", "/api/file" + H.q({ root: t.root, path: t.rel })); }
    catch (e) { toast(e.message, "error"); return; }
    if (t.disposed || (auto && (t.ta.value !== before || t.version !== version || t.saving))) return;
    if (f.binary || f.content == null) { await load(t); return; }
    f = { ...f, content: lf(f.content) };
    const top = t.code.scrollTop, left = t.code.scrollLeft;
    const s = t.ta.selectionStart, e = t.ta.selectionEnd;
    t.ta.value = f.content;
    t.saved = f.content;
    t.version = f.version;
    t.eol = f.eol || t.eol;
    t.gone = false;
    t.disk = null;
    t.wasDirty = false;
    t.lines = null;
    t.hl.textContent = "";
    if (f.content.length > BIG) setPlain(t, true); else { t.plain = false; t.stack.classList.remove("plain"); paint(t); }
    t.ta.setSelectionRange(Math.min(s, f.content.length), Math.min(e, f.content.length));
    t.code.scrollTop = top;
    t.code.scrollLeft = left;
    if (t.view !== "code") renderSide(t, true);
    if (t === active) { renderTabs(); renderBar(); renderBanner(); }
  }

  function renderBanner() {
    if (!parts.banner) return;
    const b = parts.banner, t = active, d = t && t.disk;
    b.textContent = "";
    if (!d) { b.classList.add("hidden"); return; }
    b.classList.remove("hidden");
    const btn = (label, onclick, kind = "ghost") => h("button", { class: "btn sm " + kind, type: "button", onclick }, label);
    if (d.kind === "deleted") {
      b.append(h("span", { class: "eb-text" }, icon("alert"), `${t.name} was deleted on disk.`),
        btn("Save it again", () => save(t, { force: true }), "primary"), btn("Close", () => closeTab(t, { ask: false })));
    } else if (d.conflict) {
      b.append(h("span", { class: "eb-text" }, icon("alert"), `${t.name} changed on disk since you opened it.`),
        btn("Overwrite", () => save(t, { force: true }), "primary"), btn("Use the file on disk", () => reload(t)));
    } else {
      b.append(h("span", { class: "eb-text" }, icon("alert"), `${t.name} changed on disk. Your edits are not saved yet.`),
        btn("Use the file on disk", () => reload(t)),
        btn("Keep my edits", () => { t.version = d.version; t.disk = null; renderBanner(); }));
    }
  }

  // ---------------------------------------------------------------- changes on disk
  let checking = false;
  async function checkDisk() {
    if (checking || !tabs.length || VS) return;
    checking = true;
    try {
      for (const t of tabs.slice()) {
        if (t.disposed || !t.loaded || t.error) continue;
        if (t.kind === "diff") { if (t === active && !hidden) loadDiff(t); else t.stale = true; continue; }
        let m;
        const version = t.version;
        try { m = await api("GET", "/api/file" + H.q({ root: t.root, path: t.rel, meta: 1 })); } catch { continue; }
        if (t.disposed || t.version !== version || t.saving) continue;     // saved meanwhile: not a change
        if (!m.exists) {
          if (!t.gone) { t.gone = true; if (t.type === "text") t.disk = { kind: "deleted" }; }
        } else if (m.version !== t.version && !t.saving) {
          t.gone = false;
          if (t.type !== "text") { t.version = m.version; refreshViewer(t); }
          else if (!isDirty(t)) await reload(t, true);
          else if (!t.disk || t.disk.version !== m.version) t.disk = { kind: "changed", version: m.version };
        } else if (t.disk && t.disk.kind === "deleted" && m.exists) t.disk = null;
        if (t.pdf && !t.compiling) {
          try {
            const p = await api("GET", "/api/file" + H.q({ root: t.root, path: t.pdf.rel, meta: 1 }));
            if (p.exists && String(p.version) !== String(t.pdf.version || "")) {
              const first = t.pdf.version === undefined;
              t.pdf.version = p.version;
              if (!first) { t.pdf.v = p.version; if (t.view !== "code") showPdfBeside(t); }
            }
          } catch { /* gone */ }
        }
      }
    } finally {
      checking = false;
      if (active) { renderTabs(); renderBanner(); }
    }
  }

  // ---------------------------------------------------------------- the bar above the file
  function toggleAuto(doc) {
    H.store.set("auto:" + doc, !autoOn(doc));
    if (active && active.doc === "md" && autoOn("md")) renderSide(active, true);
    renderBar();
  }

  function renderBar() {
    if (!parts.bar) return;
    const bar = parts.bar, t = active;
    bar.textContent = "";
    if (!t) return;
    const crumbs = h("div", { class: "ed-crumbs", title: t.kind === "diff" ? "Changes" : H.tildify(t.root.replace(/\/$/, "") + "/" + t.rel) });
    const segs = [projectName(t.root), ...(t.rel ? t.rel.replace(/\/$/, "").split("/") : []), ...(t.kind === "diff" ? ["Changes"] : [])];
    segs.forEach((x, i) => {
      if (i) crumbs.append(h("span", { class: "ec-sep", html: icon("chevron-right") }));
      crumbs.append(h("span", { class: i === segs.length - 1 ? "ec-last" : "" }, x));
    });
    bar.append(crumbs);
    const text = t.kind === "file" && t.type === "text" && t.ta;
    if (text && t.doc) {
      const names = VIEW_NAMES[t.doc];
      bar.append(h("div", { class: "ed-seg", role: "group", "aria-label": "View" }, VIEWS.map((v, i) =>
        h("button", { type: "button", class: t.view === v ? "on" : "", "aria-pressed": String(t.view === v), onclick: () => setView(t, v) }, names[i]))));
    }
    if (text && t.doc === "md") {
      bar.append(autoSwitch("md", "Update the preview as you type"));
      if (!autoOn("md") && t.view !== "code") bar.append(h("button", { class: "ed-btn", type: "button", title: "Show the text as it is now (⌘↵)",
        onclick: () => renderSide(t, true) }, icon("refresh"), "Render"));
    }
    if (text && t.doc === "tex") {
      const r = t.result;
      bar.append(...[
        h("button", { class: "ed-btn primary", type: "button", disabled: t.compiling, title: "Compile to PDF (⌘↵)", onclick: () => compile(t) },
          t.compiling ? h("span", { class: "spin" }) : icon("play"), t.compiling ? "Compiling…" : "Compile"),
        autoSwitch("tex", "Compile after every save"),
        r && !t.compiling ? h("button", { class: "ed-status " + (r.ok ? "ok" : "err"), type: "button", title: r.ok ? "Compiled" : "Show the problems",
          onclick: () => { t.showProblems = !t.showProblems; renderProblems(t); } },
        r.ok ? `✓ ${H.secs(r.seconds)} s` : r.missing ? "No LaTeX" : H.plural((r.errors || []).length || 1, "problem")) : null].filter(Boolean));
    }
    if (text && t.editable && isDirty(t)) bar.append(h("button", { class: "ed-btn", type: "button", title: H.keys("Save (⌘S)"), onclick: () => save(t) }, "Save"));
    bar.append(iconBtn("more", "More", (e) => docMenu(e.currentTarget, t), { id: "ed-more" }));
  }

  function autoSwitch(doc, title) {
    const on = autoOn(doc);
    return h("button", { class: "ed-auto" + (on ? " on" : ""), type: "button", role: "switch", "aria-checked": String(on), title,
      onclick: () => toggleAuto(doc) }, h("span", { class: "sw" }), "Auto");
  }

  function docMenu(btn, t) {
    const sep = () => h("div", { class: "pop-sep" });
    const file = t.kind === "file";
    const text = file && t.type === "text" && t.ta;
    const items = [];
    if (text && t.editable) items.push(H.popItem({ label: "Save", sub: H.keys("⌘S"), icon: "check", disabled: !isDirty(t) && !t.gone, onclick: () => save(t) }));
    if (text) items.push(H.popItem({ label: "Wrap lines", sub: H.keys("⌥Z"), checked: t.wrap, onclick: () => toggleWrap(t) }));
    if (file) items.push(H.popItem({ label: "Reload from disk", icon: "refresh", onclick: () => reload(t) }));
    if (t.kind === "diff" && t.rel) {
      items.push(H.popItem({ label: "Open the file", icon: "file", onclick: () => {
        const f = (S.git && S.git.files || []).find((x) => x.path === t.rel);
        if (f && f.code !== "D") openFile(t.root, H.relToProject(f.abs, t.root), null, { pin: true });
      } }));
    }
    items.push(sep());
    if (file) {
      items.push(H.popItem({ label: "Mention in chat", icon: "at", onclick: () => mentionIn(t) }));
      if (t.type === "pdf" || t.type === "image") items.push(H.popItem({ label: "Open in a browser tab", icon: "external", onclick: () => window.open(rawUrl(t.root, t.rel, t.version), "_blank", "noopener") }));
      if (t.doc === "tex" && t.pdf) items.push(H.popItem({ label: "Open the PDF in a tab", icon: "file", onclick: () => openFile(t.root, t.pdf.rel, null, { pin: true }) }));
      items.push(H.popItem({ label: "Open in VS Code", icon: "external", onclick: () => H.openIn(t.root, t.rel, "vscode") }),
        H.popItem({ label: H.revealLabel, icon: "finder", onclick: () => H.openIn(t.root, t.rel, "finder") }),
        H.popItem({ label: "Copy path", icon: "copy", onclick: () => H.copyText(t.root.replace(/\/$/, "") + "/" + t.rel) }), sep());
    }
    items.push(H.popItem({ label: "Close", icon: "x", onclick: () => closeTab(t) }),
      H.popItem({ label: "Close all", onclick: () => closeMany(tabs.slice()) }));
    H.popover(btn, items, { align: "right", width: 236 });
  }

  function mentionIn(t) {
    let label = t.rel;
    const ta = t.ta;
    if (ta && ta.selectionStart !== ta.selectionEnd) {
      const v = ta.value;
      const a = v.slice(0, ta.selectionStart).split("\n").length;
      const b = v.slice(0, ta.selectionEnd).replace(/\n$/, "").split("\n").length;
      label += a === b ? `:${a}` : `:${a}-${b}`;
    }
    H.mention(label);
  }

  // ---------------------------------------------------------------- remembering the tabs
  function remember() {
    if (VS) return;
    H.store.set("editor", {
      tabs: tabs.filter((t) => t.kind === "file").map((t) => ({ root: t.root, rel: t.rel, pinned: t.pinned, view: t.view, wrap: t.wrap })),
      active: active && active.kind === "file" ? active.root + "\n" + active.rel : null,
      hidden,
    });
  }

  function restore() {
    const st = H.store.get("editor");
    if (!st || !Array.isArray(st.tabs) || !st.tabs.length) return;
    for (const x of st.tabs.slice(0, 30)) if (x && x.root && x.rel) tabs.push(makeTab({ root: x.root, rel: x.rel, pinned: x.pinned !== false, view: x.view || null, wrap: x.wrap == null ? null : !!x.wrap }));
    if (!tabs.length) return;
    hidden = !!st.hidden || !WIDE.matches;
    if (H.store.get("editor-max") && !hidden) $("#app").classList.add("editor-max");
    activate(tabs.find((t) => t.root + "\n" + t.rel === st.active) || tabs[tabs.length - 1], { keepHidden: true });
  }

  // ---------------------------------------------------------------- wiring
  function init() {
    if (VS) return;
    const top = $(".topbar .title-wrap");
    if (top && !$("#editor-show")) {
      top.after(h("button", { id: "editor-show", class: "icon-btn editor-show hidden", type: "button", onclick: reveal },
        icon("files"), h("span", { class: "es-count" })));
    }
    restore();
    let touched = 0;
    H.on("workspace-touched", () => { clearTimeout(touched); touched = setTimeout(checkDisk, 350); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) checkDisk(); });
    window.addEventListener("focus", () => checkDisk());
    setInterval(() => { if (!document.hidden && tabs.length) checkDisk(); }, 4000);
    window.addEventListener("beforeunload", (e) => {
      if (tabs.some(isDirty)) { e.preventDefault(); e.returnValue = ""; }
    });
    WIDE.addEventListener("change", () => { if (parts.body) renderTabs(); if (!WIDE.matches) $("#app").classList.remove("editor-max"); });
  }

  H.preview = {
    /** The tab on screen, or null when the editor is hidden or empty. */
    get current() { return tabs.length && !hidden && active ? active : null; },
    openFile, openDiff,
    close: hide,
    show: reveal,
    refresh() { checkDisk(); },
    save() { if (active && active.ta && !hidden) save(active); },
    dirty: () => tabs.some(isDirty),
    get tabs() { return tabs.slice(); },
    init,
  };
})();
