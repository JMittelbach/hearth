/* Small, safe Markdown renderer with light syntax highlighting.
   All input is escaped first; only known tags are produced. Unclosed code fences
   (while an answer is still streaming) render as code blocks. */
(function () {
  "use strict";

  const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

  // ---------------------------------------------------------------- highlighting
  const KEYWORDS = new Set(("and as assert async await break case catch class const continue def default del delete do " +
    "elif else enum except export extends False false final finally fn for from func function go if impl import in " +
    "interface is lambda let loop match mod mut new nil None nonlocal not null of or package pass pub raise return " +
    "self Self static struct super switch this throw throws True true try type typeof use var void while with yield " +
    "public private protected readonly echo fi then done esac local").split(" "));
  const HASH = new Set(["py", "python", "sh", "bash", "zsh", "shell", "console", "rb", "ruby", "yaml", "yml", "toml",
    "r", "perl", "pl", "makefile", "make", "dockerfile", "ini", "conf", "nix", "elixir", "ex"]);
  const SLASH = new Set(["js", "javascript", "jsx", "ts", "typescript", "tsx", "c", "h", "cpp", "c++", "cc", "hpp",
    "java", "go", "rust", "rs", "swift", "kotlin", "kt", "scala", "php", "cs", "csharp", "dart", "css", "scss",
    "less", "json5", "jsonc", "zig", "groovy"]);
  const PLAIN = new Set(["", "text", "txt", "plain", "diff", "patch", "log", "output", "md", "markdown"]);

  function highlight(code, lang) {
    lang = (lang || "").toLowerCase();
    if (PLAIN.has(lang)) return lang === "diff" || lang === "patch" ? highlightDiff(code) : esc(code);
    const comment = HASH.has(lang) ? "#[^\\n]*" : SLASH.has(lang) ? "\\/\\/[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/" : null;
    const parts = [];
    if (comment) parts.push("(" + comment + ")"); else parts.push("(\\u0000)");
    parts.push("(\"\"\"[\\s\\S]*?\"\"\"|'''[\\s\\S]*?'''|\"(?:\\\\.|[^\"\\\\\\n])*\"|'(?:\\\\.|[^'\\\\\\n])*'|`(?:\\\\.|[^`\\\\])*`)");
    parts.push("(\\b\\d[\\d_]*(?:\\.\\d+)?(?:e[+-]?\\d+)?\\b)");
    parts.push("([A-Za-z_$][\\w$]*)");
    const rx = new RegExp(parts.join("|"), "g");
    let out = "", last = 0, m;
    while ((m = rx.exec(code))) {
      if (m[0] === "") { rx.lastIndex++; continue; }
      out += esc(code.slice(last, m.index));
      const t = esc(m[0]);
      if (m[1]) out += `<span class="tk-c">${t}</span>`;
      else if (m[2]) out += `<span class="tk-s">${t}</span>`;
      else if (m[3]) out += `<span class="tk-n">${t}</span>`;
      else if (m[4] && KEYWORDS.has(m[4])) out += `<span class="tk-k">${t}</span>`;
      else if (m[4] && code[rx.lastIndex] === "(") out += `<span class="tk-f">${t}</span>`;
      else out += t;
      last = rx.lastIndex;
    }
    return out + esc(code.slice(last));
  }

  function highlightDiff(code) {
    return code.split("\n").map((l) => {
      const e = esc(l);
      if (l.startsWith("+") && !l.startsWith("+++")) return `<span class="tk-s">${e}</span>`;
      if (l.startsWith("-") && !l.startsWith("---")) return `<span class="tk-n">${e}</span>`;
      if (l.startsWith("@@")) return `<span class="tk-c">${e}</span>`;
      return e;
    }).join("\n");
  }

  // ---------------------------------------------------------------- inline
  // A URL may contain balanced parentheses, as in Wikipedia links.
  // \u0000 marks kept HTML (see inline): a URL must never reach into it.
  const URL_RX = "https?:\\/\\/(?:[^\\s<>()\\u0000]|\\([^\\s<>()\\u0000]*\\))+";
  const link = (u, text) => `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${text}</a>`;

  function emphasis(s) {
    s = s.replace(/\*\*(?=\S)([^*\n]+?)(?<=\S)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^\w])__(?=\S)([^_\n]+?)(?<=\S)__(?!\w)/g, "$1<strong>$2</strong>");
    s = s.replace(/(^|[^\w*])\*(?=[^\s*])([^*\n]*?[^\s*])\*(?![\w*])/g, "$1<em>$2</em>");
    s = s.replace(/(^|[^\w])_(?=[^\s_])([^_\n]*?[^\s_])_(?!\w)/g, "$1<em>$2</em>");
    return s.replace(/~~(?=\S)([^~\n]+?)(?<=\S)~~/g, "<del>$1</del>");
  }

  // A file's preview shows its pictures: IMG turns ![alt](path) into the URL of a local
  // picture, or null (then the alt text shows). Chat answers never load pictures.
  let IMG = null;

  // Code, escapes, links and <br> are set aside first, so emphasis never reaches into them.
  function inline(src) {
    const kept = [];
    const keep = (html) => { kept.push(html); return `\u0000${kept.length - 1}\u0000`; };
    let s = src.replace(/\u0000/g, "\uFFFD");
    s = s.replace(/`([^`\n]+)`/g, (_, c) => keep(`<code>${esc(c)}</code>`));
    s = s.replace(/\\([\\`*_{}\[\]()#+\-.!|~<>])/g, (_, c) => keep(esc(c)));
    s = s.replace(/<br\s*\/?>/gi, () => keep("<br>"));
    if (IMG) {
      s = s.replace(/!\[([^\]\n\u0000]*)\]\(\s*<?([^)\s>\u0000]+)>?(?:\s+"[^"\n]*")?\s*\)/g, (_, alt, url) => {
        const src2 = IMG(url);
        return keep(src2 ? `<img src="${esc(src2)}" alt="${esc(alt)}" loading="lazy">`
          : `<span class="md-noimg" title="${esc(url)}">${esc(alt || url)}</span>`);
      });
    }
    s = s.replace(/(^|[^\w])(__[A-Za-z][A-Za-z0-9]*__)(?!\w)/g, (_, p, d) => p + keep(d));
    s = s.replace(new RegExp(`<(${URL_RX})>`, "g"), (_, u) => keep(link(u, esc(u))));
    s = s.replace(new RegExp(`\\[([^\\]\\n]+)\\]\\((${URL_RX})\\)`, "g"), (_, t, u) => keep(link(u, emphasis(esc(t)))));
    s = s.replace(new RegExp(`(^|[\\s(])(${URL_RX})`, "g"), (_, p, u) => {
      const tail = u.match(/[.,;:!?]+$|\)$/);
      const cut = tail && !(tail[0] === ")" && u.includes("(")) ? tail[0] : "";
      const url = cut ? u.slice(0, -cut.length) : u;
      return p + keep(link(url, esc(url))) + cut;
    });
    s = emphasis(esc(s));
    // kept HTML can hold earlier placeholders (code in a link's text): a few rounds at most
    for (let round = 0; round <= kept.length && s.includes("\u0000"); round++) {
      s = s.replace(/\u0000(\d+)\u0000/g, (_, i) => kept[+i] ?? "");
    }
    return s.replace(/\u0000/g, "");
  }

  // ---------------------------------------------------------------- blocks
  const RX = {
    fence: /^\s{0,3}(```+|~~~+)\s*([\w+#.-]*)/,
    heading: /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/,
    hr: /^\s{0,3}([-*_])(\s*\1){2,}\s*$/,
    quote: /^\s{0,3}>\s?/,
    item: /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/,
    tableSep: /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/,
  };
  const FENCE_ANY = /^\s*(```+|~~~+)\s*([\w+#.-]*)/;

  function codeBlock(code, lang) {
    const label = lang || "code";
    return `<div class="codeblock"><div class="cb-head"><span>${esc(label)}</span>` +
      `<button class="cb-copy" type="button">Copy</button></div>` +
      `<pre><code>${highlight(code, lang)}</code></pre></div>`;
  }

  // Cells split at pipes outside inline code; "\|" is a literal pipe.
  function splitRow(line) {
    let s = line.trim();
    if (s.startsWith("|")) s = s.slice(1);
    if (s.endsWith("|") && !s.endsWith("\\|")) s = s.slice(0, -1);
    const cells = [];
    let cell = "", code = false;
    for (let i = 0; i < s.length; i++) {
      const c = s[i];
      if (c === "\\" && s[i + 1] === "|") { cell += "|"; i++; continue; }
      if (c === "`") code = !code;
      if (c === "|" && !code) { cells.push(cell.trim()); cell = ""; continue; }
      cell += c;
    }
    cells.push(cell.trim());
    return cells;
  }

  const isTableStart = (lines, i) => lines[i].includes("|") && i + 1 < lines.length && RX.tableSep.test(lines[i + 1]);

  function renderTable(lines, i) {
    const head = splitRow(lines[i]);
    const align = splitRow(lines[i + 1]).map((c) =>
      /^:-+:$/.test(c) ? ' class="al-c"' : /^-+:$/.test(c) ? ' class="al-r"' : "");
    const cell = (tag, c, k) => `<${tag}${align[k] || ""}>${inline(c)}</${tag}>`;
    let t = "<table><thead><tr>" + head.map((c, k) => cell("th", c, k)).join("") + "</tr></thead><tbody>";
    i += 2;
    while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
      t += "<tr>" + splitRow(lines[i]).map((c, k) => cell("td", c, k)).join("") + "</tr>";
      i++;
    }
    return [t + "</tbody></table>", i];
  }

  function itemHtml(it) {
    let first = it.parts[0] || "";
    let box = "";
    const task = first.match(/^\[([ xX])\]\s+/);
    if (task) {
      box = `<span class="tick${task[1] === " " ? "" : " on"}"></span>`;
      first = first.slice(task[0].length);
    }
    let html = box + inline(first);
    for (const p of it.parts.slice(1)) html += p.html ? p.html : `<p>${inline(p)}</p>`;
    return [html, task ? ' class="task"' : ""];
  }

  function renderList(lines) {
    // lines: [{indent, ordered, parts}] -> nested lists by indentation
    let html = "";
    const stack = [];
    for (const it of lines) {
      const tag = it.ordered ? "ol" : "ul";
      while (stack.length && it.indent < stack[stack.length - 1].indent) {
        html += `</li></${stack.pop().tag}>`;
      }
      let top = stack[stack.length - 1];
      if (top && it.indent === top.indent && top.tag !== tag) {
        html += `</li></${stack.pop().tag}>`;
        top = stack[stack.length - 1];
      }
      const [body, cls] = itemHtml(it);
      if (!top || it.indent > top.indent) {
        const start = it.ordered && it.start !== 1 ? ` start="${it.start}"` : "";
        html += `<${tag}${start}><li${cls}>`;
        stack.push({ indent: it.indent, tag });
      } else {
        html += `</li><li${cls}>`;
      }
      html += body;
    }
    while (stack.length) html += `</li></${stack.pop().tag}>`;
    return html;
  }

  // A fenced block starting at lines[i]; its lines lose the fence's own indentation.
  function readFence(lines, i) {
    const m = lines[i].match(FENCE_ANY);
    const pad = lines[i].match(/^\s*/)[0].length;
    const fence = m[1].trim(), body = [];
    i++;
    while (i < lines.length && !lines[i].trim().startsWith(fence)) {
      const l = lines[i++];
      const lead = l.match(/^\s*/)[0].length;
      body.push(l.slice(Math.min(lead, pad)));
    }
    return [codeBlock(body.join("\n"), m[2]), i + 1];
  }

  function readList(lines, i) {
    const items = [];
    let blank = false;
    const isItem = (l) => RX.item.test(l) && !RX.hr.test(l);
    while (i < lines.length) {
      const l = lines[i];
      const last = items[items.length - 1];
      const lead = l.match(/^\s*/)[0].replace(/\t/g, "    ").length;
      if (isItem(l)) {
        const im = l.match(RX.item);
        const ordered = /\d/.test(im[2]);
        items.push({ indent: im[1].replace(/\t/g, "    ").length, ordered, start: ordered ? parseInt(im[2], 10) : 1, parts: [im[3]] });
        blank = false;
        i++;
      } else if (!l.trim()) {
        // Blank lines stay inside the list when another item or indented text follows.
        let j = i + 1;
        while (j < lines.length && !lines[j].trim()) j++;
        if (j < lines.length && (isItem(lines[j]) || /^\s{2,}\S/.test(lines[j]))) { blank = true; i = j; } else break;
      } else if (last && lead >= 2) {
        if (FENCE_ANY.test(l)) {
          const [code, next] = readFence(lines, i);
          last.parts.push({ html: code });
          i = next;
        } else {
          const tail = last.parts[last.parts.length - 1];
          if (blank || typeof tail !== "string") last.parts.push(l.trim());
          else last.parts[last.parts.length - 1] = tail + " " + l.trim();
          i++;
        }
        blank = false;
      } else break;
    }
    return [renderList(items), i];
  }

  function render(src) {
    const lines = (src || "").replace(/\r\n?/g, "\n").split("\n");
    let html = "", i = 0;
    const isBlockStart = (k) => {
      const l = lines[k];
      return RX.fence.test(l) || RX.heading.test(l) || RX.quote.test(l) || RX.item.test(l) || RX.hr.test(l) || isTableStart(lines, k);
    };
    while (i < lines.length) {
      const line = lines[i];
      let m, out;
      if (!line.trim()) { i++; continue; }
      if (RX.fence.test(line)) { [out, i] = readFence(lines, i); html += out; continue; }
      if ((m = line.match(RX.heading))) {
        const n = m[1].length;
        html += `<h${n}>${inline(m[2])}</h${n}>`;
        i++;
        continue;
      }
      if (RX.hr.test(line)) { html += "<hr>"; i++; continue; }
      if (RX.quote.test(line)) {
        const body = [];
        while (i < lines.length && RX.quote.test(lines[i])) body.push(lines[i++].replace(RX.quote, ""));
        html += `<blockquote>${render(body.join("\n"))}</blockquote>`;
        continue;
      }
      if (RX.item.test(line)) { [out, i] = readList(lines, i); html += out; continue; }
      if (isTableStart(lines, i)) { [out, i] = renderTable(lines, i); html += out; continue; }
      const para = [line];
      i++;
      while (i < lines.length && lines[i].trim() && !isBlockStart(i)) para.push(lines[i++]);
      html += `<p>${para.map(inline).join("<br>")}</p>`;
    }
    return html;
  }

  function renderWith(src, opts) {
    const before = IMG;
    IMG = (opts && opts.image) || null;
    try { return render(src); } finally { IMG = before; }
  }

  window.KopernikusMD = { render: (src, opts) => (opts ? renderWith(src, opts) : render(src)), highlight, esc };
})();
