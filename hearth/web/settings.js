/* Hearth web UI: settings page and the model menu. Every change is saved at once. */
(function () {
  "use strict";
  const H = window.Hearth;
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
      VS ? row("Theme", "Inside VS Code, Hearth follows the editor theme.", h("span", { class: "muted" }, "VS Code")) :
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
    if (!list.some((m) => m.id === c.model)) modelSel.append(h("option", { value: c.model }, H.shortModel(c.model)));
    for (const m of list) modelSel.append(h("option", { value: m.id, selected: m.id === c.model }, `${H.shortModel(m.id)} · ${H.secs(m.size_gb)} GB`));
    const state = { idle: "Not loaded. Loads with the first message.", loading: "Loading…", ready: `Loaded · ${H.secs(e.memory_gb)} GB in memory`, error: e.error || "Failed to load" }[e.state] || "";
    wrap.append(section("model", "Model",
      row("Model", h("span", {}, state, " · ", h("span", { class: "mono" }, "hearth pull <name>"), " adds MLX models from Hugging Face."), modelSel),
      row("Context window", "How much of a chat the model sees at once. Larger windows need more memory and get slower when full.",
        seg(CONTEXT, c.max_context, (v) => save({ max_context: v }))),
      row("Auto-compact", `When a chat reaches ${Math.round((c.compact_at || 0.8) * 100)}% of the window, clear old tool output and, if needed, summarize the conversation. Without it, a full chat stops with an error.`,
        toggle(c.auto_compact, (v) => save({ auto_compact: v }), "Auto-compact")),
      row("Think by default", "New chats start with thinking on. You can switch it per chat.", toggle(c.thinking, (v) => save({ thinking: v }), "Think by default")),
      row("Free memory after", "Unload the model when Hearth has not been used for this long.",
        h("select", { class: "input", onchange: (ev) => save({ idle_unload_minutes: parseInt(ev.target.value, 10) }) },
          IDLE.map(([v, label]) => h("option", { value: v, selected: v === c.idle_unload_minutes }, label))))));

    // permissions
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
      row("Default mode for new chats", null, seg([["ask", "Ask first"], ["edits", "Auto-edit"], ["all", "Full auto"]], c.approval, (v) => save({ approval: v }))),
      h("div", { class: "set-row col" }, h("div", { class: "sr-text" }, h("div", { class: "sr-title" }, "Always ask before"),
        h("div", { class: "sr-note" }, "These actions need your approval in every mode, also in full auto and for agents.")), guardList),
      row("Run read-only commands without asking", "ls, cat, grep, git status, git diff and similar commands that cannot change anything.",
        toggle(c.auto_allow_readonly, (v) => save({ auto_allow_readonly: v }), "Auto-allow read-only commands")),
      h("div", { class: "set-row col" }, h("div", { class: "sr-text" }, h("div", { class: "sr-title" }, "Allowed commands"),
        h("div", { class: "sr-note" }, "Commands that start with one of these run without asking, in every chat. Guarded actions still ask. “Always allow” in a chat adds rules for that chat only.")), cmds),
      row("Steps per request", "Hearth pauses after this many tool calls and waits for you to say “continue”.",
        h("input", { class: "input num", type: "number", min: "5", max: "500", value: c.max_steps,
          onchange: (ev) => save({ max_steps: Math.max(5, Math.min(500, parseInt(ev.target.value, 10) || 60)) }) }))));

    wrap.append(section("notifications", "Notifications",
      row("Agent notifications", "Show a macOS notification when an agent finishes or needs your approval.", toggle(c.notify, (v) => save({ notify: v }), "Agent notifications"))));

    wrap.append(section("about", "About",
      row("Version", null, h("span", { class: "mono" }, S.version || "")),
      row("Update", "Pulls the latest version from GitHub and reinstalls.", h("code", { class: "mono" }, "hearth update")),
      row("Data", "Chats, agents and settings are stored on this Mac only.", h("code", { class: "mono" }, "~/.hearth"))));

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
  H.openModelMenu = async function openModelMenu() {
    const chip = $("#model-chip");
    if ($("#layer .popover") && $("#layer .popover").dataset.anchor === "model-chip") { H.closeLayer(); return; }
    let data;
    try { data = await api("GET", "/api/models"); models = data; } catch (e) { toast(e.message, "error"); return; }
    const items = data.models.map((m) => H.popItem({
      label: H.shortModel(m.id), sub: `${H.secs(m.size_gb)} GB${m.bits ? ` · ${m.bits}-bit` : ""}${m.type ? " · " + m.type : ""}`,
      icon: "cpu", checked: m.id === data.current,
      onclick: async () => {
        if (m.id === data.current && S.engine && S.engine.state === "ready") return;
        try { await api("POST", "/api/models/load", { model: m.id }); toast(`Loading ${H.shortModel(m.id)}…`); H.pollStatus(); }
        catch (e) { toast(e.message, "error"); }
      },
    }));
    const content = [h("div", { class: "pop-label" }, "Local models"), ...items];
    if (!data.models.length) content.push(h("div", { class: "pop-note" }, "No MLX models found."));
    if (S.engine && S.engine.state === "ready") {
      content.push(h("div", { class: "pop-sep" }), H.popItem({ label: "Unload from memory", icon: "x", onclick: async () => {
        try { await api("POST", "/api/models/unload"); H.pollStatus(); toast("Memory freed"); } catch (e) { toast(e.message, "error"); }
      } }));
    }
    content.push(h("div", { class: "pop-sep" }), h("div", { class: "pop-note", html: "More models: <code>hearth pull mlx-community/&lt;name&gt;</code>" }));
    H.popover(chip, content, { above: true, width: 320 });
  };

  H.renderModelChip = function renderModelChip() {
    const e = S.engine;
    const chip = $("#model-chip");
    chip.querySelector(".dot").className = "dot " + (!S.online ? "error" : e ? e.state : "");
    chip.querySelector(".model-name").textContent = !S.online ? "Offline" : e ? H.shortModel(e.model) : "…";
    chip.title = !S.online ? "The Hearth service is not running" : !e ? "" : {
      idle: "Not loaded yet. It loads with the first message.", loading: "Loading the model…", error: e.error || "Failed to load",
      ready: `Loaded · ${H.secs(e.memory_gb)} GB in memory`,
    }[e.state] || e.state;
  };
})();
