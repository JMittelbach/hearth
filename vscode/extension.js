"use strict";
/* Hearth for VS Code: shows the Hearth UI in a sidebar view or an editor tab.
   The UI is served by the local Hearth service; this extension fetches its page,
   scripts and styles each time a view opens, so the UI always matches the
   installed service. */
const vscode = require("vscode");
const http = require("http");
const crypto = require("crypto");
const cp = require("child_process");
const os = require("os");
const path = require("path");
const fs = require("fs");

const LABEL = "local.hearth";

function baseUrl() {
  return vscode.workspace.getConfiguration("hearth").get("url", "http://127.0.0.1:7878").replace(/\/+$/, "");
}

function get(url, timeout = 2500) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, { timeout }, (res) => {
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => {
        if (res.statusCode === 200) resolve(Buffer.concat(chunks).toString("utf8"));
        else reject(new Error(`HTTP ${res.statusCode}`));
      });
    });
    req.on("timeout", () => req.destroy(new Error("timed out")));
    req.on("error", reject);
  });
}

function themeKind() {
  const k = vscode.window.activeColorTheme.kind;
  return k === vscode.ColorThemeKind.Light || k === vscode.ColorThemeKind.HighContrastLight ? "light" : "dark";
}

function workspaceFolder() {
  const folders = vscode.workspace.workspaceFolders;
  if (!folders || !folders.length) return null;
  const ed = vscode.window.activeTextEditor;
  if (ed) {
    const wf = vscode.workspace.getWorkspaceFolder(ed.document.uri);
    if (wf) return wf.uri.fsPath;
  }
  return folders[0].uri.fsPath;
}

const escHtml = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

function page(csp, head, body) {
  return `<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<meta name="viewport" content="width=device-width, initial-scale=1">${head}</head><body>${body}</body></html>`;
}

function messageHtml(title, text, buttons) {
  const nonce = crypto.randomBytes(16).toString("base64");
  const csp = `default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-${nonce}';`;
  const style = `<style>
    body{font-family:var(--vscode-font-family);font-size:var(--vscode-font-size);color:var(--vscode-foreground);
      padding:28px 18px;line-height:1.5}
    h2{font-size:15px;margin:0 0 6px} p{color:var(--vscode-descriptionForeground);margin:0 0 16px}
    code{font-family:var(--vscode-editor-font-family)}
    button{background:var(--vscode-button-background);color:var(--vscode-button-foreground);border:0;
      padding:6px 14px;border-radius:4px;cursor:pointer;margin:0 6px 6px 0}
    button.secondary{background:var(--vscode-button-secondaryBackground);color:var(--vscode-button-secondaryForeground)}
  </style>`;
  const btns = buttons.map((b, i) => `<button class="${i ? "secondary" : ""}" data-type="${b.type}">${escHtml(b.label)}</button>`).join("");
  const script = `<script nonce="${nonce}">const vs=acquireVsCodeApi();
    document.querySelectorAll("button").forEach(b=>b.onclick=()=>{b.disabled=true;vs.postMessage({type:b.dataset.type});});</script>`;
  return page(csp, style, `<h2>${escHtml(title)}</h2><p>${text}</p>${btns}${script}`);
}

/** Build the webview page: the service's index.html with every stylesheet and
    script inlined (webviews cannot load scripts from http URLs). */
