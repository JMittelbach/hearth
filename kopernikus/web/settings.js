/* Kopernikus web UI: settings page and the model menu. Every change is saved at once. */
(function () {
  "use strict";
  const H = window.Kopernikus;
  const { $, h, icon, S, api, toast, VS } = H;

  const ACCENTS = [["violet", "#a78bfa"], ["blue", "#6cb6ff"], ["teal", "#3cc8b8"], ["green", "#6fcf8a"], ["amber", "#f2b85b"], ["rose", "#f47fa6"]];
  const GUARDS = [
    ["delete", "Deleting files", "rm, git clean, find -delete, or code that removes files"],
    ["discard", "Discarding work", "git reset --hard, checkout -- ., stash drop, rewriting history"],
    ["push", "Pushing", "git push, publishing packages, deploying"],
    ["install", "Installing", "pip, npm, brew installs and downloads from the internet"],
    ["sudo", "Administrator rights", "sudo, su, doas"],
    ["outside", "Writing outside the project", "redirects and copies into other folders"],
  ];
  const CONTEXT = [[16384, "16k"], [32768, "32k"], [65536, "64k"], [131072, "128k"]];
  const IDLE = [[5, "5 minutes"], [10, "10 minutes"], [20, "20 minutes"], [60, "1 hour"], [240, "4 hours"], [0, "Never"]];

  async function save(patch, quiet) {
    try {
      S.config = await api("PATCH", "/api/config", patch);
      H.applyTheme();
      H.renderMeter && H.renderMeter();
      if (!quiet) toast("Saved");
    } catch (e) { toast(e.message, "error"); }
    if (S.view === "settings") render();
  }
  H.saveConfig = save;

  function seg(options, value, onpick) {
    return h("div", { class: "seg", role: "radiogroup" }, options.map(([v, label]) =>
      h("button", { type: "button", class: v === value ? "on" : "", role: "radio", "aria-checked": String(v === value), onclick: () => v !== value && onpick(v) }, label)));
  }
  function toggle(checked, onchange, label) {
    return h("label", { class: "switch" }, h("input", { type: "checkbox", checked, onchange: (e) => onchange(e.target.checked), "aria-label": label || "" }),
      h("span", { class: "track" }, h("span", { class: "knob" })));
  }
  function row(title, text, control) {
    return h("div", { class: "set-row" }, h("div", { class: "sr-text" }, h("div", { class: "sr-title" }, title), text ? h("div", { class: "sr-note" }, text) : null),
      h("div", { class: "sr-control" }, control));
  }
  function section(id, title, ...rows) {
    return h("section", { class: "set-sec", id: "set-" + id }, h("h3", {}, title), h("div", { class: "set-card" }, rows));
  }

  let models = null;
  async function loadModels() {
    try { models = await api("GET", "/api/models"); } catch { models = { models: [], current: null }; }
    if (S.view === "settings") render();
  }

  function render() {
    const c = S.config;
    const view = $("#view-settings");
    const old = view.querySelector(".page");
    const scroll = old ? old.scrollTop : 0;
    view.textContent = "";
    const page = h("div", { class: "page" });
    const wrap = h("div", { class: "page-inner narrow" });
    page.append(wrap);
    view.append(page);
    wrap.append(h("div", { class: "page-head" },
      VS ? h("button", { class: "icon-btn", type: "button", title: "Back to chat", html: icon("corner"), onclick: () => H.setView("chat") }) : null,
      h("div", { class: "ph-text" }, h("h2", {}, "Settings"), h("p", {}, "Changes are saved right away and apply to new requests."))));
    if (!c) { wrap.append(h("div", { class: "panel-empty" }, h("span", { class: "spin" }))); return; }

    // appearance
    wrap.append(section("appearance", "Appearance",
      VS ? row("Theme", "Inside VS Code, Kopernikus follows the editor theme.", h("span", { class: "muted" }, "VS Code")) :
        row("Theme", "Dark matches VS Code's default dark theme.", seg([["dark", "Dark"], ["light", "Light"], ["system", "System"]], c.theme, (v) => save({ theme: v }, true))),
      row("Accent color", null, h("div", { class: "swatches" }, ACCENTS.map(([name, color]) =>
        h("button", { type: "button", class: "swatch" + (c.accent === name ? " on" : ""), title: name[0].toUpperCase() + name.slice(1),
          "aria-label": name, style: { "--sw": color }, onclick: () => save({ accent: name }, true) }))))));

    // model
    const e = S.engine || {};
    const modelSel = h("select", { class: "input", onchange: async (ev) => {
      try { await api("POST", "/api/models/load", { model: ev.target.value }); toast(`Loading ${H.shortModel(ev.target.value)}…`); S.config.model = ev.target.value; H.pollStatus(); }
      catch (err) { toast(err.message, "error"); }
    } });
    const list = models ? models.models : [];
    if (!list.some((m) => m.id === c.model)) modelSel.append(h("option", { value: c.model }, (H.modelLabel ? H.modelLabel(c.model) : H.shortModel(c.model)) + (e.local === false ? " (not downloaded)" : "")));
    for (const m of list) modelSel.append(h("option", { value: m.id, selected: m.id === c.model }, `${H.modelLabel ? H.modelLabel(m.id) : H.shortModel(m.id)} · ${H.secs(m.size_gb)} GB`));
    const state = { idle: e.local === false ? "Not downloaded yet. Downloads with the first message." : "Not loaded. Loads with the first message.",
      downloading: e.download ? `Downloading · ${H.downloadLine(e.download)}` : "Downloading…",
      loading: "Loading…", ready: `Loaded · ${H.secs(e.memory_gb)} GB in memory`, error: e.error || "Failed to load" }[e.state] || "";
    wrap.append(section("model", "Model",
      row("Model", state, modelSel),
      row("Get more models", "Download Qwen3.5, Qwen4 and other MLX models from Hugging Face, see what fits this computer, and remove models you no longer use.",
        h("button", { class: "btn", type: "button", onclick: () => H.openModels() }, icon("download"), "Manage models")),
      row("Context window", "How much of a chat the model sees at once. Larger windows need more memory and get slower when full.",
        seg(CONTEXT, c.max_context, (v) => save({ max_context: v }))),
      row("Tidy context automatically", "While you read, Kopernikus clears old tool output and keeps a summary of earlier work, so long chats stay fast. Without it, a full chat stops with an error.",
        toggle(c.auto_compact, (v) => save({ auto_compact: v }), "Tidy context automatically")),
      row("Reasoning effort", "How much the model thinks before it acts, for new chats. You can change it per chat in the model menu.",
        seg(H.EFFORTS.map((x) => [x.key, x.label]), c.effort || "off", (v) => save({ effort: v }))),
      row("Free memory after", "Unload the model when Kopernikus has not been used for this long.",
        h("select", { class: "input", onchange: (ev) => save({ idle_unload_minutes: parseInt(ev.target.value, 10) }) },
          IDLE.map(([v, label]) => h("option", { value: v, selected: v === c.idle_unload_minutes }, label))))));

    // permissions
    function sandboxNote(c) {
      const what = "Commands that run without asking can only write inside the project, temp folders and build caches; read-only commands cannot write or use the network.";
      if (c.sandbox === false) return "Off: commands that run without asking have the same access as you.";
      if (S.sandbox === "seatbelt") return what + " Uses the macOS sandbox.";
      if (S.sandbox === "bubblewrap") return what + " Uses bubblewrap.";
      return S.system === "Linux" ? "Install bubblewrap (bwrap) to turn this on. Until then commands run without a sandbox." : "No sandbox is available on this system, so commands run without one.";
    }
    const guards = new Set(c.always_ask || []);
    const guardList = h("div", { class: "guards" }, GUARDS.map(([key, label, note]) =>
      h("label", { class: "guard" }, h("input", { type: "checkbox", checked: guards.has(key), onchange: (ev) => {
        const next = new Set(guards);
        if (ev.target.checked) next.add(key); else next.delete(key);
        save({ always_ask: [...next] });
      } }), h("span", { class: "g-text" }, h("b", {}, label), h("span", {}, note)))));
    const cmdInput = h("input", { class: "input mono", placeholder: "e.g. npm test", spellcheck: "false" });
    const addCmd = () => {
      const v = cmdInput.value.trim();
      if (!v) return;
      save({ allowed_commands: [...(c.allowed_commands || []), v] });
    };
    cmdInput.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); addCmd(); } });
    const cmds = h("div", { class: "cmds" },
      (c.allowed_commands || []).map((cmd) => h("span", { class: "cmd-chip" }, h("code", {}, cmd),
        h("button", { type: "button", title: "Remove", "aria-label": `Remove ${cmd}`, html: icon("x"),
          onclick: () => save({ allowed_commands: c.allowed_commands.filter((x) => x !== cmd) }) }))),
      h("div", { class: "cmd-add" }, cmdInput, h("button", { class: "btn sm", type: "button", onclick: addCmd }, "Add")));
    wrap.append(section("permissions", "Permissions",
      row("Default mode for new chats", null, seg([["ask", "Read only"], ["edits", "Auto-edit"], ["all", "Approve for me"]], c.approval, (v) => save({ approval: v }))),
      h("div", { class: "set-row col" }, h("div", { class: "sr-text" }, h("div", { class: "sr-title" }, "Always ask before"),
        h("div", { class: "sr-note" }, "These actions need your approval in every mode, also in Approve for me and for agents.")), guardList),
      row("Sandbox commands", sandboxNote(c),
        toggle(c.sandbox !== false, (v) => save({ sandbox: v }), "Sandbox commands")),
      row("Run read-only commands without asking", "ls, cat, grep, git status, git diff and similar commands that cannot change anything.",
        toggle(c.auto_allow_readonly, (v) => save({ auto_allow_readonly: v }), "Auto-allow read-only commands")),
      h("div", { class: "set-row col" }, h("div", { class: "sr-text" }, h("div", { class: "sr-title" }, "Allowed commands"),
        h("div", { class: "sr-note" }, "Commands that start with one of these run without asking, in every chat. Guarded actions still ask. “Always allow” in a chat adds rules for that chat only.")), cmds),
      row("Steps per request", "Kopernikus pauses after this many tool calls and waits for you to say “continue”.",
        h("input", { class: "input num", type: "number", min: "5", max: "500", value: c.max_steps,
          onchange: (ev) => save({ max_steps: Math.max(5, Math.min(500, parseInt(ev.target.value, 10) || 60)) }) }))));

    wrap.append(section("notifications", "Notifications",
      row("Agent notifications", "Show a desktop notification when an agent finishes or needs your approval.", toggle(c.notify, (v) => save({ notify: v }), "Agent notifications"))));

    wrap.append(section("about", "About",
      row("Version", null, h("span", { class: "mono" }, S.version || "")),
      row("Update", "Pulls the latest version from GitHub and reinstalls.", h("code", { class: "mono" }, "kop update")),
      row("Data", "Chats, agents and settings are stored on this computer only.", h("code", { class: "mono" }, "~/.kopernikus"))));

    page.scrollTop = scroll;
    if (S.settingsFocus) {
      const target = wrap.querySelector("#set-" + S.settingsFocus);
      S.settingsFocus = null;
      if (target) setTimeout(() => target.scrollIntoView({ block: "start" }), 0);
    }
  }

  H.renderSettings = function renderSettings() {
    render();
    if (!models) loadModels();
  };

  // ---------------------------------------------------------------- model menu
  H.EFFORTS = [
    { key: "off", label: "Off", text: "Answers right away. Fastest." },
    { key: "low", label: "Low", text: "Plans briefly, then acts." },
    { key: "medium", label: "Medium", text: "Thinks before each step." },
    { key: "high", label: "High", text: "Thinks as long as it needs. Slowest." },
  ];

  function canThink() {
    const e = S.engine;
    if (e && typeof e.thinking === "boolean" && e.state === "ready") return e.thinking;
    const m = models && models.models.find((x) => x.id === (e ? e.model : null));
    return m ? m.thinking !== false : true;
  }
  H.canThink = canThink;

  H.openModelMenu = async function openModelMenu() {
    const chip = $("#model-chip");
    if ($("#layer .popover") && $("#layer .popover").dataset.anchor === "model-chip") { H.closeLayer(); return; }
    let data;
    try { data = await api("GET", "/api/models"); models = data; } catch (e) { toast(e.message, "error"); return; }
    const items = data.models.map((m) => H.popItem({
      label: H.modelLabel ? H.modelLabel(m.id) : H.shortModel(m.id),
      sub: [`${H.secs(m.size_gb)} GB`, m.bits ? `${m.bits}-bit` : null, m.thinking ? "thinking" : null, m.vision ? "images" : null]
        .filter(Boolean).join(" · "),
      icon: "cpu", checked: m.id === data.current,
      onclick: async () => {
        if (m.id === data.current && S.engine && S.engine.state === "ready") return;
        try { await api("POST", "/api/models/load", { model: m.id }); toast(`Loading ${H.shortModel(m.id)}…`); H.pollStatus(); }
        catch (e) { toast(e.message, "error"); }
      },
    }));
    const content = [h("div", { class: "pop-label" }, "Model"), ...items];
    for (const d of H.activeDownloads ? H.activeDownloads() : []) {
      content.push(H.popItem({ label: H.modelLabel(d.repo), sub: "Downloading · " + H.downloadLine(d), icon: "download", onclick: () => H.openModels() }));
    }
    if (!data.models.length && !(H.activeDownloads && H.activeDownloads().length)) content.push(h("div", { class: "pop-note" }, "No models downloaded yet."));
    content.push(H.popItem({ label: "Get more models…", sub: "Qwen3.5, Qwen4 and any MLX model", icon: "plus", onclick: () => H.openModels() }));
    if (canThink()) {
      const cur = H.currentSetting ? H.currentSetting("effort") || "off" : "off";
      content.push(h("div", { class: "pop-sep" }), h("div", { class: "pop-label" }, "Reasoning effort"),
        ...H.EFFORTS.map((x) => H.popItem({ label: x.label, sub: x.text, icon: x.key === "off" ? "zap" : "spark",
          checked: x.key === cur, onclick: () => H.patchSettings({ effort: x.key }) })));
    }
    if (S.engine && S.engine.state === "ready") {
      content.push(h("div", { class: "pop-sep" }), H.popItem({ label: "Unload from memory", icon: "x", onclick: async () => {
        try { await api("POST", "/api/models/unload"); H.pollStatus(); toast("Memory freed"); } catch (e) { toast(e.message, "error"); }
      } }));
    }
    H.popover(chip, content, { above: true, align: "right", width: 300 });
  };

  H.renderModelChip = function renderModelChip() {
    const e = S.engine;
    const chip = $("#model-chip");
    chip.querySelector(".dot").className = "dot " + (!S.online ? "error" : e ? (e.state === "downloading" ? "loading" : e.state) : "");
    const dl = e && e.state === "downloading" && e.download && e.download.total ? ` · ${Math.floor(e.download.pct)} %` : "";
    chip.querySelector(".model-name").textContent = !S.online ? "Offline" : e ? (e.label || H.shortModel(e.model)) + dl : "…";
    const effort = H.currentSetting ? H.currentSetting("effort") || "off" : "off";
    const ef = chip.querySelector(".effort");
    ef.textContent = S.online && canThink() && effort !== "off" ? (H.EFFORTS.find((x) => x.key === effort) || {}).label || "" : "";
    chip.title = !S.online ? "The Kopernikus service is not running" : !e ? "" : {
      idle: e.local === false ? "Not downloaded yet. It downloads with the first message." : "Not loaded yet. It loads with the first message.",
      downloading: e.download ? "Downloading · " + H.downloadLine(e.download) : "Downloading the model…",
      loading: "Loading the model…", error: e.error || "Failed to load",
      ready: `Loaded · ${H.secs(e.memory_gb)} GB in memory`,
    }[e.state] || e.state;
  };
})();
