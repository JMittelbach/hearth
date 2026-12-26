/* Kopernikus web UI: agents. An agent is a saved task that works on its own in a project,
   on demand or on a schedule. Each run is a chat of kind "agent". */
(function () {
  "use strict";
  const H = window.Kopernikus;
  const { $, h, icon, S, api, toast, VS } = H;

  const STATUS = {
    queued: { label: "Queued", cls: "muted" }, running: { label: "Running", cls: "live" },
    waiting: { label: "Needs approval", cls: "needs" }, done: { label: "Done", cls: "ok" },
    stopped: { label: "Stopped", cls: "muted" }, failed: { label: "Failed", cls: "err" },
    limit: { label: "Paused at step limit", cls: "warn" }, interrupted: { label: "Interrupted", cls: "muted" },
    declined: { label: "Declined", cls: "muted" },
  };
  H.AGENT_STATUS = STATUS;

  const TEMPLATES = [
    { name: "Fix failing tests", icon: "check", schedule: { type: "daily", at: "08:30", days: "weekdays" }, mode: "edits",
      instructions: "Run the project's test suite. If tests fail, find the cause and fix it with small, focused changes, then run the tests again. Do not change the tests themselves unless they are clearly wrong. Do not commit. End with a short report: which tests failed, what you changed, and what still fails." },
    { name: "Review recent changes", icon: "search", schedule: { type: "daily", at: "18:00", days: "weekdays" }, mode: "ask",
      instructions: "Look at the uncommitted changes (git status, git diff) and the commits from the last day (git log --since=yesterday -p). Point out bugs, risky code, missing error handling and missing tests. Do not change any files. End with a prioritized list of findings with file and line." },
    { name: "Keep docs up to date", icon: "file", schedule: { type: "interval", hours: 24 }, mode: "edits",
      instructions: "Compare the README and the docs with the current code. Update outdated instructions, options and examples so they match what the code does now. Keep the existing style. Do not invent features. End with a list of the changes you made." },
    { name: "Reproducibility check", icon: "flask", schedule: { type: "manual" }, mode: "edits", effort: "medium",
      instructions: [
        "Review this research project for reproducibility and sound statistics, like a careful co-author before submission. The only file you write is REPRODUCIBILITY.md in the project folder: do not change, copy, move or delete any other file, not even a temporary copy of the data.",
        "1. Map the project: find the README, the analysis entry points (scripts, notebooks, Snakefile, Makefile or other workflow files), the data they read and the results they write.",
        "2. Reproducibility: check that random seeds are set wherever randomness is used; that paths are relative to the project (no /Users/..., /home/... or C:\\ paths); that the software environment is pinned (requirements.txt with versions, environment.yml, renv.lock, ...); that every input file the code reads exists or is documented with where to get it; and that the steps run in a clear order from a fresh copy.",
        "3. Statistics: look for many tests without a multiple-testing correction, p-values compared with 0.05 without effect sizes or confidence intervals, tests whose assumptions are not met (for example a t-test on a few skewed values), leakage between training and test data, and data that is filtered or excluded without a stated reason.",
        "4. Results: recompute the main numbers and compare them, number by number, with the README, the manuscript and the result files. Do not run the project's own scripts or notebooks: they may overwrite the results you are checking. Run a short python -c or Rscript -e command instead that reads the data file where it is (for example pd.read_csv('data/counts.csv')) and only prints. Every mismatch is a high-severity finding: give the claimed, the stored and the recomputed value. Mind which numbers depend on chance: a t-test p-value does not, a bootstrap interval does.",
        "Save the report with write_file as REPRODUCIBILITY.md instead of writing it into the chat. It has: a short summary; a table of findings (severity high, medium or low; file and line; the problem; a suggested fix), most important first: numbers that cannot be reproduced, then what keeps the code from running on another computer, then the rest; the steps to reproduce the main results from a fresh copy once the fixes are made; and open questions for the authors. Do not invent version numbers or ranges; suggest recording the versions that produced the results (pip freeze, conda env export, renv::snapshot()).",
        "End your reply with the three most important findings: the top rows of the table.",
      ].join("\n\n") },
    { name: "Dependency check", icon: "cpu", schedule: { type: "manual" }, mode: "ask",
      instructions: "List the project's dependencies and their pinned versions. Check which ones are outdated or have known problems, using only the tools available locally (for example pip list --outdated or npm outdated). Do not install or upgrade anything. End with a short report and a suggested upgrade order." },
  ];

  H.refreshAgents = async function refreshAgents() {
    try {
      const d = await api("GET", "/api/agents");
      S.agents = d.agents;
      S.runs = d.runs;
    } catch { return; }
    renderAgentsPanel();
    if (S.view === "agents") renderAgentsView();
    updateBadge();
  };

  function runsFromSessions() {
    if (S.sessions && S.sessions.length) S.runs = S.sessions.filter((s) => s.kind === "agent");
  }
  H.on("sessions", () => {
    runsFromSessions();
    renderAgentsPanel();
    if (S.view === "agents") renderAgentsView();
    updateBadge();
  });

  function updateBadge() {
    const badge = $("#agents-badge");
    if (!badge) return;
    const waiting = (S.runs || []).filter((r) => r.status === "waiting").length;
    const active = (S.runs || []).filter((r) => r.running).length;
    badge.textContent = waiting ? String(waiting) : "";
    badge.classList.toggle("show", waiting > 0);
    badge.classList.toggle("dot", !waiting && active > 0);
  }

  function scheduleText(a) {
    const s = a.schedule || { type: "manual" };
    if (s.type === "interval") return s.hours === 1 ? "Every hour" : `Every ${s.hours} hours`;
    if (s.type === "daily") return `${s.days === "weekdays" ? "Weekdays" : "Every day"} at ${s.at}`;
    return "Manual";
  }
  H.scheduleText = scheduleText;

  function statusChip(status, small) {
    const st = STATUS[status] || { label: status || "Never run", cls: "muted" };
    return h("span", { class: `status ${st.cls}${small ? " sm" : ""}` }, h("i"), st.label);
  }

  function runDuration(r) {
    if (!r.started) return "";
    const end = r.finished || (r.running ? Date.now() / 1000 : r.updated);
    return H.duration(end - r.started);
  }

  function openRun(id) {
    H.setView("chat");
    H.openSession(id);
    H.closeDrawer && H.closeDrawer();
  }

  async function runNow(a, btn) {
    if (btn) btn.disabled = true;
    try {
      const s = await api("POST", `/api/agents/${a.id}/run`);
      toast(`${a.name} started`);
      await H.refreshSessions();
      await H.refreshAgents();
      return s;
    } catch (e) { toast(e.message, "error"); return null; }
    finally { if (btn) btn.disabled = false; }
  }

  async function toggleEnabled(a) {
    try { await api("PATCH", `/api/agents/${a.id}`, { enabled: !a.enabled }); await H.refreshAgents(); }
    catch (e) { toast(e.message, "error"); }
  }

  // ---------------------------------------------------------------- side panel
  function renderAgentsPanel() {
    const panel = $("#panel-agents");
    if (!panel) return;
    panel.textContent = "";
    panel.append(h("div", { class: "panel-head" }, h("span", { class: "ph-title" }, "Agents"), h("span", { class: "grow" }),
      h("button", { class: "icon-btn sm", type: "button", title: "New agent", html: icon("plus"), onclick: () => H.editAgent() })));
    const body = h("div", { class: "panel-body" });
    panel.append(body);
    const agents = S.agents || [];
    if (!agents.length) {
      body.append(h("div", { class: "panel-empty" }, h("p", {}, "Agents work on their own, on demand or on a schedule."),
        h("button", { class: "btn primary sm", type: "button", onclick: () => H.editAgent() }, icon("plus"), "New agent")));
    }
    for (const a of agents) {
      const active = (S.runs || []).find((r) => r.agent_id === a.id && r.running);
      body.append(h("div", { class: "agent-row" + (S.agentId === a.id && S.view === "agents" ? " active" : ""), role: "button", tabindex: "0",
        onclick: () => { S.agentId = a.id; H.setView("agents"); H.closeDrawer && H.closeDrawer(); } },
      active ? h("span", { class: active.status === "waiting" ? "needs-dot" : "live-dot" }) : h("span", { class: "idle-dot" + (a.enabled === false ? " off" : "") }),
      h("span", { class: "ar-name" }, a.name),
      h("span", { class: "ar-sched" }, a.schedule && a.schedule.type !== "manual" && a.enabled !== false ? scheduleText(a).replace("Every day at ", "").replace("Weekdays at ", "Mo–Fr ") : "manual")));
    }
    const runs = (S.runs || []).slice(0, 12);
    if (runs.length) {
      body.append(h("div", { class: "sec-head" }, h("span", {}, "Recent runs")));
      for (const r of runs) {
        body.append(h("div", { class: "run-row" + (r.id === S.sid && S.view === "chat" ? " active" : ""), role: "button", tabindex: "0",
          title: r.title, onclick: () => openRun(r.id) },
        statusDot(r), h("span", { class: "rr-title" }, r.title), h("span", { class: "cr-time" }, H.ago(r.started || r.created))));
      }
    }
  }
  H.renderAgentsPanel = renderAgentsPanel;

  function statusDot(r) {
    const st = STATUS[r.status] || { cls: "muted" };
    return h("span", { class: "sdot " + st.cls, title: st.label || r.status });
  }

  // ---------------------------------------------------------------- page
  function renderAgentsView() {
    const view = $("#view-agents");
    const scroll = view.querySelector(".page") ? view.querySelector(".page").scrollTop : 0;
    view.textContent = "";
    const page = h("div", { class: "page" });
    view.append(page);
    const wrap = h("div", { class: "page-inner" });
    page.append(wrap);
    wrap.append(h("div", { class: "page-head" },
      VS ? h("button", { class: "icon-btn", type: "button", title: "Back to the chat", "aria-label": "Back to the chat", html: icon("chat"), onclick: () => H.setView("chat") }) : null,
      h("div", { class: "ph-text" }, h("h2", {}, "Agents"),
        h("p", {}, "Agents work on their own in a project, on demand or on a schedule. One runs at a time, in the background. You get a notification when one finishes or needs your approval.")),
      h("button", { class: "btn primary", type: "button", onclick: () => H.editAgent() }, icon("plus"), "New agent")));
    const agents = S.agents || [];
    for (const a of agents) wrap.append(agentCard(a));
    // templates: always at hand, below the user's own agents once there are some
    wrap.append(h("div", { class: "sec-title" }, agents.length ? "Templates" : "Start from a template"));
    const cards = h("div", { class: "cards two" });
    for (const t of TEMPLATES) {
      cards.append(h("button", { class: "card suggest", type: "button", onclick: () => H.editAgent(null, t) },
        h("b", {}, icon(t.icon), t.name), h("span", {}, t.instructions.split(". ")[0] + ".")));
    }
    wrap.append(cards);
    const runs = S.runs || [];
    if (runs.length) {
      wrap.append(h("div", { class: "sec-title" }, "Runs"));
      const list = h("div", { class: "runs" });
      for (const r of runs.slice(0, 40)) {
        list.append(h("button", { class: "run" + (r.status === "waiting" ? " needs-you" : ""), type: "button", onclick: () => openRun(r.id) },
          statusChip(r.status, true), h("span", { class: "run-title" }, r.title),
          h("span", { class: "run-meta" }, r.started ? runDuration(r) : ""),
          h("span", { class: "run-time" }, H.ago(r.started || r.created)), h("span", { class: "chev", html: icon("chevron-right") })));
      }
      wrap.append(list);
    }
    page.scrollTop = scroll;
    if (S.agentId) {
      const el = wrap.querySelector(`[data-agent="${S.agentId}"]`);
      if (el) { el.classList.add("focus"); if (!scroll) el.scrollIntoView({ block: "nearest" }); }
    }
  }
  H.renderAgentsView = renderAgentsView;

  function agentCard(a) {
    const active = (S.runs || []).find((r) => r.agent_id === a.id && r.running);
    const lastRun = a.last_run_id ? (S.runs || []).find((r) => r.id === a.last_run_id) : null;
    const meta = [h("span", { class: "am" }, icon("folder"), H.base(a.workspace)),
      h("span", { class: "am" }, icon("clock"), scheduleText(a) + (a.schedule && a.schedule.type !== "manual" && a.enabled === false ? " (paused)" : "")),
      h("span", { class: "am" }, icon("shield"), (H.MODES[a.mode] || H.MODES.all).label)];
    const status = [];
    if (active) status.push(statusChip(active.status || "running"), h("button", { class: "link-btn", type: "button", onclick: () => openRun(active.id) }, active.status === "waiting" ? "Review" : "Watch"));
    else {
      if (a.next_run_at) status.push(h("span", { class: "muted" }, `Next run ${H.when(a.next_run_at)}`));
      if (a.last_run_at) status.push(h("span", { class: "muted" }, "Last run"), statusChip(a.last_status, true),
        h("span", { class: "muted" }, H.ago(a.last_run_at)),
        lastRun ? h("button", { class: "link-btn", type: "button", onclick: () => openRun(lastRun.id) }, "Open") : null);
      if (!a.last_run_at && !a.next_run_at) status.push(h("span", { class: "muted" }, "Never run"));
    }
    const sched = a.schedule && a.schedule.type !== "manual";
    return h("div", { class: "agent-card", "data-agent": a.id },
      h("div", { class: "ac-top" },
        h("div", { class: "ac-title" }, h("span", { class: "ac-icon", html: icon("bot") }), h("b", {}, a.name)),
        h("span", { class: "grow" }),
        sched ? h("label", { class: "switch sm", title: a.enabled === false ? "Schedule paused" : "Runs on schedule" },
          h("input", { type: "checkbox", checked: a.enabled !== false, onchange: () => toggleEnabled(a) }), h("span", { class: "track" }, h("span", { class: "knob" }))) : null,
        h("button", { class: "btn sm ghost", type: "button", onclick: () => H.editAgent(a) }, icon("pencil"), "Edit"),
        h("button", { class: "btn sm", type: "button", disabled: !!active, onclick: (e) => runNow(a, e.currentTarget) }, icon("play"), "Run now")),
      h("div", { class: "ac-meta" }, meta),
      h("div", { class: "ac-instr" }, a.instructions),
      h("div", { class: "ac-status" }, status));
  }

  // ---------------------------------------------------------------- editor
  H.editAgent = async function editAgent(agent, template, draft) {
    if (!S.projects.length) await H.refreshProjects();
    const a = Object.assign({ name: "", instructions: "", workspace: S.project || (S.projects[0] && S.projects[0].path) || "",
      mode: "all", effort: "off", max_steps: 80, schedule: { type: "manual" }, enabled: true }, template || {}, agent || {}, draft || {});
    const sched = Object.assign({ type: "manual", hours: 24, at: "09:00", days: "all" }, a.schedule || {});
    const name = h("input", { class: "input", value: a.name, placeholder: "e.g. Nightly test fixer", maxlength: "80" });
    const ws = h("select", { class: "input" });
    const fillWs = (selected) => {
      ws.textContent = "";
      const paths = S.projects.map((p) => p.path);
      if (selected && !paths.includes(selected)) paths.unshift(selected);
      for (const p of paths) ws.append(h("option", { value: p, selected: p === selected }, `${H.base(p)} — ${H.tildify(p)}`));
      ws.append(h("option", { value: "__pick" }, "Choose a folder…"));
    };
    fillWs(a.workspace);
    let lastWs = a.workspace;
    ws.addEventListener("change", async () => {
      if (ws.value !== "__pick") { lastWs = ws.value; return; }
      const p = await H.pickFolder({ title: "Choose the agent's project folder", ok: "Use this folder" });
      fillWs(p || lastWs);
      if (p) lastWs = p;
      // The picker closed the editor's layer; reopen with the current values.
      reopen();
    });
    const instr = h("textarea", { class: "input", rows: "7", placeholder: "What should the agent do? Be specific about the goal, the limits (for example: do not commit), and what the final report should contain." });
    instr.value = a.instructions;
    const sType = h("div", { class: "seg", role: "radiogroup" });
    const sOpts = h("div", { class: "sched-opts" });
    const hours = h("input", { class: "input num", type: "number", min: "1", max: "168", value: sched.hours });
    const at = h("input", { class: "input num", type: "time", value: sched.at });
    const days = h("select", { class: "input" }, h("option", { value: "all", selected: sched.days !== "weekdays" }, "every day"),
      h("option", { value: "weekdays", selected: sched.days === "weekdays" }, "on weekdays"));
    let type = sched.type;
    const renderSched = () => {
      sType.textContent = "";
      for (const [k, label] of [["manual", "Manual"], ["interval", "Every few hours"], ["daily", "Daily"]]) {
        sType.append(h("button", { type: "button", class: type === k ? "on" : "", onclick: () => { type = k; renderSched(); } }, label));
      }
      sOpts.textContent = "";
      if (type === "interval") sOpts.append(h("span", {}, "Every"), hours, h("span", {}, "hours"));
      else if (type === "daily") sOpts.append(h("span", {}, "At"), at, days);
      else sOpts.append(h("span", { class: "muted" }, "Runs only when you click “Run now”."));
    };
    renderSched();
    let mode = a.mode;
    const mSeg = h("div", { class: "seg", role: "radiogroup" });
    const mNote = h("div", { class: "field-note" });
    const renderMode = () => {
      mSeg.textContent = "";
      for (const k of ["ask", "edits", "all"]) mSeg.append(h("button", { type: "button", class: mode === k ? "on" : "", onclick: () => { mode = k; renderMode(); } }, H.MODES[k].label));
      const guards = ((S.config && S.config.always_ask) || []).map((g) => (H.GUARD_LABELS[g] || g).toLowerCase());
      mNote.textContent = H.MODES[mode].text + (mode === "all" && guards.length ? ` Still asks before: ${guards.join(", ")}.` : "") +
        (mode !== "all" ? " The agent pauses and notifies you when it needs approval." : "");
    };
    renderMode();
    const effortNow = a.effort || (a.thinking ? "high" : "off");
    const effort = h("select", { class: "input" }, H.EFFORTS.map((x) => h("option", { value: x.key, selected: x.key === effortNow }, `${x.label} · ${x.text}`)));
    const steps = h("input", { class: "input num", type: "number", min: "5", max: "500", value: a.max_steps });
    const enabled = h("input", { type: "checkbox", checked: a.enabled !== false });

    const field = (label, control, note) => h("label", { class: "field" }, h("span", { class: "f-label" }, label), control, note ? h("span", { class: "field-note" }, note) : null);
    const body = h("div", { class: "form" },
      field("Name", name),
      field("Project", ws),
      field("Task", instr),
      h("div", { class: "field" }, h("span", { class: "f-label" }, "Schedule"), sType, sOpts),
      h("div", { class: "field" }, h("span", { class: "f-label" }, "Permissions"), mSeg, mNote),
      h("div", { class: "field row" },
        h("label", { class: "check" }, h("span", {}, "Reasoning"), effort),
        h("label", { class: "check" }, h("span", {}, "Max steps"), steps)),
      agent && sched.type !== "manual" ? h("label", { class: "check" }, enabled, h("span", {}, "Run on schedule")) : null);

    const collect = () => {
      const schedule = { type };
      if (type === "interval") schedule.hours = parseInt(hours.value, 10) || 24;
      if (type === "daily") { schedule.at = at.value || "09:00"; schedule.days = days.value; }
      return { name: name.value, workspace: ws.value === "__pick" ? lastWs : ws.value, instructions: instr.value, mode,
        effort: effort.value, max_steps: parseInt(steps.value, 10) || 80, schedule, enabled: agent ? enabled.checked : true };
    };
    const save = async (close, run) => {
      try {
        const data = collect();
        const saved = agent ? await api("PATCH", `/api/agents/${agent.id}`, data) : await api("POST", "/api/agents", data);
        close(true);
        S.agentId = saved.id;
        await H.refreshProjects();
        await H.refreshAgents();
        H.setView("agents");
        if (run) runNow(saved);
        else toast(agent ? "Agent saved" : "Agent created");
      } catch (e) { toast(e.message, "error"); }
    };
    let m;
    const reopen = () => {
      const vals = collect();
      H.editAgent(agent, null, Object.assign({}, vals, { schedule: { type, hours: parseInt(hours.value, 10) || 24, at: at.value || "09:00", days: days.value } }));
    };
    m = H.modal({
      title: agent ? "Edit agent" : "New agent",
      text: agent ? null : "Agents run in the background with the model you use for chats. Chats always go first.",
      body, wide: true,
      actions: [
        agent ? { label: "Delete", kind: "danger ghost left", onclick: async (close) => {
          close(false);
          if (!(await H.confirm("Delete this agent?", `“${agent.name}” will be deleted. Its past runs stay in the list.`, { ok: "Delete", danger: true }))) return;
          try { await api("DELETE", `/api/agents/${agent.id}`); S.agentId = null; await H.refreshAgents(); toast("Agent deleted"); }
          catch (e) { toast(e.message, "error"); }
        } } : null,
        { label: "Cancel", kind: "ghost", value: false },
        agent ? null : { label: "Create and run", kind: "", onclick: (close) => save(close, true) },
        { label: agent ? "Save" : "Create", kind: "primary", submit: true, onclick: (close) => save(close, false) },
      ].filter(Boolean),
    });
    setTimeout(() => (agent ? instr : name).focus(), 40);
    return m;
  };
})();
