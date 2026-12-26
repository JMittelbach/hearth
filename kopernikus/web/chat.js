/* Kopernikus web UI: the chat view.
   A conversation is shown as turns: the user's message, one compact activity line
   (thinking, tool calls and narration, expandable), approval cards and notices, and
   the final answer in full. Messages typed while Kopernikus works wait in a queue. */
(function () {
  "use strict";
  const H = window.Kopernikus;
  const { $, h, icon, S, api, toast, CFG, VS, vscode } = H;
  const MD = window.KopernikusMD;
  const EDITS = new Set(["edit_file", "write_file"]);
  H.EDITS = EDITS;

  const running = () => !!S.run && S.run.state === "running";
  H.running = running;
  S.turnEls = new Map();      // turn key -> element
  S.dirty = new Set();        // item ids changed since the last frame
  S.dirtyAll = false;
  S.liveDirty = false;
  let frame = 0;

  // ---------------------------------------------------------------- open a chat
  H.openSession = function openSession(sid) {
    if (S.es) { S.es.close(); S.es = null; }
    S.sid = sid || null;
    S.session = null; S.items = []; S.byId = new Map(); S.queue = []; S.run = { state: "idle" };
    S.nodes.clear(); S.turnEls.clear(); S.dirty.clear();
    $("#conversation").textContent = "";
    H.store.set("last:" + (CFG.workspace || ""), S.sid);
    renderHeader(); renderRun(); renderQueue(); renderWelcome();
    H.emit("session-open", S.sid);
    if (S.sid) connect(S.sid);
  };

  // ---------------------------------------------------------------- the event stream
  // The server sends something at least every 15 s. A stream that goes quiet for longer
  // died without saying so (a laptop that slept, a webview that was hidden): it is
  // replaced, and the fresh snapshot sets the chat right (a run that ended meanwhile no
  // longer shows as running).
  const QUIET_MS = 40000;
  function connect(id) {
    if (S.es) { S.es.close(); S.es = null; }
    const es = new EventSource(H.withToken(`${CFG.api}/api/sessions/${id}/events`));
    S.es = es;
    S.heard = Date.now();
    es.onmessage = (e) => {
      if (S.sid !== id || S.es !== es) return;
      S.heard = Date.now();
      handle(JSON.parse(e.data));
    };
    es.onerror = () => {
      if (S.sid !== id || S.es !== es) return;
      api("GET", "/api/sessions/" + id).catch((err) => {
        if (/^Not found/.test(err.message)) { es.close(); H.openSession(null); H.emit("sessions-changed"); }
      });
    };
  }
  function reconnect() { if (S.sid) connect(S.sid); }
  H.reconnect = reconnect;
  function checkStream(maxQuiet) {
    if (!S.sid) return;
    const dead = !S.es || S.es.readyState === 2;
    if (dead || Date.now() - (S.heard || 0) > maxQuiet) reconnect();
  }
  setInterval(() => checkStream(QUIET_MS), 5000);
  // back from sleep or from another tab: check at once rather than at the next tick
  let hiddenAt = 0;
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { hiddenAt = Date.now(); return; }
    checkStream(hiddenAt && Date.now() - hiddenAt > 10000 ? 0 : QUIET_MS);
    H.emit("sessions-changed");
  });
  window.addEventListener("online", () => checkStream(0));
  window.addEventListener("pageshow", (e) => { if (e.persisted) checkStream(0); });

  H.createSession = async function createSession(workspace) {
    const s = await api("POST", "/api/sessions", { workspace });
    H.emit("sessions-changed");
    H.openSession(s.id);
    return s;
  };

  // ---------------------------------------------------------------- events
  function bump(it) { it._v = (it._v || 0) + 1; S.dirty.add(it.id); schedule(); }

  function handle(ev) {
    switch (ev.type) {
      case "sync": {
        S.session = ev.session; S.run = ev.run; S.items = ev.items; S.queue = ev.queue || [];
        S.byId = new Map(S.items.map((it) => [it.id, it]));
        const v = (S.syncV = (S.syncV || 0) + 1) * 1e6;   // forces every cached node to update
        for (const it of S.items) it._v = v;
        S.dirtyAll = true; schedule();
        renderHeader(); renderRun(); renderQueue(); renderWelcome();
        H.emit("session-meta", S.session);
        break;
      }
      case "item":
        S.items.push(ev.item); S.byId.set(ev.item.id, ev.item);
        bump(ev.item);
        if (S.items.length === 1) renderWelcome();
        break;
      case "patch": {
        const it = S.byId.get(ev.id);
        if (!it) break;
        for (const [k, v] of Object.entries(ev.patch)) { if (v === null) delete it[k]; else it[k] = v; }
        if (it.stats && S.session) { S.session.context_tokens = it.stats.context_tokens; renderMeter(); }
        bump(it);
        if (it.type === "tool" && ev.patch.status === "done" && (EDITS.has(it.name) || it.name === "run_command")) H.emit("workspace-touched");
        break;
      }
      case "delta": {
        const it = S.byId.get(ev.id);
        if (!it) break;
        it[ev.field] = (it[ev.field] || "") + ev.text;
        bump(it);
        break;
      }
      case "remove": {
        const i = S.items.findIndex((x) => x.id === ev.id);
        if (i >= 0) S.items.splice(i, 1);
        S.byId.delete(ev.id);
        for (const k of [...S.nodes.keys()]) if (k.startsWith(ev.id + ":")) S.nodes.delete(k);
        S.dirtyAll = true; schedule();
        break;
      }
      case "run": {
        const was = running();
        S.run = ev;
        S.liveDirty = true; schedule();
        renderRun();
        if (was !== running()) { S.dirtyAll = true; H.emit("sessions-changed"); renderQueue(); if (was) H.emit("workspace-touched"); }
        break;
      }
      case "session":
        S.session = ev.meta;
        renderHeader(); renderMeter();
        H.emit("session-meta", ev.meta);
        break;
      case "queue":
        S.queue = ev.queue || [];
        renderQueue(); renderRun();
        break;
    }
  }

  // ---------------------------------------------------------------- turns
  function splitTurns(items) {
    const turns = [];
    let cur = null;
    for (const it of items) {
      if (it.type === "user" || !cur) {
        cur = { key: it.id, user: it.type === "user" ? it : null, items: [] };
        turns.push(cur);
        if (it.type === "user") continue;
      }
      cur.items.push(it);
    }
    return turns;
  }

  function schedule() { if (!frame) frame = requestAnimationFrame(flush); }

  function flush() {
    frame = 0;
    const conv = $("#conversation");
    const turns = splitTurns(S.items);
    const keys = new Set(turns.map((t) => t.key));
    for (const [k, el] of S.turnEls) if (!keys.has(k)) { el.remove(); S.turnEls.delete(k); }
    let prev = null;
    turns.forEach((t, i) => {
      const last = i === turns.length - 1;
      let el = S.turnEls.get(t.key);
      const isNew = !el;
      if (isNew) { el = h("div", { class: "turn" }); el.dataset.key = t.key; S.turnEls.set(t.key, el); }
      const dirty = isNew || S.dirtyAll || (last && S.liveDirty) || (t.user && S.dirty.has(t.user.id)) ||
        t.items.some((it) => S.dirty.has(it.id));
      // A finished turn stays finished, e.g. while a manual compaction runs after it.
      if (dirty) renderTurn(t, el, last && running() && !(t.user && t.user.ended), last);
      const want = prev ? prev.nextSibling : conv.firstChild;
      if (want !== el) conv.insertBefore(el, want);
      prev = el;
    });
    S.dirty.clear(); S.dirtyAll = false; S.liveDirty = false;
    stickScroll();
  }

  /** Reuse a node per (item, role) and update it only when the item changed. */
  function nodeFor(it, role, build, update) {
    const key = `${it.id}:${role}`;
    let node = S.nodes.get(key);
    if (!node) { node = build(it); node._v = -1; S.nodes.set(key, node); }
    if (node._v !== it._v || node._force) { node._force = false; update(node, it); node._v = it._v; }
    return node;
  }

  function finalIndex(items) {
    for (let i = items.length - 1; i >= 0; i--) {
      const it = items[i];
      if (it.type === "tool") return -1;
      if (it.type === "assistant" && it.text) return i;
    }
    return -1;
  }

  function renderTurn(t, el, live, last) {
    const parts = [];
    if (t.user) parts.push(nodeFor(t.user, "user", buildUser, updateUser));
    const fi = finalIndex(t.items);
    const steps = [], outside = [];
    t.items.forEach((it, i) => {
      if (it.type === "assistant") {
        if (i === fi) {
          if (it.thinking) steps.push(nodeFor(it, "think", buildThink, updateThink));
        } else if (it.thinking || it.text) {
          steps.push(nodeFor(it, "step", buildNarration, updateNarration));
        }
      } else if (it.type === "tool") {
        if (it.status === "approval") outside.push(nodeFor(it, "approval", buildApproval, updateApproval));
        else steps.push(nodeFor(it, "step", buildStep, updateStep));
      } else if (it.type === "notice") {
        outside.push(nodeFor(it, "notice", (x) => h("div", { class: "notice " + (x.level || "") }),
          (n, x) => { n.innerHTML = icon(x.level === "error" ? "alert" : "info") + `<span>${MD.esc(x.text || "")}</span>`; }));
      }   // "compact" items (older chats) are not shown: compaction is invisible
    });
    const group = activityNode(t, steps, live, last);
    if (group) parts.push(group);
    parts.push(...outside);
    if (fi >= 0) parts.push(nodeFor(t.items[fi], "answer", buildAnswer, updateAnswer));
    if (!live) { const ch = changesNode(t); if (ch) parts.push(ch); }
    // Replace children only where they differ (keeps scroll position and open state).
    let i = 0;
    for (; i < parts.length; i++) {
      if (el.children[i] !== parts[i]) el.insertBefore(parts[i], el.children[i] || null);
    }
    while (el.children.length > parts.length) el.lastElementChild.remove();
    el.classList.toggle("live", live);
    el.classList.toggle("last", last);
  }

  // ---------------------------------------------------------------- activity line
  function counts(t) {
    const tools = t.items.filter((x) => x.type === "tool");
    const uniq = (arr) => new Set(arr.map((x) => (x.args || {}).path)).size;
    return {
      reads: uniq(tools.filter((x) => x.name === "read_file")),
      searches: tools.filter((x) => ["grep", "find_files", "list_dir"].includes(x.name)).length,
      commands: tools.filter((x) => x.name === "run_command" && x.status !== "denied").length,
      edits: uniq(tools.filter((x) => EDITS.has(x.name) && x.status === "done")),
      tools: tools.length,
    };
  }

  function turnSeconds(t) {
    if (!t.user || !t.user.time) return null;
    let end = t.user.ended;
    if (!end) {                       // older chats: estimate from the last item
      const lastItem = t.items[t.items.length - 1];
      if (!lastItem || !lastItem.time) return null;
      end = lastItem.time;
      const st = lastItem.stats;
      if (st) end += (st.ttft_s || 0) + (st.gen_tokens || 0) / Math.max(1, st.gen_tps || 1);
    }
    return Math.max(0, end - t.user.time);
  }

  function loadingText() {
    const e = S.engine || {};
    if (e.state !== "downloading") return "Loading the model…";
    const name = H.modelLabel ? H.modelLabel(e.model) : H.shortModel(e.model);
    return `Downloading ${name} · ` + (e.download && H.downloadLine ? H.downloadLine(e.download) : "starting…");
  }

  function liveLabel(t) {
    const r = S.run || {};
    const lastItem = t.items[t.items.length - 1];
    switch (r.phase) {
      case "queued": return { text: "Waiting for another agent to finish" };
      case "loading": return { text: loadingText() };
      case "waiting": return { text: "Waiting for the model, it is busy with another chat…" };
      case "prefill":
        return r.total > 1500 ? { text: `Reading context · ${H.num(r.done)} / ${H.num(r.total)} tokens` } : { text: "Thinking…", fun: "think" };
      case "generate":
        return lastItem && lastItem.type === "assistant" && lastItem.text ? { text: "Writing…", fun: "write" } : { text: "Thinking…", fun: "think" };
      case "tool_call": return { text: "Planning the next step…", fun: "work" };
      case "tool": {
        const tool = [...t.items].reverse().find((x) => x.type === "tool" && x.status === "running");
        if (!tool) return { text: "Working…", fun: "work" };
        const L = describeTool(tool, true);
        return { verb: L.verb, target: L.target, mono: L.mono };
      }
      case "approval": return { text: "Waiting for your approval", wait: true };
      case "compact": return { text: "Tidying up the context…" };
      case "vision": return { text: r.of > 1 ? `Looking at image ${r.n} of ${r.of}…` : "Looking at the image…" };
      case "files": return { text: r.of > 1 ? `Reading ${r.of} files…` : "Reading the file…" };
      default: return { text: "Working…", fun: "work" };
    }
  }

  function summaryLabel(t) {
    const c = counts(t);
    const secs = turnSeconds(t);
    const outcome = t.user && t.user.outcome;
    const hasThink = t.items.some((x) => x.type === "assistant" && x.thinking);
    let lead = c.tools ? "Worked" : hasThink ? "Thought" : "Worked";
    const cut = outcome === "stopped" || outcome === "declined" || outcome === "failed";
    if (outcome === "stopped" || outcome === "declined") lead = "Stopped";
    else if (outcome === "failed") lead = "Failed";
    const head = secs != null && secs >= 1 ? `${lead} ${cut ? "after" : "for"} ${H.duration(secs)}` : lead;
    const bits = [];
    if (c.edits) bits.push(`edited ${H.plural(c.edits, "file")}`);
    if (c.commands) bits.push(`ran ${H.plural(c.commands, "command")}`);
    if (c.reads) bits.push(`read ${H.plural(c.reads, "file")}`);
    if (c.searches && bits.length < 3) bits.push(H.plural(c.searches, "search", "searches"));
    return { head, bits: bits.slice(0, 3) };
  }

  function activityNode(t, steps, live, last) {
    const key = t.key + ":activity";
    if (!steps.length && !live) { S.nodes.delete(key); return null; }
    let el = S.nodes.get(key);
    if (!el) {
      el = h("div", { class: "activity" },
        h("button", { class: "a-head", type: "button", "aria-expanded": "false",
          onclick: () => {
            const open = !el.classList.contains("open");
            el.classList.toggle("open", open);
            el.querySelector(".a-head").setAttribute("aria-expanded", String(open));
            if (open) S.expanded.add(t.key); else S.expanded.delete(t.key);
          } }),
        h("div", { class: "a-body" }));
      S.nodes.set(key, el);
    }
    const open = S.expanded.has(t.key);
    el.classList.toggle("open", open);
    el.classList.toggle("live", live);
    el.classList.toggle("empty", !steps.length);
    const head = el.querySelector(".a-head");
    head.setAttribute("aria-expanded", String(open));
    head.textContent = "";
    if (live) {
      const L = liveLabel(t);
      const playful = H.playful();
      const fun = playful && L.fun ? L.fun : null;      // "Stargazing…" instead of a plain "Thinking…"
      const seed = t.user && t.user.time ? t.user.time : 0;
      // Kopernikus waving his wand (the same one all turn long, so he keeps moving)
      const mark = L.wait ? h("span", { class: "a-dot" })
        : playful ? (el._wiz || (el._wiz = H.wizard({ mode: "work", cls: "a-wiz" }))).el
          : h("span", { class: "a-orbit", html: H.orbit() });
      head.append(mark,
        h("span", { class: "a-label" + (fun ? " a-fun" : ""), "data-fun": fun, "data-seed": fun ? seed : null, title: fun ? L.text : null },
          fun ? H.funVerb(fun, seed) + "…" : L.text ? L.text
            : [h("span", { class: "a-verb" }, L.verb + " "), h(L.mono ? "code" : "span", { class: "a-target" }, L.target || "")]));
      const secs = t.user && t.user.time ? Date.now() / 1000 - t.user.time : null;
      head.append(h("span", { class: "a-time", "data-since": t.user ? t.user.time : "" }, secs != null ? H.duration(secs) : ""));
    } else {
      const L = summaryLabel(t);
      head.append(h("span", { class: "a-label" }, h("span", { class: "a-lead" }, L.head),
        L.bits.length ? h("span", { class: "a-bits" }, " · " + L.bits.join(" · ")) : null));
    }
    if (steps.length) head.append(h("span", { class: "chev", html: icon("chevron-right") }));
    const body = el.querySelector(".a-body");
    let i = 0;
    for (; i < steps.length; i++) if (body.children[i] !== steps[i]) body.insertBefore(steps[i], body.children[i] || null);
    while (body.children.length > steps.length) body.lastElementChild.remove();
    return el;
  }

  // The live line follows the download as the status comes in, like the model chip.
  H.refreshLoading = function () {
    if (!running() || !S.run || S.run.phase !== "loading") return;
    const lab = document.querySelector(".activity.live .a-label");
    if (lab) lab.textContent = loadingText();
  };

  setInterval(() => {
    if (!running()) return;
    H.refreshLoading();
    const now = Date.now() / 1000;
    document.querySelectorAll(".activity.live .a-time").forEach((n) => {
      const since = parseFloat(n.dataset.since);
      if (since) n.textContent = H.duration(now - since);
      if (since && H.playful()) H.dragon.maybe(now - since, String(since));     // now and then, in a long turn
    });
    document.querySelectorAll(".activity.live .a-fun").forEach((n) => {
      const word = H.funVerb(n.dataset.fun, parseFloat(n.dataset.seed) || 0) + "…";
      if (n.textContent !== word) n.textContent = word;
    });
  }, 1000);

  // ---------------------------------------------------------------- items
  function buildUser(it) { return h("div", { class: "msg user" }); }
  function updateUser(el, it) {
    if (el.dataset.built) return;     // the text never changes; later patches only add times
    el.dataset.built = "1";
    const task = S.session && S.session.kind === "agent" && S.items.find((x) => x.type === "user") === it;
    el.classList.toggle("task", !!task);
    if (it.steered) el.append(h("div", { class: "msg-label" }, icon("corner"), "Sent while working"));
    if (it.images && it.images.length) {
      el.append(h("div", { class: "u-images" }, ...it.images.map((img) => {
        const url = CFG.api + img.url;
        return h("button", { class: "u-image", type: "button", title: img.name,
          onclick: () => (vscode ? vscode.postMessage({ type: "openExternal", url }) : window.open(url, "_blank", "noopener")) },
        h("img", { src: url, alt: img.name, loading: "lazy" }));
      })));
    }
    if (it.files && it.files.length) {
      el.append(h("div", { class: "u-files" }, ...it.files.map((f) => {
        const url = CFG.api + f.url;
        return h("a", { class: "u-file", href: url, download: f.name, title: `Download ${f.name}`,
          onclick: (e) => { if (vscode) { e.preventDefault(); vscode.postMessage({ type: "openExternal", url }); } } },
        h("span", { class: "af-icon", html: H.fileIcon ? H.fileIcon(f.name) : icon("file") }),
        h("span", { class: "af-text" }, h("span", { class: "af-name" }, f.name), f.size != null ? h("span", { class: "af-size" }, H.fmtBytes(f.size)) : null));
      })));
    }
    const bubble = h("div", { class: "bubble" }, it.text);
    if (task) el.append(h("div", { class: "msg-label" }, icon("bot"), "Task"));
    if (it.text) el.append(bubble);
    el.append(h("div", { class: "u-foot" },
      h("span", { class: "m-time" }, H.clock(it.time)),
      it.text ? h("button", { class: "mini", type: "button", title: "Copy", html: icon("copy"),
        onclick: () => copyText(it.text) }) : null));
    const measure = (tries) => requestAnimationFrame(() => {
      if (bubble.clientWidth < 60) { if (tries > 0) measure(tries - 1); return; }   // not laid out yet
      if (bubble.scrollHeight > 260 && !bubble.classList.contains("clamp-done")) {
        bubble.classList.add("clamped");
        const more = h("button", { class: "more", type: "button", onclick: () => {
          const c = bubble.classList.toggle("clamped");
          more.textContent = c ? "Show more" : "Show less";
        } }, "Show more");
        bubble.classList.add("clamp-done");
        el.append(more);
      }
    });
    measure(20);
  }

  function buildThink() {
    return h("details", { class: "step think" }, h("summary", {}, h("span", { class: "s-icon", html: icon("spark") }), h("span", { class: "s-text" })),
      h("div", { class: "think-body" }));
  }
  function updateThink(el, it) {
    const live = it.streaming && !it.text;
    el.querySelector(".s-text").textContent = live ? "Thinking…" : "Thought";
    const body = el.querySelector(".think-body");
    body.textContent = it.thinking || "";
    if (live && el.open) body.scrollTop = body.scrollHeight;
  }

  function buildNarration() { return h("div", { class: "step narration" }); }
  function updateNarration(el, it) {
    el.textContent = "";
    if (it.thinking) {
      const d = buildThink(); updateThink(d, it); el.append(d);
    }
    if (it.text) el.append(h("div", { class: "md small", html: MD.render(it.text) }));
  }

  function rel(path) {
    const ws = S.session ? S.session.workspace.replace(/\/$/, "") + "/" : "";
    return path && ws && path.startsWith(ws) ? path.slice(ws.length) : path;
  }

  function describeTool(it, live) {
    const a = it.args || {};
    const done = !live && it.status === "done";
    switch (it.name) {
      case "list_dir": return { icon: "folder", verb: live ? "Listing" : "Listed", target: a.path || "." };
      case "find_files": return { icon: "search", verb: live ? "Finding" : "Found", target: a.pattern || "" };
      case "read_file": return { icon: "file", verb: live ? "Reading" : "Read", target: rel(a.path), file: true };
      case "grep": return { icon: "search", verb: live ? "Searching for" : "Searched for",
        target: `“${a.pattern || ""}”` + (a.path && a.path !== "." ? ` in ${a.path}` : "") };
      case "edit_file": return { icon: "pencil", verb: live ? "Editing" : done ? "Edited" : "Edit", target: rel(a.path), file: true };
      case "write_file": return { icon: "file-plus", verb: live ? "Writing" : done ? (it.created ? "Created" : "Wrote") : "Write", target: rel(a.path), file: true };
      case "run_command": return { icon: "terminal", verb: live ? "Running" : "Ran", target: a.command || "", mono: true };
      default: return { icon: "tool", verb: it.name || "Tool", target: JSON.stringify(a) };
    }
  }
  H.describeTool = describeTool;

  function detailHtml(d) {
    if (!d) return "";
    const m = /^\+(\d+) −(\d+)$/.exec(d);
    if (m) return `<span class="add">+${m[1]}</span> <span class="del">−${m[2]}</span>`;
    return MD.esc(d);
  }

  H.diffNode = function diffNode(diff, limit = 800) {
    const box = h("div", { class: "diff" });
    let n = 0;
    for (const line of (diff || "").split("\n")) {
      if (!line || line.startsWith("---") || line.startsWith("+++") || line.startsWith("diff --git") || line.startsWith("index ")) continue;
      if (++n > limit) { box.append(h("div", { class: "h" }, "… (cut)")); break; }
      const cls = line.startsWith("@@") ? "h" : line[0] === "+" ? "a" : line[0] === "-" ? "d" : "";
      box.append(h("div", { class: cls }, line));
    }
    return box;
  };

  function openFileTarget(it) {
    const a = it.args || {};
    const abs = it.path || (S.session && a.path ? (a.path.startsWith("/") ? a.path : S.session.workspace + "/" + a.path) : null);
    if (!abs) return;
    if (vscode) { vscode.postMessage({ type: "openFile", path: abs, line: it.line || 1 }); return; }
    if (H.preview && S.session) H.preview.openFile(S.session.workspace, rel(abs), it.line);
  }

  function buildStep() { return h("div", { class: "step tool" }); }
  function updateStep(el, it) {
    const L = describeTool(it, it.status === "running" || it.status === "pending");
    const hasBody = !!(it.output || it.diff || (it.name === "run_command" && (it.args || {}).command) ||
      (it.status === "error" && it.detail));
    const open = el.dataset.user === "open";
    el.className = `step tool ${it.status || ""}${open ? " open" : ""}`;
    el.textContent = "";
    const state = ["pending", "running"].includes(it.status) ? '<span class="spin"></span>'
      : it.status === "error" ? icon("alert", "err") : it.status === "denied" ? icon("x") : "";
    const target = h(L.mono ? "code" : "span", { class: "s-target" + (L.file ? " link" : ""), title: L.target || "" }, L.target || "");
    if (L.file) target.addEventListener("click", (e) => { e.stopPropagation(); openFileTarget(it); });
    const head = h("button", { class: "s-head", type: "button", disabled: !hasBody,
      onclick: () => { el.dataset.user = el.classList.contains("open") ? "closed" : "open"; updateStep(el, it); } },
    h("span", { class: "s-icon", html: icon(L.icon) }),
    h("span", { class: "s-verb" }, L.verb), target,
    h("span", { class: "s-detail" + (it.exit_code ? " warn" : ""), html: it.status === "interrupted" ? "Interrupted" : detailHtml(it.detail) }),
    h("span", { class: "s-state", html: state }));
    el.append(head);
    if (open && hasBody) {
      const body = h("div", { class: "s-body" });
      if (it.name === "run_command") body.append(h("div", { class: "cmd" }, (it.args || {}).command || ""));
      if (it.diff) body.append(H.diffNode(it.diff));
      if (it.output && !it.diff) body.append(h("pre", {}, it.output));
      else if (it.status === "error" && it.detail && !it.diff && !it.output) body.append(h("pre", {}, it.detail));
      el.append(body);
    }
  }

  function buildApproval() { return h("div", { class: "approval" }); }
  function updateApproval(el, it) {
    el.textContent = "";
    const a = it.args || {};
    const created = it.name === "write_file" && (!it.diff || /^@@ -0,0 /m.test(it.diff));
    const q = it.name === "run_command" ? "Run this command?"
      : it.name === "edit_file" ? "Apply this edit?" : created ? "Create this file?" : "Overwrite this file?";
    el.append(h("div", { class: "ap-head" }, h("span", { class: "ap-icon", html: icon("shield") }), h("span", { class: "ap-q" }, q),
      it.name !== "run_command" ? h("span", { class: "ap-path link", onclick: () => openFileTarget(it) }, rel(a.path || "")) : null));
    if (it.name === "run_command") el.append(h("div", { class: "cmd" }, a.command || ""));
    else if (it.diff) el.append(H.diffNode(it.diff, 400));
    else if (it.name === "write_file") el.append(h("pre", { class: "ap-pre" }, a.content || ""));
    if (it.reasons && it.reasons.length) {
      el.append(h("div", { class: "ap-reasons" }, icon("alert"),
        h("span", {}, it.reasons.join(" · ") + ". This always needs your approval, even in Approve for me.")));
    }
    el.append(h("div", { class: "ap-actions" },
      h("button", { class: "btn ghost", type: "button", title: "Stop here and tell Kopernikus what to do instead", onclick: () => approve(it, "deny") }, "No"),
      h("span", { class: "grow" }),
      it.allow_label ? h("button", { class: "btn", type: "button", onclick: () => approve(it, "always") }, codeLabel(it.allow_label)) : null,
      h("button", { class: "btn primary", type: "button", onclick: () => approve(it, "allow") }, "Allow")));
  }

  /** "Always allow `npm test`" -> text with the backticked part as code. */
  function codeLabel(text) {
    return String(text).split("`").map((part, i) => (i % 2 ? h("code", { class: "btn-code" }, part) : part));
  }

  async function approve(it, decision) {
    try { await api("POST", `/api/sessions/${S.sid}/approve`, { item_id: it.id, decision }); }
    catch (e) { toast(e.message, "error"); }
  }

  function statsText(st) {
    if (!st) return "";
    return `${H.secs(st.gen_tps)} tok/s · first token after ${H.secs(st.ttft_s)} s`;
  }

  function copyText(text) {
    navigator.clipboard.writeText(text || "").then(() => toast("Copied"), () => toast("Could not copy", "error"));
  }

  function buildAnswer() {
    return h("div", { class: "msg assistant" }, h("div", { class: "md" }),
      h("div", { class: "a-foot" },
        h("button", { class: "mini", type: "button", title: "Copy answer", html: icon("copy"),
          onclick: (e) => {
            const it = S.byId.get(e.currentTarget.closest(".msg").dataset.id);
            copyText(it ? it.text : "");
          } }),
        h("span", { class: "m-time" }),
        h("span", { class: "a-stats" })));
  }
  function updateAnswer(el, it) {
    el.dataset.id = it.id;
    const md = el.querySelector(".md");
    md.innerHTML = MD.render(it.text || "");
    md.classList.toggle("caret", !!it.streaming);
    el.classList.toggle("streaming", !!it.streaming);
    el.querySelector(".m-time").textContent = it.streaming ? "" : H.clock(it.time);
    el.querySelector(".a-stats").textContent = it.streaming ? "" : (it.stopped ? "Stopped · " : "") + statsText(it.stats);
  }

  function changesNode(t) {
    const files = new Map();
    for (const it of t.items) {
      if (it.type !== "tool" || !EDITS.has(it.name) || it.status !== "done") continue;
      const p = rel((it.args || {}).path || it.path || "");
      const f = files.get(p) || { path: p, add: 0, del: 0, created: false, diffs: [], item: it };
      const m = /^\+(\d+) −(\d+)$/.exec(it.detail || "");
      const n = /^new, (\d+)/.exec(it.detail || "");
      if (m) { f.add += +m[1]; f.del += +m[2]; } else if (n) { f.add += +n[1]; f.created = true; }
      if (it.diff) f.diffs.push(it.diff);
      files.set(p, f);
    }
    const key = t.key + ":changes";
    if (!files.size) { S.nodes.delete(key); return null; }
    const sig = [...files.values()].map((f) => `${f.path}${f.add}${f.del}`).join("|");
    let el = S.nodes.get(key);
    if (el && el.dataset.sig === sig) return el;
    el = h("div", { class: "changes" });
    el.dataset.sig = sig;
    const total = [...files.values()].reduce((a, f) => [a[0] + f.add, a[1] + f.del], [0, 0]);
    el.append(h("div", { class: "ch-head" }, h("span", { html: icon("files") }),
      h("span", { class: "ch-title" }, `${H.plural(files.size, "file")} changed`),
      h("span", { class: "add" }, `+${total[0]}`), h("span", { class: "del" }, `−${total[1]}`),
      h("span", { class: "grow" }),
      !VS ? h("button", { class: "link-btn", type: "button", onclick: () => H.showPanel && H.showPanel("git") }, "Review in Source Control") : null));
    for (const f of files.values()) {
      const row = h("div", { class: "ch-row" });
      const head = h("button", { class: "ch-file", type: "button", onclick: () => row.classList.toggle("open") },
        h("span", { class: "ch-code " + (f.created ? "A" : "M") }, f.created ? "A" : "M"),
        h("span", { class: "ch-name" }, H.base(f.path)), h("span", { class: "ch-dir" }, H.dir(f.path)),
        h("span", { class: "grow" }),
        h("span", { class: "add" }, `+${f.add}`), f.del ? h("span", { class: "del" }, `−${f.del}`) : null,
        h("span", { class: "chev", html: icon("chevron-right") }));
      row.append(head, h("div", { class: "ch-diff" }, ...f.diffs.map((d) => H.diffNode(d))));
      el.append(row);
    }
    S.nodes.set(key, el);
    return el;
  }

  // ---------------------------------------------------------------- header
  const MODES = {
    ask: { label: "Read only", icon: "eye", text: "Reads freely. Asks before every edit and command." },
    edits: { label: "Auto-edit", icon: "pencil", text: "Edits files on its own. Asks before running commands." },
    all: { label: "Approve for me", icon: "zap", text: "Edits files and runs commands on its own. Risky actions still ask." },
  };
  H.MODES = MODES;
  H.GUARD_LABELS = {
    delete: "Deleting files", discard: "Discarding changes or rewriting git history", push: "Pushing to a remote",
    install: "Installing packages or downloading", sudo: "Commands with administrator rights (sudo)",
    outside: "Writing outside the project folder",
  };

  function renderHeader() {
    const s = S.session;
    const title = $("#session-title");
    if (title.contentEditable !== "true") title.textContent = s ? s.title : VS ? "Kopernikus" : "New chat";
    const crumbs = $("#crumbs");
    crumbs.textContent = "";
    const ws = s ? s.workspace : (VS && CFG.workspace) || (S.project || "");
    if (s && s.kind === "agent") {
      crumbs.append(h("button", { class: "crumb link", type: "button", onclick: () => H.setView("agents") }, icon("bot"), "Agents"));
    } else if (ws) {
      crumbs.append(h("button", { class: "crumb link", type: "button", title: H.tildify(ws),
        onclick: () => (VS ? null : H.showPanel("files", ws)) }, icon("folder"), H.base(ws)));
      if (S.branch && S.branch.ws === ws && S.branch.name) crumbs.append(h("span", { class: "crumb" }, icon("branch"), S.branch.name));
    }
    document.title = s ? `${s.title} · Kopernikus` : "Kopernikus";
    renderBar();
    renderMeter();
  }
  H.renderHeader = renderHeader;

  /** The settings a new message would use: the chat's, or the defaults for a new chat. */
  function current(key) {
    if (S.session) return key === "effort" ? effortOf(S.session.settings) : S.session.settings[key];
    return (S.config || {})[key];
  }
  function effortOf(st) {
    if (!st) return "off";
    return st.effort || (st.thinking ? "high" : "off");
  }
  H.currentSetting = current;

  function renderBar() {
    const approval = current("approval") || "ask";
    const m = MODES[approval] || MODES.ask;
    const mode = $("#mode");
    mode.className = "cb-pill mode-" + approval;
    mode.innerHTML = icon(m.icon) + `<span>${m.label}</span>` + icon("chevron-down");
    const ws = S.session ? S.session.workspace : (VS && CFG.workspace) || S.project || "";
    const row = $("#ws-row");
    row.textContent = "";
    if (ws) {
      row.append(h("button", { class: "ws-btn", type: "button", title: H.tildify(ws),
        onclick: () => (VS ? null : H.showPanel("files", ws)) }, icon("folder"), h("span", {}, H.base(ws))));
      if (S.branch && S.branch.ws === ws && S.branch.name) {
        row.append(h("button", { class: "ws-btn", type: "button", title: "Branch",
          onclick: () => (VS ? null : H.showPanel("git")) }, icon("branch"), h("span", {}, S.branch.name)));
      }
    }
    if (H.renderModelChip) H.renderModelChip();
  }
  H.renderBar = renderBar;

  /** Change a setting of this chat, or the default for new chats when none is open. */
  async function patchSettings(patch) {
    try {
      if (S.sid) await api("PATCH", "/api/sessions/" + S.sid, { settings: patch });
      else { S.config = await api("PATCH", "/api/config", patch); renderBar(); }
    } catch (e) { toast(e.message, "error"); }
  }
  H.patchSettings = patchSettings;

  function openModeMenu() {
    if ($("#layer .popover") && $("#layer .popover").dataset.anchor === "mode") { H.closeLayer(); return; }
    const cur = current("approval") || "ask";
    const cfg = S.config || {};
    const guards = (cfg.always_ask || []).map((g) => H.GUARD_LABELS[g] || g);
    const items = Object.entries(MODES).map(([k, m]) => H.popItem({
      label: m.label, sub: m.text + (k === "ask" && cfg.auto_allow_readonly ? " Read-only commands run without asking." : ""),
      icon: m.icon, checked: k === cur,
      onclick: () => patchSettings({ approval: k }),
    }));
    const note = h("div", { class: "pop-note" },
      guards.length ? [h("b", {}, "Always asks first: "), guards.join(", ").toLowerCase() + ". "] : "No actions are guarded. ",
      VS ? null : h("button", { class: "link-btn", type: "button", onclick: () => { H.closeLayer(); H.setView("settings", "permissions"); } }, "Safety rules…"));
    H.popover($("#mode"), [h("div", { class: "pop-label" }, S.session ? "Permissions for this chat" : "Permissions for new chats"),
      ...items, h("div", { class: "pop-sep" }), note], { above: true, width: 340 });
  }

  function startRename() {
    if (!S.session) return;
    const el = $("#session-title");
    el.contentEditable = "true";
    el.focus();
    document.getSelection().selectAllChildren(el);
    const finish = async (save) => {
      el.contentEditable = "false";
      el.removeEventListener("keydown", onKey);
      el.removeEventListener("blur", onBlur);
      const title = el.textContent.trim();
      if (save && title && S.session && title !== S.session.title) {
        try { await api("PATCH", "/api/sessions/" + S.sid, { title }); H.emit("sessions-changed"); }
        catch (e) { toast(e.message, "error"); }
      }
      renderHeader();
    };
    const onKey = (e) => { if (e.key === "Enter") { e.preventDefault(); finish(true); } if (e.key === "Escape") { e.stopPropagation(); finish(false); } };
    const onBlur = () => finish(true);
    el.addEventListener("keydown", onKey);
    el.addEventListener("blur", onBlur);
  }

  // ---------------------------------------------------------------- run state, composer
  const input = () => $("#input");

  function renderRun() {
    const busy = running();
    const send = $("#send");
    const hasText = !!input().value.trim() || S.pending.length > 0;
    const mode = busy && !hasText ? (S.stopping ? "stopping" : "stop") : busy ? "steer" : "send";
    send.dataset.mode = mode;
    send.className = "send " + mode;
    send.innerHTML = mode === "stopping" ? '<span class="spin"></span>' : icon(mode === "stop" ? "stop" : "arrow-up");
    send.title = mode === "stop" ? "Stop (Esc)" : mode === "stopping" ? "Stopping…" : mode === "steer" ? "Send now: Kopernikus reads it right away (Enter)" : "Send (Enter)";
    send.disabled = (mode === "send" && !hasText) || mode === "stopping";
    $("#queue-btn").classList.toggle("hidden", mode !== "steer");
    const hint = $("#hint");
    if (busy && hasText) hint.innerHTML = "<kbd>Enter</kbd> send now · <kbd>Tab</kbd> queue";
    else if (busy) hint.innerHTML = S.stopping ? "Stopping…" : "<kbd>Esc</kbd> stop";
    else hint.textContent = "";
    input().placeholder = busy ? "Steer Kopernikus, or queue a follow-up…" : S.session || VS ? "Ask Kopernikus anything…" : "Ask Kopernikus to do something in a project…";
    renderMeter();
  }
  H.renderRun = renderRun;

  function renderMeter() {
    const ctx = $("#context");
    const used = S.session ? S.session.context_tokens || 0 : 0;
    const limit = (S.config && S.config.max_context) || 65536;
    const pct = Math.min(100, (100 * used) / limit);
    ctx.classList.toggle("hidden", !S.session || pct < 40);
    const C = 2 * Math.PI * 7.5;
    const fg = ctx.querySelector("circle.fg");
    fg.style.strokeDasharray = `${(C * pct) / 100} ${C}`;
    const at = 100 * ((S.config && S.config.compact_at) || 0.8);
    ctx.classList.toggle("warn", pct >= at - 15 && pct < 90);
    ctx.classList.toggle("full", pct >= 90);
    const limitText = limit % 1024 === 0 ? `${limit / 1024}k` : H.kTok(limit);
    ctx.querySelector(".ctx-text").textContent = `${H.kTok(used)} / ${limitText}`;
    ctx.title = `Context window: ${H.num(used)} of ${H.num(limit)} tokens used. Click for details.`;
  }
  H.renderMeter = renderMeter;

  // ---------------------------------------------------------------- memory meter
  const gb = (v) => (Math.round(v * 10) / 10).toLocaleString("en-US", { maximumFractionDigits: v >= 100 ? 0 : 1 });
  function memParts() {
    const m = S.memory, total = m.total_gb || 1;
    const mine = Math.min(m.app_gb || 0, m.used_gb), other = Math.max(0, m.used_gb - mine);
    return { m, total, mine, other, free: Math.max(0, total - m.used_gb), share: m.used_gb / total };
  }
  function fillBar(bar, p) {
    bar.querySelector(".mine").style.width = (100 * p.mine / p.total) + "%";
    bar.querySelector(".other").style.width = (100 * p.other / p.total) + "%";
  }
  function renderMemory() {
    const btn = $("#memory");
    if (!btn) return;
    const on = !!(S.config || {}).show_memory && !!S.memory;
    btn.classList.toggle("hidden", !on);
    if (!on) return;
    const p = memParts();
    fillBar(btn.querySelector(".mem-bar"), p);
    btn.querySelector(".mem-text").textContent = `${gb(p.m.used_gb)}/${gb(p.total)} GB`;
    btn.querySelector(".mem-pct").textContent = `${Math.round(100 * p.share)}%`;
    btn.classList.toggle("warn", p.share >= 0.85 && p.share < 0.95);
    btn.classList.toggle("full", p.share >= 0.95);
    btn.title = `This computer uses ${gb(p.m.used_gb)} of ${gb(p.total)} GB of memory, Kopernikus ${gb(p.mine)} GB. Click for details.`;
    const open = $("#layer .mem-pop");
    if (open) fillPop(open, p);
  }
  H.renderMemory = renderMemory;

  function fillPop(pop, p) {
    const e = S.engine || {};
    fillBar(pop.querySelector(".mem-bar"), p);
    pop.querySelector(".ctx-nums").textContent = `${gb(p.m.used_gb)} of ${gb(p.total)} GB used · ${Math.round(100 * p.share)}%`;
    pop.querySelector(".v-mine").textContent = `${gb(p.mine)} GB` + (e.state === "ready" && e.memory_gb ? ` · the model ${gb(e.memory_gb)} GB` : "");
    pop.querySelector(".v-other").textContent = `${gb(p.other)} GB`;
    pop.querySelector(".v-free").textContent = `${gb(p.free)} GB`;
    const unload = pop.querySelector(".mem-unload");
    unload.disabled = e.state !== "ready" || !!e.busy;
    unload.title = e.busy ? "Wait until Kopernikus is done" : e.state === "ready" ? "" : "No model is loaded";
  }

  function openMemoryInfo() {
    if (!S.memory) return;
    const cfg = S.config || {};
    const legend = (cls, label, val) => h("div", { class: "mem-row" }, h("span", { class: "mem-key " + cls }), h("span", { class: "grow" }, label), h("span", { class: val }));
    const mins = cfg.idle_unload_minutes;
    const pop = h("div", { class: "ctx-pop mem-pop" },
      h("div", { class: "ctx-title" }, "Memory"),
      h("div", { class: "mem-bar big" }, h("i", { class: "mine" }), h("i", { class: "other" })),
      h("div", { class: "ctx-nums" }),
      legend("mine", "Kopernikus", "v-mine"), legend("other", "Other apps and the system", "v-other"), legend("free", "Free", "v-free"),
      h("p", {}, mins ? `The model frees its memory after ${mins} minutes without use and loads again with your next message.` : "The model stays in memory until you free it."),
      h("div", { class: "ctx-actions" },
        h("button", { class: "btn mem-unload", type: "button", onclick: async () => {
          try { await api("POST", "/api/models/unload"); toast("The model's memory is free"); await H.pollStatus(); } catch (err) { toast(err.message, "error"); }
        } }, "Free model memory"),
        h("button", { class: "btn ghost", type: "button", onclick: async () => {
          H.closeLayer();
          try { S.config = await api("PATCH", "/api/config", { show_memory: false }); renderMemory(); } catch (err) { toast(err.message, "error"); }
        } }, "Hide")));
    fillPop(pop, memParts());
    H.popover($("#memory"), pop, { align: "right", above: true, width: 320 });
  }

  function openContextInfo() {
    if (!S.session) return;
    const used = S.session.context_tokens || 0;
    const cfg = S.config || {};
    const limit = cfg.max_context || 65536;
    const pct = Math.round((100 * used) / limit);
    const at = Math.round(100 * (cfg.compact_at || 0.8));
    const n = S.session.compactions || 0;
    const canCompact = !running() && used >= 3000;
    const body = h("div", { class: "ctx-pop" },
      h("div", { class: "ctx-title" }, "Context window"),
      h("div", { class: "ctx-bar" }, h("i", { style: { width: Math.min(100, pct) + "%" } }), h("b", { style: { left: at + "%" }, title: `Auto-compact at ${at}%` })),
      h("div", { class: "ctx-nums" }, `${H.num(used)} of ${H.num(limit)} tokens · ${pct}%`),
      h("p", {}, "Everything the model sees in this chat counts: your messages, its replies, the files it read and command output."),
      h("p", {}, cfg.auto_compact !== false
        ? "You don't need to do anything: while you read, Kopernikus tidies the context in the background. It clears old tool output and, when needed, keeps a summary of earlier work. Recent work stays word for word."
        : "Automatic tidying is off. When the window is full, compact it here or start a new chat."),
      n ? h("p", { class: "muted" }, `Tidied ${n === 1 ? "once" : n + " times"} in this chat.`) : null,
      h("div", { class: "ctx-actions" },
        h("button", { class: "btn primary", type: "button", disabled: !canCompact, title: canCompact ? "" : running() ? "Wait until Kopernikus is done" : "Not enough context yet",
          onclick: () => { H.closeLayer(); compactNow(); } }, icon("compress"), "Compact now"),
        VS ? null : h("button", { class: "btn ghost", type: "button", onclick: () => { H.closeLayer(); H.setView("settings", "model"); } }, "Settings")));
    H.popover($("#context"), body, { align: "right", above: true, width: 340 });
  }

  async function compactNow() {
    if (!S.sid) return;
    try { await api("POST", `/api/sessions/${S.sid}/compact`); S.stick = true; }
    catch (e) { toast(e.message, "error"); }
  }

  function autosize() {
    const t = input();
    t.style.height = "auto";
    t.style.height = Math.min(t.scrollHeight, window.innerHeight * 0.4) + "px";
    renderRun();
    renderSlash();
  }
  H.autosize = autosize;

  H.insertText = function insertText(text) {
    const t = input();
    t.value = (t.value ? t.value.replace(/\s*$/, t.value.trim() ? " " : "") : "") + text;
    autosize();
    t.focus();
    t.setSelectionRange(t.value.length, t.value.length);
  };

  const SLASH = [
    { cmd: "/compact", text: "Compact the context of this chat now" },
    { cmd: "/new", text: "Start a new chat" },
    { cmd: "/stop", text: "Stop Kopernikus" },
  ];
  let slashSel = 0;
  function slashMatches() {
    const v = input().value;
    if (!/^\/\w*$/.test(v)) return [];
    return SLASH.filter((s) => s.cmd.startsWith(v));
  }
  function renderSlash() {
    const box = $("#slash");
    const m = slashMatches();
    box.textContent = "";
    box.classList.toggle("show", m.length > 0);
    slashSel = Math.min(slashSel, Math.max(0, m.length - 1));
    m.forEach((s, i) => box.append(h("button", { class: "slash-item" + (i === slashSel ? " sel" : ""), type: "button",
      onmousedown: (e) => { e.preventDefault(); runSlash(s.cmd); } }, h("b", {}, s.cmd), h("span", {}, s.text))));
  }
  function runSlash(cmd) {
    input().value = "";
    autosize();
    if (cmd === "/compact") compactNow();
    else if (cmd === "/new") H.newChat();
    else if (cmd === "/stop") stop();
  }

  // ---------------------------------------------------------------- attachments
  // Images go to the model's image reader; any other file goes in as text (see files.py
  // on the server). Files can be pasted, picked with +, or dropped anywhere on the chat.
  const IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];
  const MAX_ATTACH = 10, MAX_IMAGES = 4;
  S.pending = [];               // for the next message: {kind: image|file|path, file, url, name, size, path}

  function addFiles(files) {
    for (const f of files) {
      const image = IMAGE_TYPES.includes(f.type);
      if (S.pending.length >= MAX_ATTACH) { toast(`Up to ${MAX_ATTACH} attachments per message`, "error"); break; }
      if (image && S.pending.filter((p) => p.kind === "image").length >= MAX_IMAGES) { toast(`Up to ${MAX_IMAGES} images per message`, "error"); continue; }
      if (f.size > (image ? 20e6 : 50e6)) { toast(`${f.name || "The file"} is larger than ${image ? 20 : 50} MB`, "error"); continue; }
      if (!f.size) { toast(`${f.name || "The file"} is empty`, "error"); continue; }
      S.pending.push(image ? { kind: "image", file: f, url: URL.createObjectURL(f), name: f.name || "pasted image" }
        : { kind: "file", file: f, name: f.name || "file", size: f.size });
    }
    renderAttachments();
    if (S.engine && S.engine.vision === false && S.pending.some((p) => p.kind === "image")) {
      toast("This model cannot look at images; they will be mentioned to it by name only.");
    }
  }
  H.addFiles = addFiles;
  H.addImages = addFiles;

  // Files given by path (dropped from VS Code's explorer): inside the chat's project they
  // become mentions, files elsewhere are attached by the server.
  function addPaths(paths) {
    const root = ((S.session && S.session.workspace) || CFG.workspace || "").replace(/\/+$/, "");
    for (const p of paths) {
      if (root && (p === root || p.startsWith(root + "/"))) { H.mention(p.slice(root.length + 1) || "."); continue; }
      if (S.pending.length >= MAX_ATTACH) { toast(`Up to ${MAX_ATTACH} attachments per message`, "error"); break; }
      S.pending.push({ kind: "path", path: p, name: p.split("/").pop() || p });
    }
    renderAttachments();
  }

  function renderAttachments() {
    const box = $("#attachments");
    box.textContent = "";
    box.classList.toggle("show", S.pending.length > 0);
    S.pending.forEach((p, i) => {
      const remove = h("button", { class: "att-x", type: "button", title: "Remove", "aria-label": `Remove ${p.name}`,
        onclick: () => { if (p.url) URL.revokeObjectURL(p.url); S.pending.splice(i, 1); renderAttachments(); } }, icon("x"));
      box.append(p.kind === "image"
        ? h("div", { class: "att", title: p.name }, h("img", { src: p.url, alt: p.name }), remove)
        : h("div", { class: "att file", title: p.path || p.name },
          h("span", { class: "af-icon", html: H.fileIcon ? H.fileIcon(p.name) : icon("file") }),
          h("span", { class: "af-text" }, h("span", { class: "af-name" }, p.name),
            h("span", { class: "af-size" }, p.size != null ? H.fmtBytes(p.size) : "From this computer")),
          remove));
    });
    renderRun();
  }

  async function uploadPending() {
    const ids = [];
    for (const p of S.pending) {
      if (p.kind === "path") {
        ids.push((await api("POST", `/api/sessions/${S.sid}/attachments/path`, { path: p.path })).id);
        continue;
      }
      const res = await fetch(`${CFG.api}/api/sessions/${S.sid}/attachments`, {
        method: "POST", body: p.file,
        headers: Object.assign({ "Content-Type": p.file.type || "application/octet-stream", "X-Filename": encodeURIComponent(p.name).slice(0, 200) }, H.auth),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(`${p.name}: ${data.error || `upload failed (${res.status})`}`);
      ids.push(data.id);
    }
    return ids;
  }

  // ---- dropping files anywhere on the chat
  const DRAG_TYPES = ["Files", "text/uri-list", "application/vnd.code.uri-list", "text/x-kopernikus-path"];
  const dragsFiles = (e) => [...((e.dataTransfer && e.dataTransfer.types) || [])].some((t) => DRAG_TYPES.includes(t));

  function droppedPaths(dt) {
    const raw = dt.getData("application/vnd.code.uri-list") || dt.getData("text/uri-list") || "";
    return raw.split(/\r?\n/).map((x) => x.trim()).filter((x) => x.startsWith("file://")).map((u) => {
      try { return decodeURIComponent(new URL(u).pathname); } catch { return null; }
    }).filter(Boolean);
  }

  function onDrop(e) {
    const dt = e.dataTransfer;
    const own = dt.getData("text/x-kopernikus-path");      // a row from the file explorer
    if (own) {
      try { const [rel, dir] = JSON.parse(own); H.mention(rel, dir); } catch { /* not ours */ }
      return;
    }
    const items = [...(dt.items || [])].filter((it) => it.kind === "file");
    const entries = items.map((it) => (it.webkitGetAsEntry ? it.webkitGetAsEntry() : null));
    const files = [...dt.files];
    const folders = files.filter((f, i) => entries[i] && entries[i].isDirectory);
    if (folders.length) toast("Folders cannot be attached. Drop the files inside, or mention the folder from the file explorer.", "error");
    const plain = files.filter((f) => !folders.includes(f));
    if (plain.length) addFiles(plain);
    else if (!files.length) {
      const paths = droppedPaths(dt);
      if (paths.length) addPaths(paths);
    }
    input().focus();
  }

  async function submit(textArg, forceMode) {
    const t = input();
    const text = (typeof textArg === "string" ? textArg : t.value).trim();
    const withImages = typeof textArg !== "string" && S.pending.length > 0;
    if (!text && !withImages) { if (running()) stop(); return; }
    const sl = SLASH.find((s) => s.cmd === text);
    if (sl && !withImages) { runSlash(sl.cmd); return; }
    if (!withImages && typeof textArg !== "string" && H.secret && H.secret(text)) {     // a hidden one
      t.value = ""; autosize(); renderRun();
      return;
    }
    try {
      if (!S.sid) {
        const ws = await H.workspaceForNewChat();
        if (!ws) return;
        await H.createSession(ws);
      }
      const mode = forceMode || (running() ? "queue" : "auto");
      const attachments = withImages ? await uploadPending() : [];
      if (typeof textArg !== "string") {
        t.value = ""; autosize();
        if (withImages) { S.pending.forEach((p) => p.url && URL.revokeObjectURL(p.url)); S.pending = []; renderAttachments(); }
      }
      S.stick = true;
      const thought = running();
      if (H.isThanks && H.isThanks(text)) H.hearts($("#composer"));
      const r = await api("POST", `/api/sessions/${S.sid}/messages`, { text, mode, attachments });
      if (thought && r && r.started) reconnect();     // the page was behind: catch up
    } catch (e) {
      if (typeof textArg !== "string" && !t.value) { t.value = text; autosize(); }
      toast(e.message, "error");
    }
  }
  H.submit = submit;

  // Stop always ends in a stopped chat: the server waits for the run and, if a step does
  // not listen, lets it go; a run the page only thought was going on is cleared here.
  async function stop() {
    if (!S.sid || S.stopping) return;
    const id = S.sid;
    S.stopping = true; renderRun();
    try {
      const r = await api("POST", `/api/sessions/${id}/stop`);
      if (S.sid === id && r && r.running === false && running()) {
        S.run = { state: "idle" }; S.dirtyAll = true; schedule();
        renderQueue(); H.emit("sessions-changed");
        reconnect();
      }
    } catch (e) {
      if (/^Not found/.test(e.message)) { H.openSession(null); H.emit("sessions-changed"); }
      else toast(e.message, "error");
    } finally {
      S.stopping = false;
      renderRun();
    }
  }
  H.stop = stop;

  // ---------------------------------------------------------------- dictation
  // The microphone button. A helper on this Mac listens (dictation.py: macOS speech
  // recognition, on the device where the language allows) and the words appear in the
  // box as they are recognized, where the cursor was. Click again, or Enter, to finish;
  // Esc throws the dictated words away.
  const D = { id: null, state: "idle", before: "", after: "", ready: false, frozen: false, send: false };
  H.dictating = () => D.state !== "idle";
  async function initDictation() {
    try {
      const st = await api("GET", "/api/dictation");
      D.ready = !!st.ready;
      $("#dictate").classList.toggle("hidden", !st.available);
    } catch { /* an older server: no button */ }
  }
  H.initDictation = initDictation;

  function setMic(state) {
    D.state = state;
    const b = $("#dictate");
    b.classList.toggle("on", state === "listening");
    b.classList.toggle("busy", state === "starting" || state === "stopping");
    b.setAttribute("aria-pressed", String(state !== "idle"));
    b.title = state === "listening" ? "Listening… click or press Enter to finish, Esc to discard"
      : state === "starting" ? "Starting dictation…" : state === "stopping" ? "Finishing…" : "Dictate";
    b.innerHTML = state === "starting" || state === "stopping" ? '<span class="spin"></span>' : icon("mic");
  }

  function putDictated(text) {
    if (D.frozen) return;
    const t = input();
    const gap = D.before && !/\s$/.test(D.before) && text ? " " : "";
    t.value = D.before + gap + text + D.after;
    const at = (D.before + gap + text).length;
    t.setSelectionRange(at, at);
    autosize(); renderRun();
  }

  async function toggleDictation() {
    if (D.state === "listening" || D.state === "starting") return finishDictation();
    if (D.state !== "idle") return;
    const t = input();
    D.before = t.value.slice(0, t.selectionStart);
    D.after = t.value.slice(t.selectionEnd);
    D.frozen = false; D.send = false;
    setMic("starting");
    if (!D.ready) toast("Setting up dictation on this Mac (only the first time)…");
    try {
      const r = await api("POST", "/api/dictation", {});
      D.id = r.id; D.ready = true;
      pollDictation(r.id);
    } catch (e) { setMic("idle"); toast(e.message, "error"); }
  }

  async function pollDictation(id) {
    let s;
    try { s = await api("GET", `/api/dictation/${id}`); }
    catch (e) { if (D.id === id) { D.id = null; setMic("idle"); toast(e.message, "error"); } return; }
    if (D.id !== id) return;
    if (s.state === "listening" && D.state === "starting") setMic("listening");
    if (s.text) putDictated(s.text);
    if (s.state === "done" || s.state === "error") {
      D.id = null; setMic("idle");
      if (s.state === "error") toast(s.error || "Dictation failed", "error");
      input().focus();
      if (D.send && s.state === "done" && input().value.trim()) submit(undefined, running() ? "steer" : "auto");
      return;
    }
    setTimeout(() => pollDictation(id), 150);
  }

  async function finishDictation(send) {
    if (!D.id) { if (D.state !== "starting") setMic("idle"); return; }
    D.send = !!send;
    setMic("stopping");
    try { await api("POST", `/api/dictation/${D.id}/stop`); } catch { /* it ends by itself */ }
  }

  function cancelDictation() {
    D.frozen = true;
    const t = input();
    t.value = D.before + D.after;
    t.setSelectionRange(D.before.length, D.before.length);
    autosize(); renderRun();
    finishDictation(false);
  }
  H.cancelDictation = cancelDictation;

  // ---------------------------------------------------------------- queue
  function renderQueue() {
    const box = $("#queue");
    const q = S.queue || [];
    box.textContent = "";
    box.classList.toggle("show", q.length > 0);
    if (!q.length) return;
    const busy = running();
    box.append(h("div", { class: "q-head" }, icon("queue"),
      h("span", {}, busy ? `${q.length} queued · sent when Kopernikus is done` : `${q.length} queued`)));
    for (const item of q) {
      const row = h("div", { class: "q-item" + (item.steer ? " steer" : "") },
        h("span", { class: "q-text", title: item.text }, item.text.replace(/\s+/g, " ")),
        item.steer ? h("span", { class: "q-badge" }, "sending now…")
          : h("button", { class: "q-btn primary", type: "button", title: busy ? "Send now: Kopernikus ends its current step and reads it" : "Send now",
            onclick: () => queueAction(item, "send") }, icon("send"), busy ? "Send now" : "Send"),
        h("button", { class: "q-btn", type: "button", title: "Edit", "aria-label": "Edit",
          onclick: async () => { if (await queueAction(item, "remove")) H.insertText(item.text); } }, icon("pencil")),
        h("button", { class: "q-btn", type: "button", title: "Remove", "aria-label": "Remove",
          onclick: () => queueAction(item, "remove") }, icon("x")));
      box.append(row);
    }
  }

  async function queueAction(item, action) {
    try { await api("POST", `/api/sessions/${S.sid}/queue/${item.id}`, { action }); return true; }
    catch (e) { toast(e.message, "error"); return false; }
  }

  // ---------------------------------------------------------------- welcome
  const SUGGESTIONS = [
    ["Explain this project", "Give me an overview of this project: what it does, how it is structured, and the most important files."],
    ["Fix failing tests", "Run the tests, find the cause of any failures and fix them."],
    ["Review my changes", "Look at my uncommitted changes (git diff) and point out bugs or risky spots."],
    ["Write a README", "Write a README.md that explains what this project does and how to use it."],
  ];

  function renderWelcome() {
    const w = $("#welcome");
    const empty = !S.sid || (S.session && S.items.length === 0);
    w.classList.toggle("show", empty && (!S.sid || !!S.session));
    w.textContent = "";
    if (!empty) return;
    const model = S.engine ? S.engine.label || H.shortModel(S.engine.model) : "a local model";
    if (S.session && S.session.kind === "agent") {
      w.append(h("div", { class: "w-wait" }, h("span", { class: "spin" }),
        S.run && S.run.phase === "queued" ? "Queued: waiting for another agent to finish…" : "Starting…"));
      return;
    }
    let mark;
    if (S.online && H.playful()) {          // he waves, hops or dances when poked; five pokes call his dragon
      const wiz = H.wizard({ mode: "idle", scale: 3.5, stars: true });
      wiz.el.addEventListener("click", () => H.fun.poke(wiz));
      mark = h("div", { class: "w-mark" }, wiz.el);
      w.append(H.sky());
    } else mark = h("div", { class: "w-mark", html: H.mascot(56, S.online ? "idle" : "sleep") });
    if (!S.online) {
      w.append(mark, h("h2", {}, "Kopernikus is asleep"),
        h("p", {}, "The background service is not reachable. Start it in a terminal with “kop serve”, or run the installer again."),
        h("div", { class: "w-actions" }, h("button", { class: "btn primary", type: "button",
          onclick: () => (vscode ? vscode.postMessage({ type: "reload" }) : location.reload()) }, "Try again")));
      return;
    }
    const ws = S.session ? S.session.workspace : VS ? CFG.workspace : S.project;
    const banner = modelBanner();
    if (ws) {
      w.append(mark, h("h2", {}, "What should we work on?"),
        h("p", {}, "In ", h("b", {}, H.base(ws)), ` · runs locally with ${model}`));
      const line = H.funLine && H.funLine();
      if (line) w.append(h("p", { class: "w-fun" }, line));
      if (banner) w.append(banner);
      const cards = h("div", { class: "cards two" });
      for (const [title, text] of SUGGESTIONS) {
        cards.append(h("button", { class: "card suggest", type: "button", onclick: () => submit(text) }, h("b", {}, title), h("span", {}, text)));
      }
      w.append(cards);
      if (!S.session && !VS) {
        w.append(h("div", { class: "w-foot" }, h("button", { class: "link-btn", type: "button", onclick: () => H.pickProject() }, "Use a different folder…")));
      }
    } else {
      w.append(mark, h("h2", {}, "What are we working on?"),
        h("p", {}, `Kopernikus runs entirely on your computer, with ${model}. Pick a project folder to start.`),
        h("div", { class: "w-actions" }, h("button", { class: "btn primary", type: "button", onclick: () => H.pickProject() }, icon("folder-open"), "Open folder…")));
      if (banner) w.append(banner);
    }
  }
  H.renderWelcome = renderWelcome;

  /** The model is not on this computer yet: offer to download it (or show the download). */
  function modelBanner() {
    const e = S.engine;
    if (!e || !S.online) return null;
    const d = (H.downloadOf && H.downloadOf(e.model)) || (e.state === "downloading" ? e.download : null);
    const name = H.modelLabel ? H.modelLabel(e.model) : H.shortModel(e.model);
    if (d) {
      return h("div", { class: "model-banner" }, h("div", { class: "mb-text" }, h("b", {}, `Downloading ${name}`),
        h("div", { class: "bar" }, h("span", { style: { width: Math.max(2, d.pct || 0) + "%" } })),
        h("span", {}, H.downloadLine(d))),
        h("button", { class: "btn sm ghost", type: "button", onclick: () => H.cancelDownload(e.model) }, "Cancel"));
    }
    if (e.local !== false || e.state === "ready") return null;
    const info = H.modelsData && H.modelsData() ? (H.modelsData().catalog || []).find((m) => m.id === e.model) : null;
    return h("div", { class: "model-banner" }, h("div", { class: "mb-text" }, h("b", {}, `${name} is not downloaded yet`),
      h("span", {}, info ? `It takes ${info.size_gb} GB and is downloaded once. Your first message also starts the download.` : "It is downloaded once, with your first message or now.")),
      h("div", { class: "mb-actions" },
        h("button", { class: "btn sm ghost", type: "button", onclick: () => H.openModels() }, "Other models"),
        h("button", { class: "btn sm primary", type: "button", onclick: () => H.downloadModel(e.model) }, icon("download"), "Download")));
  }

  // ---------------------------------------------------------------- scrolling
  function scrollToBottom(force) {
    const sc = $("#scroller");
    if (force || S.stick) sc.scrollTop = sc.scrollHeight;
  }
  function stickScroll() { requestAnimationFrame(() => scrollToBottom(false)); }
  function onScroll() {
    const sc = $("#scroller");
    const gap = sc.scrollHeight - sc.scrollTop - sc.clientHeight;
    S.stick = gap < 80;
    $("#jump").classList.toggle("show", gap > 300);
    $("#view-chat").classList.toggle("scrolled", sc.scrollTop > 4);
  }

  // ---------------------------------------------------------------- wiring
  H.bindChat = function bindChat() {
    $("#composer").addEventListener("submit", (e) => {
      e.preventDefault();
      const mode = $("#send").dataset.mode;
      if (mode === "stop") stop();
      else if (mode !== "stopping") submit(undefined, running() ? "steer" : undefined);
    });
    $("#queue-btn").addEventListener("click", () => { if (input().value.trim() || S.pending.length) submit(undefined, "queue"); input().focus(); });
    input().addEventListener("input", () => {
      autosize();
      if (D.state === "listening") { D.frozen = true; finishDictation(false); }   // typing takes over
    });
    $("#dictate").addEventListener("click", () => { toggleDictation(); input().focus(); });
    initDictation();
    input().addEventListener("keydown", (e) => {
      const m = slashMatches();
      if (m.length && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
        e.preventDefault();
        slashSel = (slashSel + (e.key === "ArrowDown" ? 1 : m.length - 1)) % m.length;
        renderSlash();
        return;
      }
      if (m.length && (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey))) {
        e.preventDefault();
        runSlash(m[slashSel].cmd);
        return;
      }
      // while Kopernikus works: Enter sends now (it reads the message right away),
      // Tab queues it for when it is done
      if (e.key === "Tab" && !e.shiftKey && running() && input().value.trim()) {
        e.preventDefault();
        submit(undefined, "queue");
        return;
      }
      if (D.state !== "idle" && (e.key === "Escape" || (e.key === "Enter" && !e.shiftKey))) {
        e.preventDefault();
        if (e.key === "Escape") cancelDictation(); else finishDictation(true);
        return;
      }
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        if (!input().value.trim() && !S.pending.length) return;
        submit(undefined, running() ? "steer" : "auto");
      }
    });
    $("#mode").addEventListener("click", openModeMenu);
    $("#attach").addEventListener("click", () => $("#file-input").click());
    $("#file-input").addEventListener("change", (e) => { addFiles([...e.target.files]); e.target.value = ""; input().focus(); });
    input().addEventListener("paste", (e) => {
      const files = [...(e.clipboardData ? e.clipboardData.files : [])];
      if (files.length) { e.preventDefault(); addFiles(files); }
    });
    const view = $("#view-chat");
    let depth = 0;
    const endDrag = () => { depth = 0; view.classList.remove("dropping"); };
    view.addEventListener("dragenter", (e) => { if (!dragsFiles(e)) return; e.preventDefault(); depth++; view.classList.add("dropping"); });
    view.addEventListener("dragover", (e) => { if (!dragsFiles(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = "copy"; });
    view.addEventListener("dragleave", (e) => { if (!dragsFiles(e)) return; depth = Math.max(0, depth - 1); if (!depth) view.classList.remove("dropping"); });
    view.addEventListener("drop", (e) => { if (!dragsFiles(e)) return; e.preventDefault(); endDrag(); onDrop(e); });
    window.addEventListener("dragend", endDrag);
    // The user is about to type: have the model ready by the time they send.
    let warmed = 0;
    input().addEventListener("focus", () => {
      if (Date.now() - warmed < 60000 || !S.online) return;
      warmed = Date.now();
      api("POST", "/api/warm").then((r) => { if (r.engine) { S.engine = r.engine; H.renderModelChip && H.renderModelChip(); } }).catch(() => {});
    });
    $("#context").addEventListener("click", openContextInfo);
    $("#memory").addEventListener("click", openMemoryInfo);
    $("#session-title").addEventListener("dblclick", startRename);
    $("#scroller").addEventListener("scroll", onScroll, { passive: true });
    $("#jump").addEventListener("click", () => { S.stick = true; scrollToBottom(true); });
    $("#conversation").addEventListener("click", (e) => {
      const btn = e.target.closest(".cb-copy");
      if (!btn) return;
      const code = btn.closest(".codeblock").querySelector("code").textContent;
      navigator.clipboard.writeText(code).then(() => { btn.textContent = "Copied"; setTimeout(() => { btn.textContent = "Copy"; }, 1500); },
        () => toast("Could not copy", "error"));
    });
  };
})();