async function buildHtml() {
  const url = baseUrl();
  let index;
  try {
    index = await get(url + "/");
  } catch (e) {
    return messageHtml("Hearth is not running",
      `The Hearth service is not reachable at <code>${escHtml(url)}</code> (${escHtml(e.message)}).`,
      [{ type: "start", label: "Start Hearth" }, { type: "retry", label: "Try again" }]);
  }
  const head = (index.match(/<head[^>]*>([\s\S]*?)<\/head>/) || [, ""])[1];
  const sheets = [...head.matchAll(/<link[^>]+rel="stylesheet"[^>]+href="([^"]+)"/g)].map((m) => m[1]);
  const scripts = [...index.matchAll(/<script[^>]+src="([^"]+)"[^>]*><\/script>/g)].map((m) => m[1]);
  let css, js;
  try {
    [css, js] = await Promise.all([
      Promise.all(sheets.map((p) => get(url + p))),
      Promise.all(scripts.map((p) => get(url + p))),
    ]);
  } catch (e) {
    return messageHtml("Hearth could not be loaded", `Loading the interface failed (${escHtml(e.message)}).`,
      [{ type: "retry", label: "Try again" }]);
  }
  const nonce = crypto.randomBytes(16).toString("base64");
  const csp = [`default-src 'none'`, `img-src ${url} data:`, `font-src ${url} data:`, `style-src 'unsafe-inline'`,
    `script-src 'nonce-${nonce}'`, `connect-src ${url}`].join("; ");
  const body = (index.match(/<body[^>]*>([\s\S]*)<\/body>/) || [, ""])[1]
    .replace(/<script[^>]*><\/script>/g, "")
    .replace(/(src|href)="\/static\//g, `$1="${url}/static/`);
  const cfg = JSON.stringify({ api: url, embed: "vscode", workspace: workspaceFolder(), theme: themeKind() })
    .replace(/</g, "\\u003c");
  const safe = (code) => code.replace(/<\/script/gi, "<\\/script");
  const styles = css.map((c) => `<style>${c.replace(/<\/style/gi, "<\\/style")}</style>`).join("");
  return page(csp, styles,
    `${body}<script nonce="${nonce}">window.HEARTH_CONFIG=${cfg};</script>` +
    js.map((code) => `<script nonce="${nonce}">${safe(code)}</script>`).join(""));
}

function hearthBinary() {
  return [path.join(os.homedir(), ".local/bin/hearth"), path.join(os.homedir(), ".hearth/venv/bin/hearth")]
    .find((p) => fs.existsSync(p));
}

function startDaemon() {
  const uid = os.userInfo().uid;
  return new Promise((resolve) => {
    cp.execFile("launchctl", ["kickstart", `gui/${uid}/${LABEL}`], (err) => {
      if (err) {
        const bin = hearthBinary();
        if (!bin) {
          vscode.window.showErrorMessage("Hearth is not installed. Run ./install.sh in your Hearth checkout.");
          return resolve(false);
        }
        const child = cp.spawn(bin, ["serve"], { detached: true, stdio: "ignore" });
        child.unref();
      }
      let tries = 0;
      const poll = () => get(baseUrl() + "/api/status", 800).then(() => resolve(true), () => {
        if (++tries > 40) {
          vscode.window.showErrorMessage("Hearth did not start. See ~/.hearth/logs/hearth.log");
          resolve(false);
        } else setTimeout(poll, 250);
      });
      poll();
    });
  });
}

class Hearth {
  constructor(context) {
    this.context = context;
    this.webviews = new Set();
    this.view = null;
  }

  async attach(webview) {
    webview.options = { enableScripts: true, localResourceRoots: [] };
    this.webviews.add(webview);
    webview.onDidReceiveMessage((m) => this.onMessage(m, webview));
    webview.html = messageHtml("Hearth", "Loading…", []);
    webview.html = await buildHtml();
  }

  async onMessage(m, webview) {
    try {
      if (m.type === "openFile" && m.path) {
        const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(m.path));
        const line = Math.max(0, (m.line || 1) - 1);
        await vscode.window.showTextDocument(doc, { selection: new vscode.Range(line, 0, line, 0),
          preview: true, viewColumn: vscode.ViewColumn.One });
      } else if (m.type === "start") {
        await startDaemon();
        webview.html = await buildHtml();
      } else if (m.type === "retry" || m.type === "reload") {
        webview.html = await buildHtml();
      } else if (m.type === "openExternal" && m.url) {
        await vscode.env.openExternal(vscode.Uri.parse(m.url));
      }
    } catch (e) {
      vscode.window.showErrorMessage("Hearth: " + (e.message || e));
    }
  }

  post(msg) {
    for (const w of this.webviews) w.postMessage(msg);
  }

  async reloadAll() {
    for (const w of this.webviews) w.html = await buildHtml();
  }

  /** Show the sidebar view (opening it if needed), then send it a message. */
  async reveal(msg) {
    const fresh = !this.view;
    if (fresh) await vscode.commands.executeCommand("hearth.chat.focus");
    else this.view.show(true);
    if (msg) setTimeout(() => this.post(msg), fresh ? 900 : 50);
  }

  openPanel() {
    const panel = vscode.window.createWebviewPanel("hearth.panel", "Hearth", vscode.ViewColumn.Beside,
      { enableScripts: true, retainContextWhenHidden: true });
    panel.iconPath = vscode.Uri.file(path.join(this.context.extensionPath, "media", "hearth.svg"));
    panel.onDidDispose(() => this.webviews.delete(panel.webview));
    this.attach(panel.webview);
  }

  // WebviewViewProvider
  resolveWebviewView(view) {
    this.view = view;
    view.onDidDispose(() => { this.webviews.delete(view.webview); this.view = null; });
    this.attach(view.webview);
  }
}

function activate(context) {
  const hearth = new Hearth(context);
  const cmd = (id, fn) => vscode.commands.registerCommand(id, fn);
  context.subscriptions.push(
    vscode.window.registerWebviewViewProvider("hearth.chat", hearth, { webviewOptions: { retainContextWhenHidden: true } }),
    cmd("hearth.open", () => hearth.openPanel()),
    cmd("hearth.newSession", () => hearth.reveal({ type: "newSession" })),
    cmd("hearth.agents", () => hearth.reveal({ type: "agents" })),
    cmd("hearth.settings", () => hearth.reveal({ type: "settings" })),
    cmd("hearth.reload", () => hearth.reloadAll()),
    cmd("hearth.openBrowser", () => vscode.env.openExternal(vscode.Uri.parse(baseUrl() + "/"))),
    cmd("hearth.start", async () => { if (await startDaemon()) await hearth.reloadAll(); }),
    cmd("hearth.addSelection", async () => {
      const ed = vscode.window.activeTextEditor;
      if (!ed || ed.selection.isEmpty) return;
      const sel = ed.selection;
      const rel = vscode.workspace.asRelativePath(ed.document.uri);
      const lines = sel.start.line === sel.end.line ? `${sel.start.line + 1}` : `${sel.start.line + 1}-${sel.end.line + 1}`;
      const text = `${rel}:${lines}\n\`\`\`${ed.document.languageId}\n${ed.document.getText(sel)}\n\`\`\`\n`;
      const fresh = !hearth.view;
      await hearth.reveal({ type: "insert", text });
      setTimeout(() => hearth.post({ type: "focus" }), fresh ? 1000 : 120);
    }),
    vscode.window.onDidChangeActiveColorTheme(() => hearth.post({ type: "theme", theme: themeKind() })),
    vscode.workspace.onDidChangeWorkspaceFolders(() => hearth.reloadAll()),
  );
}

function deactivate() {}

module.exports = { activate, deactivate };
