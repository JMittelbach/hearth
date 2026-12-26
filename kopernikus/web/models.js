/* Kopernikus web UI: the model catalog and model downloads. */
(function () {
  "use strict";
  const H = window.Kopernikus;
  const { $, h, icon, S, api, toast } = H;

  // ---------------------------------------------------------------- formatting
  H.gb = (bytes) => {
    const g = (bytes || 0) / 1e9;
    return (g >= 10 ? g.toFixed(0) : g.toFixed(1)) + " GB";
  };
  function eta(s) {
    if (s == null || s <= 0) return "";
    if (s < 60) return "less than a minute left";
    if (s < 3600) return `${Math.round(s / 60)} min left`;
    return `${(s / 3600).toFixed(1)} h left`;
  }
  function speed(bps) { return bps ? `${(bps / 1e6).toFixed(bps >= 1e8 ? 0 : 1)} MB/s` : ""; }
  H.downloadLine = (d) => {
    if (!d) return "";
    if (!d.total) return "Starting the download…";
    if (d.done >= d.total) return `100 % · ${H.gb(d.total)}`;
    return [`${Math.floor(d.pct)} %`, `${H.gb(d.done)} of ${H.gb(d.total)}`, speed(d.speed), eta(d.eta_s)].filter(Boolean).join(" · ");
  };
  H.modelLabel = (id) => {
    const m = catalog().find((x) => x.id === id);
    if (m) return m.name;
    if (S.engine && S.engine.model === id && S.engine.label) return S.engine.label;
    return H.shortModel(id);
  };

  // ---------------------------------------------------------------- state
  let data = null;          // the last /api/models answer
  let dialog = null;        // the open Models dialog: { el, close, render }
  let fast = null;          // quicker status polling while a download runs
  const catalog = () => (data && data.catalog) || [];

  H.activeDownloads = () => Object.values(S.downloads || {}).filter((d) => d.state === "downloading");
  H.downloadOf = (id) => {
    const d = (S.downloads || {})[id];
    return d && d.state === "downloading" ? d : null;
  };

  /** Called with the downloads of every status poll. */
  H.onDownloads = function onDownloads(next) {
    const prev = S.downloads || {};
    S.downloads = next || {};
    let changed = false;
    for (const [id, d] of Object.entries(S.downloads)) {
      const was = prev[id];
      if (was && was.state === "downloading" && d.state !== "downloading") {
        changed = true;
        if (d.state === "done") toast(d.use ? `${H.modelLabel(id)} is downloaded and loading` : `${H.modelLabel(id)} is downloaded`);
        else if (d.state === "error") toast(`${H.modelLabel(id)}: ${d.error}`, "error");
      }
    }
    if (changed || H.activeDownloads().length || Object.keys(prev).length !== Object.keys(S.downloads).length) {
      if (changed) loadData(true);
      else if (dialog) dialog.render();
    }
    const active = H.activeDownloads().length > 0 || (S.engine && S.engine.state === "downloading");
    if (active && !fast) fast = setInterval(H.pollStatus, 1000);
    if (!active && fast) { clearInterval(fast); fast = null; }
  };

  async function loadData(fresh) {
    try { data = await api("GET", "/api/models" + (fresh ? "?fresh=1" : "")); } catch (e) { toast(e.message, "error"); return null; }
    if (dialog) dialog.render();
    H.renderWelcome && H.renderWelcome();
    return data;
  }
  H.modelsData = () => data;
  H.loadModels = loadData;

  // ---------------------------------------------------------------- actions
  H.downloadModel = async function downloadModel(id, use) {
    const m = catalog().find((x) => x.id === id);
    if (m && m.fit === "too_big") {
      const wasOpen = !!dialog;
      const ok = await H.confirm(`Download ${m.name}?`, `It needs about ${m.need_gb} GB of memory and this computer has ${Math.round(data.memory_gb)} GB, so it will not run well.`, { ok: "Download anyway" });
      if (wasOpen) H.openModels();
      if (!ok) return;
    }
    try {
      const r = await api("POST", "/api/models/download", { model: id, use: !!use });
      S.downloads = Object.assign({}, S.downloads, { [r.download.repo]: r.download });
      H.onDownloads(S.downloads);
      if (dialog) dialog.render();
      H.renderModelChip && H.renderModelChip();
    } catch (e) { toast(e.message, "error"); }
  };

  H.cancelDownload = async function cancelDownload(id) {
    try { await api("POST", "/api/models/cancel", { model: id }); } catch (e) { toast(e.message, "error"); }
    await H.pollStatus();
    loadData(true);
  };

  H.useModel = async function useModel(id) {
    try {
      const r = await api("POST", "/api/models/load", { model: id });
      if (r.downloading) { H.onDownloads(Object.assign({}, S.downloads, { [id]: r.download })); toast(`Downloading ${H.modelLabel(id)} first…`); }
      else toast(`Loading ${H.modelLabel(id)}…`);
      if (S.config) S.config.model = id;
      H.pollStatus();
      if (dialog) dialog.render();
    } catch (e) { toast(e.message, "error"); }
  };

  async function remove(id, label, partial) {
    const ok = await H.confirm(partial ? `Remove the partial download of ${label}?` : `Remove ${label}?`,
      partial ? "The part that was already downloaded is deleted." : "The model is deleted from this computer. You can download it again later.",
      { ok: "Remove", danger: true });
    if (!ok) { H.openModels(); return; }
    try {
      const r = await api("POST", "/api/models/delete", { model: id });
      toast(`Removed ${label}` + (r.freed_gb ? `, ${r.freed_gb} GB freed` : ""));
    } catch (e) { toast(e.message, "error"); }
    H.openModels();
  }

  // ---------------------------------------------------------------- the Models dialog
  let family = "";          // the family filter of the Models dialog ("" = all)
  let showBig = false;      // the models that are too big for this computer are folded away

  const SPEED = { fast: ["Fast here", "ok"], ok: ["Medium speed here", ""], slow: ["Slow here", "warn"] };

  function chips(m, section) {
    const out = [];
    if (m.fit === "tight") out.push(h("span", { class: "mc warn", title: "It runs, but other apps may get slow while it works" }, `Needs about ${m.need_gb} GB, may be slow here`));
    else if (m.fit === "too_big") out.push(h("span", { class: "mc bad" }, `Needs about ${m.need_gb} GB of memory`));
    else if (m.fit === "fits" && section === "mine") out.push(h("span", { class: "mc ok" }, icon("check"), "Fits this computer"));
    if (m.speed && m.fit !== "too_big") {
      const [label, cls] = SPEED[m.speed];
      out.push(h("span", { class: "mc " + cls, title: `About ${m.tps} tokens per second on this computer (an estimate)` }, label));
    }
    if (m.thinking) out.push(h("span", { class: "mc" }, "Thinks"));
    if (m.vision) out.push(h("span", { class: "mc" }, "Images"));
    if (m.tools === "basic") out.push(h("span", { class: "mc", title: "Fine for simple tool calls; may lose track in long tasks" }, "Weaker with tools"));
    if (m.update) out.push(h("span", { class: "mc warn", title: "Run kop update in a terminal to add what this model needs" }, "Needs kop update"));
    return out;
  }

  function action(m, current) {
    const d = H.downloadOf(m.id);
    if (d) return h("button", { class: "btn sm ghost", type: "button", onclick: () => H.cancelDownload(m.id) }, "Cancel");
    if (m.installed) {
      if (m.id === current) return h("span", { class: "in-use" }, icon("check"), "In use");
      return h("div", { class: "mrow-actions" },
        h("button", { class: "icon-btn sm", type: "button", title: "Remove from this computer", "aria-label": `Remove ${m.name}`, html: icon("trash"),
          onclick: () => remove(m.id, m.name) }),
        h("button", { class: "btn sm", type: "button", onclick: () => H.useModel(m.id) }, "Use"));
    }
    if (m.partial) {
      return h("div", { class: "mrow-actions" },
        h("button", { class: "icon-btn sm", type: "button", title: "Remove the partial download", "aria-label": `Remove the partial download of ${m.name}`, html: icon("trash"),
          onclick: () => remove(m.id, m.name, true) }),
        h("button", { class: "btn sm", type: "button", onclick: () => H.downloadModel(m.id) }, icon("download"), "Resume"));
    }
    return h("button", { class: "btn sm" + (m.fit === "too_big" ? " ghost" : ""), type: "button", onclick: () => H.downloadModel(m.id) }, icon("download"), "Download");
  }

  /** "Alibaba · 35B, 3B active · 4-bit · 20 GB" */
  function meta(m) {
    const params = m.params_b ? (m.moe && m.active_b < m.params_b ? `${m.params_b}B, ${m.active_b}B active` : `${m.params_b}B`) : null;
    return [m.maker, params, m.bits ? `${m.bits}-bit` : null, m.size_gb ? `${(+m.size_gb).toFixed(1)} GB` : null].filter(Boolean).join(" · ");
  }

  function row(m, current, section) {
    const d = H.downloadOf(m.id);
    return h("div", { class: "mrow" + (m.id === current ? " current" : "") + (m.fit === "too_big" && !m.installed ? " dim" : ""), "data-id": m.id },
      h("div", { class: "mrow-icon", html: chipArt(m) }),
      h("div", { class: "mrow-main" },
        h("div", { class: "mrow-title" }, h("b", {}, m.name), m.new ? h("span", { class: "mc new" }, "New") : null,
          m.uncensored ? h("span", { class: "mc uncensored", title: "Its refusals were removed: it answers requests other models decline. You are responsible for what you do with it." }, "Uncensored") : null,
          m.id === (data && data.recommended) && !m.installed ? h("span", { class: "mc rec" }, "Recommended") : null,
          h("span", { class: "mrow-meta" }, meta(m))),
        m.text ? h("div", { class: "mrow-text" }, m.text) : null,
        d ? h("div", { class: "mrow-progress" },
          h("div", { class: "bar" }, h("span", { style: { width: Math.max(2, d.pct) + "%" } })),
          h("div", { class: "mrow-dl" }, H.downloadLine(d)))
          : h("div", { class: "mrow-chips" }, chips(m, section))),
      h("div", { class: "mrow-side" }, action(m, current)));
  }

  /** A small pixel chip, filled by how big the model is. */
  function chipArt(m) {
    const size = m.size_gb || 0;
    const level = size < 4 ? 1 : size < 10 ? 2 : size < 22 ? 3 : 4;
    let cells = "";
    for (let i = 0; i < 4; i++) {
      const on = i < level;
      cells += `<rect x="${5 + (i % 2) * 4}" y="${5 + Math.floor(i / 2) * 4}" width="3" height="3" fill="${on ? "currentColor" : "none"}" stroke="currentColor" stroke-width="${on ? 0 : 0.6}" opacity="${on ? 1 : 0.5}"/>`;
    }
    const pins = [6, 9, 12].map((p) => `<rect x="${p}" y="1" width="1" height="2"/><rect x="${p}" y="17" width="1" height="2"/><rect x="1" y="${p}" width="2" height="1"/><rect x="17" y="${p}" width="2" height="1"/>`).join("");
    return `<svg viewBox="0 0 20 20" width="30" height="30" shape-rendering="crispEdges" aria-hidden="true"><g fill="currentColor" opacity=".55">${pins}</g><rect x="3" y="3" width="14" height="14" rx="1" fill="none" stroke="currentColor" stroke-width="1"/>${cells}</svg>`;
  }

  /** A pixel computer for the "This computer" box. */
  const COMPUTER_ART = `<svg viewBox="0 0 20 20" width="34" height="34" shape-rendering="crispEdges" aria-hidden="true"><rect x="2" y="3" width="16" height="11" fill="none" stroke="currentColor" stroke-width="1"/><rect x="4" y="5" width="12" height="7" fill="currentColor" opacity=".22"/><rect x="5" y="6" width="2" height="1" fill="currentColor"/><rect x="5" y="8" width="5" height="1" fill="currentColor" opacity=".7"/><rect x="5" y="10" width="3" height="1" fill="currentColor" opacity=".7"/><rect x="8" y="15" width="4" height="1" fill="currentColor"/><rect x="5" y="16" width="10" height="1" fill="currentColor"/></svg>`;

  function otherModels() {
    const known = new Set(catalog().map((m) => m.id));
    return ((data && data.models) || []).filter((m) => !known.has(m.id)).map((m) => ({
      id: m.id, name: H.shortModel(m.id), size_gb: m.size_gb, bits: m.bits, installed: true,
      vision: m.vision, thinking: m.thinking, fit: null,
    }));
  }

  function computerBox() {
    const hw = (data && data.hardware) || {};
    const summary = hw.summary || `${Math.round(data.memory_gb || 0)} GB of memory`;
    return h("div", { class: "models-hw" },
      h("div", { class: "models-hw-icon", html: COMPUTER_ART }),
      h("div", { class: "models-hw-main" },
        h("div", { class: "models-hw-title" }, "This computer"),
        h("div", { class: "models-hw-text" }, `${summary} · ${Math.round(data.free_gb || 0)} GB free on disk`),
        hw.note ? h("div", { class: "models-hw-note" }, hw.note) : null));
  }

  function pickCard(m, kind, why, current) {
    return h("div", { class: "mpick" },
      h("div", { class: "mpick-kind" }, kind),
      h("div", { class: "mpick-name" }, m.name, h("span", { class: "mrow-meta" }, m.size_gb ? ` · ${(+m.size_gb).toFixed(1)} GB` : "")),
      h("div", { class: "mpick-why" }, why),
      h("div", { class: "mpick-act" }, action(m, current)));
  }

  function picks(current) {
    const byId = (id) => catalog().find((x) => x.id === id);
    const rec = byId(data.recommended), smart = byId(data.smarter);
    const cards = [];
    if (rec) cards.push(pickCard(rec, "Start with", rec.text || "Fits this computer.", current));
    if (smart) cards.push(pickCard(smart, "Smarter, still quick here", smart.text || "", current));
    return cards.length ? h("div", { class: "models-picks" }, cards) : null;
  }

  function filters(render) {
    const present = new Set(catalog().map((m) => m.family));
    const fams = ((data && data.families) || []).filter((f) => present.has(f.id));
    if (fams.length < 2) return null;
    const chip = (id, label, title) => h("button", { class: "mfilter" + (family === id ? " on" : ""), type: "button", title: title || "",
      "aria-pressed": family === id ? "true" : "false", onclick: () => { family = id; render(); } }, label);
    return h("div", { class: "models-filter", role: "group", "aria-label": "Show models of one family" },
      chip("", "All"), ...fams.map((f) => chip(f.id, f.name, `${f.name} models by ${f.maker}`)));
  }

  H.openModels = async function openModels() {
    if (!data) await loadData(true);
    if (!data) return;
    const body = h("div", { class: "models" });
    const custom = h("input", { class: "input mono", placeholder: "mlx-community/…", spellcheck: "false", "aria-label": "Hugging Face model name" });
    const add = () => {
      const v = custom.value.trim();
      if (v) H.downloadModel(v);
    };
    custom.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } });
    function render() {
      const current = (S.engine && S.engine.model) || (S.config && S.config.model);
      const scroller = body.closest(".modal-body") || body;
      const keep = scroller.scrollTop;
      const focused = document.activeElement === custom;
      body.textContent = "";
      body.append(computerBox());
      const top = picks(current);
      if (top) body.append(top);
      const bar = filters(render);
      if (bar) body.append(bar);
      const shown = catalog().filter((m) => !family || m.family === family);
      const mine = shown.filter((m) => m.installed).concat(family ? [] : otherModels());
      const rest = shown.filter((m) => !m.installed);
      const group = (fit) => rest.filter((m) => (fit === "fits" ? (m.fit === "fits" || !m.fit || m.fit === "unknown") : m.fit === fit));
      const sec = (title, list, section, extra) => {
        if (!list.length) return;
        body.append(h("div", { class: "models-sec" }, h("span", {}, title), extra || null), ...list.map((m) => row(m, current, section)));
      };
      sec("On this computer", mine, "mine");
      sec("Runs well here", group("fits"), "fits");
      sec("Runs, but tight here", group("tight"), "tight");
      const big = group("too_big");
      if (big.length) {
        const toggle = h("button", { class: "models-more", type: "button", "aria-expanded": showBig ? "true" : "false",
          onclick: () => { showBig = !showBig; render(); } }, showBig ? "Hide" : `Show ${big.length}`);
        if (showBig) sec("Too big for this computer", big, "big", toggle);
        else body.append(h("div", { class: "models-sec" }, h("span", {}, "Too big for this computer"), toggle));
      }
      const pending = Object.values(S.downloads || {}).filter((d) => d.state === "downloading" && !catalog().some((m) => m.id === d.repo));
      for (const d of pending) body.append(row({ id: d.repo, name: H.shortModel(d.repo) }, current, "mine"));
      body.append(h("div", { class: "models-sec" }, h("span", {}, "Another model")),
        h("div", { class: "models-custom" }, custom, h("button", { class: "btn sm", type: "button", onclick: add }, icon("download"), "Download")),
        h("p", { class: "models-note" }, "Any MLX model from Hugging Face. Kopernikus reads the tool calls of the families above and of most models like them; Qwen models are the ones tested most."));
      scroller.scrollTop = keep;
      if (focused) custom.focus({ preventScroll: true });
    }
    const m = H.modal({ title: "Models", body, wide: true, focus: ".modal-foot button.primary",
      actions: [{ label: "Done", kind: "primary", value: true, submit: true }],
      onclose: () => { dialog = null; } });
    m.el.classList.add("models-modal");
    const foot = m.el.querySelector(".modal-foot");
    if (foot) foot.prepend(h("span", { class: "left models-where" }, "Stored in ", h("code", {}, data.cache)));
    dialog = { el: m.el, close: m.close, render };
    render();
    loadData(true);
  };
})();
