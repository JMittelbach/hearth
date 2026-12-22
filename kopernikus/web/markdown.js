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
  function inline(src) {
    const codes = [];
    let s = src.replace(/`([^`\n]+)`/g, (_, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000`; });
    s = esc(s);
    s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, t, u) =>
      `<a href="${u}" target="_blank" rel="noopener noreferrer">${t}</a>`);
    s = s.replace(/(^|[\s(])(https?:\/\/[^\s<)]+[^\s<).,;:!?])/g, (_, p, u) =>
      `${p}<a href="${u}" target="_blank" rel="noopener noreferrer">${u}</a>`);
    s = s.replace(/\*\*([^*\n]+?)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^\w])__([^_\n]+?)__(?!\w)/g, "$1<strong>$2</strong>");
    s = s.replace(/(^|[^\w*])\*([^*\n]+?)\*(?!\w)/g, "$1<em>$2</em>");
    s = s.replace(/(^|[^\w])_([^_\n]+?)_(?!\w)/g, "$1<em>$2</em>");
    s = s.replace(/~~([^~\n]+?)~~/g, "<del>$1</del>");
    return s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${esc(codes[+i])}</code>`);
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

  function codeBlock(code, lang) {
    const label = lang || "code";
    return `<div class="codeblock"><div class="cb-head"><span>${esc(label)}</span>` +
      `<button class="cb-copy" type="button">Copy</button></div>` +
      `<pre><code>${highlight(code, lang)}</code></pre></div>`;
  }

  function splitRow(line) {
    let s = line.trim();
    if (s.startsWith("|")) s = s.slice(1);
    if (s.endsWith("|")) s = s.slice(0, -1);
    return s.split("|").map((c) => c.trim());
  }

  function renderList(lines) {
    // lines: [{indent, ordered, text}] -> nested lists by indentation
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
      if (!top || it.indent > top.indent) {
        const start = it.ordered && it.start !== 1 ? ` start="${it.start}"` : "";
        html += `<${tag}${start}><li>`;
        stack.push({ indent: it.indent, tag });
      } else {
        html += "</li><li>";
      }
      html += inline(it.text);
    }
    while (stack.length) html += `</li></${stack.pop().tag}>`;
    return html;
  }

  function render(src) {
    const lines = (src || "").replace(/\r\n?/g, "\n").split("\n");
    let html = "", i = 0;
    const isBlockStart = (l) => RX.fence.test(l) || RX.heading.test(l) || RX.quote.test(l) || RX.item.test(l) || RX.hr.test(l);
    while (i < lines.length) {
      const line = lines[i];
      let m;
      if (!line.trim()) { i++; continue; }
      if ((m = line.match(RX.fence))) {
        const fence = m[1], lang = m[2], body = [];
        i++;
        while (i < lines.length && !lines[i].trim().startsWith(fence)) body.push(lines[i++]);
        i++;
        html += codeBlock(body.join("\n"), lang);
        continue;
      }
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
      if (RX.item.test(line)) {
        const items = [];
        while (i < lines.length) {
          const l = lines[i];
          const im = l.match(RX.item);
          if (im) {
            const ordered = /\d/.test(im[2]);
            items.push({ indent: im[1].replace(/\t/g, "    ").length, ordered, start: ordered ? parseInt(im[2], 10) : 1, text: im[3] });
            i++;
          } else if (l.trim() && /^\s{2,}/.test(l) && items.length && !RX.fence.test(l)) {
            items[items.length - 1].text += " " + l.trim();
            i++;
          } else if (!l.trim() && i + 1 < lines.length && RX.item.test(lines[i + 1])) {
            i++;
          } else break;
        }
        html += renderList(items);
        continue;
      }
      if (line.includes("|") && i + 1 < lines.length && RX.tableSep.test(lines[i + 1])) {
        const head = splitRow(line);
        i += 2;
        let t = "<table><thead><tr>" + head.map((c) => `<th>${inline(c)}</th>`).join("") + "</tr></thead><tbody>";
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
          t += "<tr>" + splitRow(lines[i]).map((c) => `<td>${inline(c)}</td>`).join("") + "</tr>";
          i++;
        }
        html += t + "</tbody></table>";
        continue;
      }
      const para = [line];
      i++;
      while (i < lines.length && lines[i].trim() && !isBlockStart(lines[i])) para.push(lines[i++]);
      html += `<p>${para.map(inline).join("<br>")}</p>`;
    }
    return html;
  }

  window.KopernikusMD = { render, highlight, esc };
})();
