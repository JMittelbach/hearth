/* Kopernikus web UI: the terminal panel at the bottom (web app only).
   Real shells on this computer (terminal.py) shown by a small terminal emulator of our
   own: colors (16, 256 and true color), cursor movement, scroll regions, the alternate
   screen of full-screen programs (vim, less, top), bracketed paste, a scrollback of 5000
   lines, and the keys of xterm. One event stream carries every terminal's output. */
(function () {
  "use strict";
  const H = window.Kopernikus;
  const { $, h, icon, S, api, toast, VS } = H;

  // ================================================================ the emulator
  const GROUND = 0, ESC = 1, ESC_INT = 2, CSI = 3, OSC = 4, OSC_ESC = 5, STR = 6, STR_ESC = 7;
  const SCROLLBACK = 5000;
  const MAX_STYLES = 4096;         // color combinations before unused ones are dropped
  const DEC = { "`": "◆", a: "▒", b: "␉", c: "␌", d: "␍", e: "␊", f: "°", g: "±", h: "␤", i: "␋", j: "┘", k: "┐",
    l: "┌", m: "└", n: "┼", o: "⎺", p: "⎻", q: "─", r: "⎼", s: "⎽", t: "├", u: "┤", v: "┴", w: "┬", x: "│", y: "≤",
    z: "≥", "{": "π", "|": "≠", "}": "£", "~": "·" };

  function wcwidth(cp) {
    if ((cp >= 0x300 && cp <= 0x36f) || (cp >= 0x1ab0 && cp <= 0x1aff) || (cp >= 0x1dc0 && cp <= 0x1dff) ||
      (cp >= 0x20d0 && cp <= 0x20ff) || (cp >= 0xfe20 && cp <= 0xfe2f) || (cp >= 0xfe00 && cp <= 0xfe0f) ||
      (cp >= 0x200b && cp <= 0x200f) || cp === 0x2060 || (cp >= 0xe0100 && cp <= 0xe01ef)) return 0;
    if ((cp >= 0x1100 && cp <= 0x115f) || cp === 0x2329 || cp === 0x232a || (cp >= 0x2e80 && cp <= 0x303e) ||
      (cp >= 0x3041 && cp <= 0x33ff) || (cp >= 0x3400 && cp <= 0x4dbf) || (cp >= 0x4e00 && cp <= 0x9fff) ||
      (cp >= 0xa000 && cp <= 0xa4cf) || (cp >= 0xac00 && cp <= 0xd7a3) || (cp >= 0xf900 && cp <= 0xfaff) ||
      (cp >= 0xfe30 && cp <= 0xfe4f) || (cp >= 0xff00 && cp <= 0xff60) || (cp >= 0xffe0 && cp <= 0xffe6) ||
      (cp >= 0x1f300 && cp <= 0x1f64f) || (cp >= 0x1f680 && cp <= 0x1f6ff) || (cp >= 0x1f900 && cp <= 0x1f9ff) ||
      (cp >= 0x1fa70 && cp <= 0x1faff) || (cp >= 0x20000 && cp <= 0x3fffd)) return 2;
    return 1;
  }

  const blankLine = (cols, st = 0) => ({ c: new Array(cols).fill(" "), s: new Array(cols).fill(st), wrap: false });

  class Buffer {
    constructor(cols, rows, scrollback) {
      this.lines = [];
      for (let i = 0; i < rows; i++) this.lines.push(blankLine(cols));
      this.sb = scrollback ? [] : null;
      this.x = 0; this.y = 0; this.top = 0; this.bottom = rows - 1;
      this.pending = false;       // the cursor is past the last column: the next character wraps
      this.saved = null;
    }
  }

  const styleKey = (p) => `${p.fg ?? ""}|${p.bg ?? ""}|${p.b ? 1 : 0}${p.d ? 1 : 0}${p.i ? 1 : 0}${p.u ? 1 : 0}${p.v ? 1 : 0}${p.h ? 1 : 0}${p.s ? 1 : 0}`;

  class VT {
    constructor(cols, rows, reply) {
      this.cols = cols; this.rows = rows;
      this.reply = reply || (() => {});
      this.styles = [{}];
      this.styleIds = new Map([[styleKey({}), 0]]);
      this.decoder = new TextDecoder("utf-8");
      this.title = "";
      this.fullReset();
    }

    fullReset() {
      this.normal = new Buffer(this.cols, this.rows, true);
      this.alt = new Buffer(this.cols, this.rows, false);
      this.buf = this.normal;
      this.softReset();
      this.state = GROUND;
      this.params = ""; this.prefix = ""; this.inter = ""; this.osc = "";
      this.tabs = new Set();
      for (let x = 8; x < this.cols; x += 8) this.tabs.add(x);
      this.sbNew = []; this.sbCleared = true; this.sbDropped = 0;
      this.allDirty = true; this.dirty = new Set();
      this.last = " ";
    }

    softReset() {
      this.pen = {}; this.st = 0;
      this.autowrap = true; this.origin = false; this.insert = false; this.appCursor = false;
      this.cursorVisible = true; this.cursorShape = "block"; this.bracketed = false;
      this.mouse = 0; this.sgrMouse = false; this.focusEvents = false;
      this.g = ["B", "B"]; this.gl = 0; this.graphics = false;
      if (this.buf) { this.buf.top = 0; this.buf.bottom = this.rows - 1; }
    }

    // ---- input
    write(bytes) { this.feed(this.decoder.decode(bytes, { stream: true })); }

    feed(s) {
      const n = s.length;
      let i = 0;
      while (i < n) {
        const code = s.charCodeAt(i);
        const state = this.state;
        if (state === GROUND) {
          if (code >= 0x20 && code !== 0x7f) {
            let j = i + 1;
            while (j < n) { const c = s.charCodeAt(j); if (c < 0x20 || c === 0x7f) break; j++; }
            this.print(s, i, j);
            i = j;
          } else { this.control(code); i++; }
          continue;
        }
        const ch = s[i];
        if (state === ESC) {
          if (ch === "[") { this.state = CSI; this.params = ""; this.prefix = ""; this.inter = ""; }
          else if (ch === "]") { this.state = OSC; this.osc = ""; }
          else if (ch === "P" || ch === "_" || ch === "^" || ch === "X") this.state = STR;
          else if (code >= 0x20 && code <= 0x2f) { this.inter = ch; this.state = ESC_INT; }
          else if (code < 0x20) { this.control(code); }
          else { this.state = GROUND; this.esc(ch, ""); }
        } else if (state === ESC_INT) {
          if (code >= 0x20 && code <= 0x2f) this.inter += ch;
          else if (code < 0x20) this.control(code);
          else { this.state = GROUND; this.esc(ch, this.inter); }
        } else if (state === CSI) {
          if (code >= 0x30 && code <= 0x3b) { this.params += ch; if (this.params.length > 256) this.state = GROUND; }
          else if (code >= 0x3c && code <= 0x3f) { if (!this.params && !this.prefix) this.prefix = ch; else this.state = GROUND; }
          else if (code >= 0x20 && code <= 0x2f) this.inter += ch;
          else if (code >= 0x40 && code <= 0x7e) { this.state = GROUND; this.csi(ch); }
          else if (code === 0x1b) this.state = ESC;
          else if (code < 0x20) this.control(code);
          else this.state = GROUND;
        } else if (state === OSC) {
          if (code === 0x07) { this.state = GROUND; this.oscEnd(); }
          else if (code === 0x1b) this.state = OSC_ESC;
          else if (this.osc.length < 4096) this.osc += ch;
        } else if (state === OSC_ESC) {
          this.oscEnd();
          this.state = ch === "\\" ? GROUND : ESC;
          if (ch !== "\\") continue;            // a new escape sequence: read this character again
        } else if (state === STR) {
          if (code === 0x1b) this.state = STR_ESC;
          else if (code === 0x07) this.state = GROUND;
        } else if (state === STR_ESC) {
          this.state = ch === "\\" ? GROUND : ESC;
          if (ch !== "\\") continue;
        }
        i++;
      }
    }

    // ---- characters
    print(s, from, to) {
      const b = this.buf, cols = this.cols;
      for (let i = from; i < to; i++) {
        let cp = s.charCodeAt(i), ch = s[i];
        if (cp >= 0xd800 && cp <= 0xdbff && i + 1 < to) {
          const lo = s.charCodeAt(i + 1);
          if (lo >= 0xdc00 && lo <= 0xdfff) { cp = ((cp - 0xd800) << 10) + (lo - 0xdc00) + 0x10000; ch = s.slice(i, i + 2); i++; }
        }
        if (this.graphics && cp < 128 && DEC[ch]) ch = DEC[ch];
        const w = cp < 0x300 ? 1 : wcwidth(cp);
        if (w === 0) { this.combine(ch); continue; }
        if (b.pending) {
          b.pending = false;
          if (this.autowrap) { b.lines[b.y].wrap = true; b.x = 0; this.index(); }
        }
        if (w === 2 && b.x === cols - 1) {
          if (!this.autowrap) continue;
          b.lines[b.y].c[b.x] = " ";
          b.lines[b.y].wrap = true; b.x = 0; this.index();
        }
        const line = b.lines[b.y];
        if (this.insert) {
          line.c.splice(b.x, 0, ...new Array(w).fill(" ")); line.s.splice(b.x, 0, ...new Array(w).fill(this.st));
          line.c.length = cols; line.s.length = cols;
        }
        if (line.c[b.x] === "" && b.x > 0) line.c[b.x - 1] = " ";          // over the right half of a wide character
        if (w === 1 && line.c[b.x + 1] === "") line.c[b.x + 1] = " ";      // over the left half of one
        line.c[b.x] = ch; line.s[b.x] = this.st;
        if (w === 2) { line.c[b.x + 1] = ""; line.s[b.x + 1] = this.st; }
        this.dirty.add(b.y);
        this.last = ch;
        b.x += w;
        if (b.x >= cols) { b.x = cols - 1; b.pending = true; }
      }
    }

    combine(ch) {
      const b = this.buf;
      const x = b.pending ? b.x : b.x - 1;
      if (x < 0) return;
      const line = b.lines[b.y];
      let px = x;
      if (line.c[px] === "" && px > 0) px--;
      line.c[px] += ch;
      this.dirty.add(b.y);
    }

    control(code) {
      const b = this.buf;
      switch (code) {
        case 0x07: break;
        case 0x08: if (b.pending) b.pending = false; else if (b.x > 0) b.x--; break;
        case 0x09: this.tab(1); break;
        case 0x0a: case 0x0b: case 0x0c: this.index(); break;
        case 0x0d: b.x = 0; b.pending = false; break;
        case 0x0e: this.gl = 1; this.graphics = this.g[1] === "0"; break;
        case 0x0f: this.gl = 0; this.graphics = this.g[0] === "0"; break;
        case 0x1b: this.state = ESC; this.inter = ""; break;
        default: break;
      }
    }

    tab(n) {
      const b = this.buf;
      b.pending = false;
      n = Math.min(n, this.cols);       // \e[99999999I must not hang the page
      while (n-- > 0) {
        let x = b.x + 1;
        while (x < this.cols - 1 && !this.tabs.has(x)) x++;
        b.x = Math.min(x, this.cols - 1);
      }
    }

    backTab(n) {
      const b = this.buf;
      n = Math.min(n, this.cols);
      while (n-- > 0 && b.x > 0) {
        let x = b.x - 1;
        while (x > 0 && !this.tabs.has(x)) x--;
        b.x = x;
      }
    }

    // ---- lines and scrolling
    eraseSt() {
      const bg = this.pen.bg;
      if (bg == null) return 0;
      return this.intern({ bg });
    }

    // Every color combination gets a number; cells keep the number. Truecolor output
    // (lolcat, image previews) makes thousands, so when there are many, the ones no cell
    // uses any more are dropped and the rest renumbered.
    intern(p) {
      const key = styleKey(p);
      let id = this.styleIds.get(key);
      if (id === undefined) {
        if (this.styles.length >= (this.styleLimit || MAX_STYLES)) this.compactStyles();
        id = this.styles.length;
        this.styles.push(Object.assign({}, p));
        this.styleIds.set(key, id);
      }
      return id;
    }

    compactStyles() {
      const lines = new Set(this.sbNew);
      for (const b of [this.normal, this.alt]) {
        for (const l of b.lines) lines.add(l);
        if (b.sb) for (const l of b.sb) lines.add(l);
      }
      const old = this.styles, map = new Map(), styles = [], ids = new Map();
      const re = (id) => {
        let n = map.get(id);
        if (n === undefined) {
          n = styles.length;
          styles.push(old[id] || {});
          ids.set(styleKey(old[id] || {}), n);
          map.set(id, n);
        }
        return n;
      };
      re(0);
      for (const l of lines) for (let x = 0; x < l.s.length; x++) l.s[x] = re(l.s[x]);
      this.st = re(this.st);
      for (const b of [this.normal, this.alt]) if (b.saved) b.saved.st = re(b.saved.st);
      this.styles = styles;
      this.styleIds = ids;
      this.styleLimit = Math.max(MAX_STYLES, styles.length * 2);
      this.styleEpoch = (this.styleEpoch || 0) + 1;
    }

    markAll() { this.allDirty = true; }

    pushScrollback(line) {
      const sb = this.buf.sb;
      if (!sb) return;
      sb.push(line);
      this.sbNew.push(line);
      if (sb.length > SCROLLBACK + 500) { const cut = sb.length - SCROLLBACK; sb.splice(0, cut); }
      if (this.sbNew.length > SCROLLBACK + 500) this.sbNew.splice(0, this.sbNew.length - SCROLLBACK);
    }

    scrollUp(n) {
      const b = this.buf;
      n = Math.min(n, b.bottom - b.top + 1);
      const st = this.eraseSt();
      for (let k = 0; k < n; k++) {
        const gone = b.lines.splice(b.top, 1)[0];
        if (b.top === 0 && b === this.normal) this.pushScrollback(gone);
        b.lines.splice(b.bottom, 0, blankLine(this.cols, st));
      }
      this.markAll();
    }

    scrollDown(n) {
      const b = this.buf;
      n = Math.min(n, b.bottom - b.top + 1);
      const st = this.eraseSt();
      for (let k = 0; k < n; k++) {
        b.lines.splice(b.bottom, 1);
        b.lines.splice(b.top, 0, blankLine(this.cols, st));
      }
      this.markAll();
    }

    index() {
      const b = this.buf;
      b.pending = false;
      if (b.y === b.bottom) this.scrollUp(1);
      else if (b.y < this.rows - 1) b.y++;
    }

    reverseIndex() {
      const b = this.buf;
      b.pending = false;
      if (b.y === b.top) this.scrollDown(1);
      else if (b.y > 0) b.y--;
    }

    eraseCells(y, from, to) {
      const line = this.buf.lines[y], st = this.eraseSt();
      for (let x = Math.max(0, from); x < Math.min(to, this.cols); x++) { line.c[x] = " "; line.s[x] = st; }
      if (to >= this.cols) line.wrap = false;
      this.dirty.add(y);
    }

    eraseDisplay(mode) {
      const b = this.buf;
      if (mode === 3) { if (b.sb) { b.sb.length = 0; this.sbNew = []; this.sbCleared = true; } return; }
      if (mode === 0) { this.eraseCells(b.y, b.x, this.cols); for (let y = b.y + 1; y < this.rows; y++) this.eraseCells(y, 0, this.cols); }
      else if (mode === 1) { for (let y = 0; y < b.y; y++) this.eraseCells(y, 0, this.cols); this.eraseCells(b.y, 0, b.x + 1); }
      else if (mode === 2) for (let y = 0; y < this.rows; y++) this.eraseCells(y, 0, this.cols);
    }

    insertLines(n) {
      const b = this.buf;
      if (b.y < b.top || b.y > b.bottom) return;
      const st = this.eraseSt();
      n = Math.min(n, b.bottom - b.y + 1);
      for (let k = 0; k < n; k++) { b.lines.splice(b.bottom, 1); b.lines.splice(b.y, 0, blankLine(this.cols, st)); }
      b.x = 0; b.pending = false;
      this.markAll();
    }

    deleteLines(n) {
      const b = this.buf;
      if (b.y < b.top || b.y > b.bottom) return;
      const st = this.eraseSt();
      n = Math.min(n, b.bottom - b.y + 1);
      for (let k = 0; k < n; k++) { b.lines.splice(b.y, 1); b.lines.splice(b.bottom, 0, blankLine(this.cols, st)); }
      b.x = 0; b.pending = false;
      this.markAll();
    }

    insertChars(n) {
      const b = this.buf, line = b.lines[b.y], st = this.eraseSt();
      n = Math.min(n, this.cols - b.x);
      line.c.splice(b.x, 0, ...new Array(n).fill(" ")); line.s.splice(b.x, 0, ...new Array(n).fill(st));
      line.c.length = this.cols; line.s.length = this.cols;
      b.pending = false;
      this.dirty.add(b.y);
    }

    deleteChars(n) {
      const b = this.buf, line = b.lines[b.y], st = this.eraseSt();
      n = Math.min(n, this.cols - b.x);
      line.c.splice(b.x, n); line.s.splice(b.x, n);
      for (let k = 0; k < n; k++) { line.c.push(" "); line.s.push(st); }
      b.pending = false;
      this.dirty.add(b.y);
    }

    // ---- cursor
    moveTo(x, y) {
      const b = this.buf;
      const lo = this.origin ? b.top : 0, hi = this.origin ? b.bottom : this.rows - 1;
      b.x = Math.max(0, Math.min(this.cols - 1, x));
      b.y = Math.max(lo, Math.min(hi, y));
      b.pending = false;
    }

    saveCursor() {
      const b = this.buf;
      b.saved = { x: b.x, y: b.y, pen: Object.assign({}, this.pen), st: this.st, origin: this.origin,
        pending: b.pending, g: this.g.slice(), gl: this.gl };
    }

    restoreCursor() {
      const b = this.buf, s = b.saved;
      if (!s) { this.pen = {}; this.st = 0; this.origin = false; this.moveTo(0, 0); return; }
      this.pen = Object.assign({}, s.pen); this.st = s.st; this.origin = s.origin;
      this.g = s.g.slice(); this.gl = s.gl; this.graphics = this.g[this.gl] === "0";
      b.x = Math.min(s.x, this.cols - 1); b.y = Math.min(s.y, this.rows - 1); b.pending = s.pending;
    }

    useAlt(on, clear) {
      if (on === (this.buf === this.alt)) return;
      if (on) {
        this.alt.x = this.normal.x; this.alt.y = this.normal.y;
        this.buf = this.alt;
        if (clear) for (let y = 0; y < this.rows; y++) this.alt.lines[y] = blankLine(this.cols);
      } else {
        if (clear) for (let y = 0; y < this.rows; y++) this.alt.lines[y] = blankLine(this.cols);
        this.buf = this.normal;
      }
      this.markAll();
    }

    // ---- escape sequences
    esc(ch, inter) {
      if (inter === "(" || inter === ")") {
        this.g[inter === "(" ? 0 : 1] = ch;
        this.graphics = this.g[this.gl] === "0";
        return;
      }
      if (inter) return;
      switch (ch) {
        case "7": this.saveCursor(); break;
        case "8": this.restoreCursor(); break;
        case "D": this.index(); break;
        case "E": this.buf.x = 0; this.index(); break;
        case "M": this.reverseIndex(); break;
        case "H": this.tabs.add(this.buf.x); break;
        case "c": this.fullReset(); break;
        default: break;          // = > (keypad modes), \ (string end), N O (single shifts)
      }
    }

    csi(final) {
      const b = this.buf;
      const raw = this.params;
      const P = raw === "" ? [] : raw.split(";").map((x) => parseInt(x, 10) || 0);
      const p0 = P[0] || 0, n = p0 || 1;
      if (this.prefix === "?") {
        if (final === "h" || final === "l") this.decset(P, final === "h");
        return;
      }
      if (this.prefix === ">") { if (final === "c") this.reply("\x1b[>0;10;1c"); return; }
      if (this.prefix) return;
      if (this.inter === " " && final === "q") {
        this.cursorShape = p0 === 3 || p0 === 4 ? "under" : p0 === 5 || p0 === 6 ? "bar" : "block";
        return;
      }
      if (this.inter === "!" && final === "p") { this.softReset(); return; }
      if (this.inter) return;
      switch (final) {
        case "@": this.insertChars(n); break;
        case "A": { const top = b.y >= b.top ? b.top : 0; b.y = Math.max(top, b.y - n); b.pending = false; break; }
        case "B": case "e": { const bot = b.y <= b.bottom ? b.bottom : this.rows - 1; b.y = Math.min(bot, b.y + n); b.pending = false; break; }
        case "C": case "a": b.x = Math.min(this.cols - 1, b.x + n); b.pending = false; break;
        case "D": b.x = Math.max(0, b.x - n); b.pending = false; break;
        case "E": { const bot = b.y <= b.bottom ? b.bottom : this.rows - 1; b.y = Math.min(bot, b.y + n); b.x = 0; b.pending = false; break; }
        case "F": { const top = b.y >= b.top ? b.top : 0; b.y = Math.max(top, b.y - n); b.x = 0; b.pending = false; break; }
        case "G": case "`": b.x = Math.min(this.cols - 1, n - 1); b.pending = false; break;
        case "H": case "f": this.moveTo((P[1] || 1) - 1, (this.origin ? b.top : 0) + (P[0] || 1) - 1); break;
        case "I": this.tab(n); break;
        case "J": this.eraseDisplay(p0); break;
        case "K": if (p0 === 0) this.eraseCells(b.y, b.x, this.cols); else if (p0 === 1) this.eraseCells(b.y, 0, b.x + 1); else this.eraseCells(b.y, 0, this.cols); break;
        case "L": this.insertLines(n); break;
        case "M": this.deleteLines(n); break;
        case "P": this.deleteChars(n); break;
        case "S": this.scrollUp(n); break;
        case "T": if (P.length <= 1) this.scrollDown(n); break;
        case "X": this.eraseCells(b.y, b.x, b.x + n); break;
        case "Z": this.backTab(n); break;
        case "b": if (this.last) this.print(this.last.repeat(Math.min(n, 2000)), 0, this.last.length * Math.min(n, 2000)); break;
        case "c": if (p0 === 0) this.reply("\x1b[?1;2c"); break;
        case "d": this.moveTo(b.x, (this.origin ? b.top : 0) + n - 1); break;
        case "g": if (p0 === 0) this.tabs.delete(b.x); else if (p0 === 3) this.tabs.clear(); break;
        case "h": case "l": for (const m of P) if (m === 4) this.insert = final === "h"; break;
        case "m": this.sgr(raw); break;
        case "n":
          if (p0 === 5) this.reply("\x1b[0n");
          else if (p0 === 6) this.reply(`\x1b[${b.y - (this.origin ? b.top : 0) + 1};${b.x + 1}R`);
          break;
        case "r": {
          const top = (P[0] || 1) - 1, bot = (P[1] || this.rows) - 1;
          if (top < bot && bot < this.rows) { b.top = top; b.bottom = bot; this.moveTo(0, this.origin ? top : 0); }
          break;
        }
        case "s": this.saveCursor(); break;
        case "u": this.restoreCursor(); break;
        case "t": if (p0 === 18) this.reply(`\x1b[8;${this.rows};${this.cols}t`); break;
        default: break;
      }
    }

    decset(P, on) {
      for (const m of P) {
        switch (m) {
          case 1: this.appCursor = on; break;
          case 6: this.origin = on; this.moveTo(0, on ? this.buf.top : 0); break;
          case 7: this.autowrap = on; break;
          case 25: this.cursorVisible = on; break;
          case 47: case 1047: this.useAlt(on, m === 1047); break;
          case 1048: if (on) this.saveCursor(); else this.restoreCursor(); break;
          case 1049: if (on) { this.saveCursor(); this.useAlt(true, true); } else { this.useAlt(false, true); this.restoreCursor(); } break;
          case 1000: case 1002: case 1003: this.mouse = on ? m : 0; break;
          case 1006: this.sgrMouse = on; break;
          case 1004: this.focusEvents = on; break;
          case 2004: this.bracketed = on; break;
          default: break;
        }
      }
    }

    sgr(raw) {
      const parts = raw === "" ? ["0"] : raw.split(";");
      const p = this.pen;
      const rgb = (v) => {
        const [r, g, bl] = v.map((x) => Math.max(0, Math.min(255, parseInt(x, 10) || 0)));
        return "#" + [r, g, bl].map((x) => x.toString(16).padStart(2, "0")).join("");
      };
      for (let i = 0; i < parts.length; i++) {
        const sub = parts[i].split(":");
        const c = parseInt(sub[0], 10) || 0;
        if (c === 38 || c === 48 || c === 58) {
          let color = null;
          if (sub.length > 1) {
            if (sub[1] === "5") color = parseInt(sub[2], 10) || 0;
            else if (sub[1] === "2") color = rgb(sub.length >= 6 ? sub.slice(3, 6) : sub.slice(2, 5));
          } else {
            const mode = parseInt(parts[i + 1], 10);
            if (mode === 5) { color = parseInt(parts[i + 2], 10) || 0; i += 2; }
            else if (mode === 2) { color = rgb(parts.slice(i + 2, i + 5)); i += 4; }
          }
          if (c === 38) p.fg = color; else if (c === 48) p.bg = color;
          continue;
        }
        if (c === 0) { for (const k of Object.keys(p)) delete p[k]; }
        else if (c === 1) p.b = true;
        else if (c === 2) p.d = true;
        else if (c === 3) p.i = true;
        else if (c === 4) p.u = sub[1] !== "0";
        else if (c === 7) p.v = true;
        else if (c === 8) p.h = true;
        else if (c === 9) p.s = true;
        else if (c === 21) p.u = true;
        else if (c === 22) { p.b = false; p.d = false; }
        else if (c === 23) p.i = false;
        else if (c === 24) p.u = false;
        else if (c === 27) p.v = false;
        else if (c === 28) p.h = false;
        else if (c === 29) p.s = false;
        else if (c >= 30 && c <= 37) p.fg = c - 30;
        else if (c === 39) p.fg = null;
        else if (c >= 40 && c <= 47) p.bg = c - 40;
        else if (c === 49) p.bg = null;
        else if (c >= 90 && c <= 97) p.fg = c - 90 + 8;
        else if (c >= 100 && c <= 107) p.bg = c - 100 + 8;
      }
      this.st = this.intern(p);
    }

    oscEnd() {
      const s = this.osc;
      const k = s.indexOf(";");
      const ps = k < 0 ? s : s.slice(0, k), pt = k < 0 ? "" : s.slice(k + 1);
      if (ps === "0" || ps === "2") this.title = pt.slice(0, 200);
      else if ((ps === "10" || ps === "11") && pt === "?" && this.colors) {
        const hex = this.colors()[ps === "10" ? "fg" : "bg"] || "#000000";
        const q = (i) => hex.slice(i, i + 2).repeat(2);
        this.reply(`\x1b]${ps};rgb:${q(1)}/${q(3)}/${q(5)}\x1b\\`);
      }
    }

    // ---- size
    resize(cols, rows) {
      if (cols === this.cols && rows === this.rows) return;
      for (const b of [this.normal, this.alt]) {
        for (const line of b.lines) {
          if (cols < line.c.length) { line.c.length = cols; line.s.length = cols; if (line.c[cols - 1] === "") line.c[cols - 1] = " "; }
          else while (line.c.length < cols) { line.c.push(" "); line.s.push(0); }
        }
        if (rows < b.lines.length) {
          let extra = b.lines.length - rows;
          while (extra > 0 && b.lines.length - 1 > b.y && b.lines[b.lines.length - 1].c.every((c) => c === " ")) { b.lines.pop(); extra--; }
          while (extra > 0) {
            const gone = b.lines.shift();
            if (b === this.normal) { const was = this.buf; this.buf = b; this.pushScrollback(gone); this.buf = was; }
            b.y--; extra--;
          }
        } else while (b.lines.length < rows) b.lines.push(blankLine(cols));
        b.y = Math.max(0, Math.min(b.y, rows - 1));
        b.x = Math.min(b.x, cols - 1);
        b.top = 0; b.bottom = rows - 1; b.pending = false;
        if (b.saved) { b.saved.x = Math.min(b.saved.x, cols - 1); b.saved.y = Math.min(b.saved.y, rows - 1); }
      }
      this.cols = cols; this.rows = rows;
      this.tabs = new Set();
      for (let x = 8; x < cols; x += 8) this.tabs.add(x);
      this.markAll();
    }
  }

  // ================================================================ the view
  const PAL = (() => {
    const out = [];
    const lv = [0, 95, 135, 175, 215, 255];
    for (let i = 0; i < 16; i++) out.push(null);
    for (let r = 0; r < 6; r++) for (let g = 0; g < 6; g++) for (let b = 0; b < 6; b++)
      out.push("#" + [lv[r], lv[g], lv[b]].map((x) => x.toString(16).padStart(2, "0")).join(""));
    for (let i = 0; i < 24; i++) { const v = (8 + i * 10).toString(16).padStart(2, "0"); out.push("#" + v + v + v); }
    return out;
  })();
  const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

  class TermView {
    constructor(info, panel) {
      this.id = info.id;
      this.info = info;
      this.panel = panel;
      this.offset = 0;
      this.ended = null;
      this.cache = [];
      this.el = h("div", { class: "term", role: "region", "aria-label": "Terminal " + info.number });
      this.sbEl = h("div", { class: "t-sb" });
      this.screen = h("div", { class: "t-screen" });
      this.cursor = h("div", { class: "t-cursor" });
      this.input = h("textarea", { class: "t-input", "aria-label": "Terminal input", autocapitalize: "off", autocomplete: "off", spellcheck: "false" });
      this.screen.append(this.cursor, this.input);
      this.el.append(this.sbEl, this.screen);
      this.rowEls = [];
      this.vt = new VT(info.cols || 80, info.rows || 24, (s) => this.send(s));
      this.vt.colors = () => this.colors();
      this.queue = "";
      this.sending = false;
      this.frame = 0;
      this.bind();
    }

    colors() {
      const cs = getComputedStyle(this.el);
      const hex = (c) => { const m = c.match(/\d+/g); return m ? "#" + m.slice(0, 3).map((x) => (+x).toString(16).padStart(2, "0")).join("") : "#000000"; };
      return { fg: hex(cs.color), bg: hex(cs.backgroundColor) };
    }

    // ---- output
    data(at, b64) {
      const bin = atob(b64);
      let bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      if (at < this.offset) {                 // part of it was shown already (after a reconnect)
        if (at + bytes.length <= this.offset) return;
        bytes = bytes.subarray(this.offset - at);
        at = this.offset;
      }
      this.offset = at + bytes.length;
      this.vt.write(bytes);
      this.schedule();
    }

    schedule() {
      if (!this.frame) this.frame = requestAnimationFrame(() => { this.frame = 0; this.paint(); });
    }

    styleOpen(id) {
      if (this.cacheEpoch !== this.vt.styleEpoch) { this.cache = []; this.cacheEpoch = this.vt.styleEpoch; }
      let o = this.cache[id];
      if (o !== undefined) return o;
      const st = this.vt.styles[id];
      let fg = st.fg, bg = st.bg;
      if (st.v) { const f = fg; fg = bg == null ? "BG" : bg; bg = f == null ? "FG" : f; }
      const cls = [], css = [];
      const put = (v, prop, prefix) => {
        if (v == null) return;
        if (v === "FG") css.push(prop + ":var(--t-fg)");
        else if (v === "BG") css.push(prop + ":var(--t-bg)");
        else if (typeof v === "number" && v < 16) cls.push(prefix + v);
        else css.push(prop + ":" + (typeof v === "number" ? PAL[v] : v));
      };
      put(fg, "color", "f"); put(bg, "background", "b");
      if (st.b) cls.push("t-b");
      if (st.d) cls.push("t-d");
      if (st.i) cls.push("t-i");
      if (st.u && st.s) cls.push("t-us"); else if (st.u) cls.push("t-u"); else if (st.s) cls.push("t-s");
      if (st.h) cls.push("t-h");
      o = cls.length || css.length ? `<span${cls.length ? ` class="${cls.join(" ")}"` : ""}${css.length ? ` style="${css.join(";")}"` : ""}>` : "";
      this.cache[id] = o;
      return o;
    }

    lineHtml(line) {
      const c = line.c, s = line.s;
      let end = c.length;
      while (end > 0 && c[end - 1] === " " && s[end - 1] === 0) end--;
      let out = "", run = "", runSt = 0;
      const flush = () => {
        if (!run) return;
        const open = runSt ? this.styleOpen(runSt) : "";
        out += open ? open + run + "</span>" : run;
        run = "";
      };
      for (let x = 0; x < end; x++) {
        const ch = c[x];
        if (ch === "") continue;
        if (s[x] !== runSt) { flush(); runSt = s[x]; }
        // ASCII is one cell in any monospace font. Anything else may come from another font
        // with other widths (emoji, CJK, symbols): a box of exactly one or two cells keeps
        // the grid, and the cursor, in place.
        if (ch.length === 1 && ch < "\x7f") run += ch === "<" ? "&lt;" : ch === "&" ? "&amp;" : ch === ">" ? "&gt;" : ch;
        else run += (c[x + 1] === "" ? '<span class="t-w">' : '<span class="t-c">') + esc(ch) + "</span>";
      }
      flush();
      return out;
    }

    paint() {
      const vt = this.vt, b = vt.buf, el = this.el;
      const atBottom = this.stick || el.scrollTop + el.clientHeight >= el.scrollHeight - 4;
      if (vt.sbCleared) { this.sbEl.textContent = ""; vt.sbCleared = false; }
      if (vt.sbNew.length) {
        let lines = vt.sbNew;
        vt.sbNew = [];
        if (lines.length >= SCROLLBACK) { this.sbEl.textContent = ""; lines = lines.slice(-SCROLLBACK); }
        const frag = document.createDocumentFragment();
        for (const l of lines) {
          const d = document.createElement("div");
          d.className = "t-row";
          d.innerHTML = this.lineHtml(l);
          frag.append(d);
        }
        this.sbEl.append(frag);
        let extra = this.sbEl.childElementCount - SCROLLBACK;
        while (extra-- > 0) this.sbEl.firstChild.remove();
      }
      this.sbEl.hidden = b === vt.alt;
      if (this.rowEls.length !== vt.rows) {
        for (const r of this.rowEls) r.remove();
        this.rowEls = [];
        for (let y = 0; y < vt.rows; y++) {
          const d = document.createElement("div");
          d.className = "t-row";
          this.rowEls.push(d);
          this.screen.insertBefore(d, this.cursor);
        }
        vt.allDirty = true;
      }
      for (let y = 0; y < vt.rows; y++) {
        if (vt.allDirty || vt.dirty.has(y)) this.rowEls[y].innerHTML = this.lineHtml(b.lines[y]);
      }
      vt.dirty.clear();
      vt.allDirty = false;
      const m = this.panel.metrics;
      const show = vt.cursorVisible && this.ended == null;
      this.cursor.hidden = !show;
      if (show) {
        this.cursor.style.transform = `translate(${b.x * m.cw}px, ${b.y * m.lh}px)`;
        this.cursor.style.setProperty("--cells", b.lines[b.y] && b.lines[b.y].c[b.x + 1] === "" ? 2 : 1);
        this.cursor.className = "t-cursor " + vt.cursorShape;
        this.input.style.transform = this.cursor.style.transform;
      }
      if (atBottom) el.scrollTop = el.scrollHeight;
      this.stick = false;
      if (vt.title !== this.title) { this.title = vt.title; this.panel.renderTabs(); }
    }

    // ---- input
    send(s) {
      if (this.ended != null) return;
      this.queue += s;
      if (!this.sending) this.flush();
    }

    async flush() {
      this.sending = true;
      while (this.queue && this.ended == null) {
        const data = this.queue;
        this.queue = "";
        try { await api("POST", `/api/terminals/${this.id}/input`, { data }); }
        catch (e) { if (e.status === 404) { this.queue = ""; break; } toast(e.message, "error"); break; }
      }
      this.sending = false;
    }

    paste(text) {
      text = text.replace(/\r?\n/g, "\r");
      if (this.vt.bracketed) text = "\x1b[200~" + text.replace(/\x1b\[20[01]~/g, "") + "\x1b[201~";
      this.send(text);
      this.toBottom();
    }

    toBottom() { this.stick = true; this.schedule(); }

    selection() {
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || !this.el.contains(sel.anchorNode)) return "";
      return sel.toString().split("\n").map((l) => l.replace(/\s+$/, "")).join("\n");
    }

    copy() {
      const text = this.selection();
      if (!text) return false;
      navigator.clipboard.writeText(text).catch(() => toast("Could not copy", "error"));
      return true;
    }

    clear() {
      const vt = this.vt;
      if (vt.buf === vt.alt) return;
      const b = vt.buf;
      const keep = b.lines[b.y];
      b.sb.length = 0;
      vt.sbNew = [];
      vt.sbCleared = true;
      for (let y = 0; y < vt.rows; y++) b.lines[y] = blankLine(vt.cols);
      b.lines[0] = keep;
      b.y = 0;
      vt.markAll();
      this.schedule();
    }

    focus() { this.input.focus({ preventScroll: true }); }

    keydown(e) {
      if (e.isComposing || e.keyCode === 229) return;
      const vt = this.vt, k = e.key;
      if (this.ended != null) {            // any key closes a terminal whose shell has ended
        if ((!e.metaKey && !e.ctrlKey && !e.altKey && k.length === 1) || k === "Enter" || k === "Escape") { e.preventDefault(); this.panel.close(this); }
        return;
      }
      if (e.ctrlKey && (e.code === "Backquote" || k === "`")) return;          // the panel's own shortcut
      if (H.mac && e.metaKey) {
        if (k === "k") { e.preventDefault(); e.stopPropagation(); this.clear(); this.send("\x0c"); return; }
        if (k === "c") { if (this.copy()) e.preventDefault(); return; }
        if (k === "ArrowLeft") { e.preventDefault(); this.send("\x01"); return; }
        if (k === "ArrowRight") { e.preventDefault(); this.send("\x05"); return; }
        if (k === "Backspace") { e.preventDefault(); this.send("\x15"); return; }
        return;           // ⌘V pastes, the app's own shortcuts work
      }
      if (!H.mac && e.ctrlKey && e.shiftKey && (k === "C" || k === "c")) { e.preventDefault(); this.copy(); return; }
      if (!H.mac && e.ctrlKey && e.shiftKey && (k === "V" || k === "v")) return;
      if (!H.mac && e.ctrlKey && !e.shiftKey && k === "c" && this.selection()) { e.preventDefault(); this.copy(); return; }
      let seq = keySeq(e, vt);
      if (H.mac && e.altKey && !e.ctrlKey && !e.metaKey) {
        if (k === "ArrowLeft") seq = "\x1bb";
        else if (k === "ArrowRight") seq = "\x1bf";
      }
      if (seq == null) return;           // a character: it comes as text in the input event
      e.preventDefault();
      e.stopPropagation();
      this.send(seq);
      this.toBottom();
    }

    bind() {
      const input = this.input;
      input.addEventListener("keydown", (e) => this.keydown(e));
      input.addEventListener("input", (e) => {
        if (e.isComposing) return;
        const v = input.value;
        input.value = "";
        if (v && this.ended == null) { this.send(v); this.toBottom(); }
      });
      input.addEventListener("compositionend", () => {
        const v = input.value;
        input.value = "";
        if (v && this.ended == null) { this.send(v); this.toBottom(); }
      });
      input.addEventListener("paste", (e) => {
        e.preventDefault();
        const text = (e.clipboardData && e.clipboardData.getData("text/plain")) || "";
        if (text && this.ended == null) this.paste(text);
      });
      input.addEventListener("focus", () => { this.el.classList.add("focus"); if (this.vt.focusEvents) this.send("\x1b[I"); });
      input.addEventListener("blur", () => { this.el.classList.remove("focus"); if (this.vt.focusEvents && this.ended == null) this.send("\x1b[O"); });
      this.el.addEventListener("mouseup", () => {
        const sel = window.getSelection();
        if (!sel || sel.isCollapsed) this.focus();
      });
      this.el.addEventListener("wheel", (e) => {
        const vt = this.vt;
        if (vt.buf !== vt.alt || !e.deltaY) return;
        e.preventDefault();
        const lines = Math.max(1, Math.min(5, Math.round(Math.abs(e.deltaY) / (this.panel.metrics.lh || 16))));
        if (vt.mouse && vt.sgrMouse) {
          const r = this.screen.getBoundingClientRect(), m = this.panel.metrics;
          const x = Math.max(1, Math.min(vt.cols, Math.floor((e.clientX - r.left) / m.cw) + 1));
          const y = Math.max(1, Math.min(vt.rows, Math.floor((e.clientY - r.top) / m.lh) + 1));
          this.send(`\x1b[<${e.deltaY < 0 ? 64 : 65};${x};${y}M`.repeat(lines));
        } else {
          const key = e.deltaY < 0 ? "A" : "B";
          this.send(((vt.appCursor ? "\x1bO" : "\x1b[") + key).repeat(lines));
        }
      }, { passive: false });
    }
  }

  function keySeq(e, vt) {
    const k = e.key;
    const m = 1 + (e.shiftKey ? 1 : 0) + (e.altKey ? 2 : 0) + (e.ctrlKey ? 4 : 0);
    const cur = (f) => (m > 1 ? `\x1b[1;${m}${f}` : (vt.appCursor ? "\x1bO" : "\x1b[") + f);
    const tilde = (n) => (m > 1 ? `\x1b[${n};${m}~` : `\x1b[${n}~`);
    const fn = (f) => (m > 1 ? `\x1b[1;${m}${f}` : "\x1bO" + f);
    switch (k) {
      case "Enter": return e.altKey ? "\x1b\r" : "\r";
      case "Backspace": return e.altKey ? "\x1b\x7f" : e.ctrlKey ? "\x08" : "\x7f";
      case "Tab": return e.shiftKey ? "\x1b[Z" : "\t";
      case "Escape": return "\x1b";
      case "ArrowUp": return cur("A");
      case "ArrowDown": return cur("B");
      case "ArrowRight": return cur("C");
      case "ArrowLeft": return cur("D");
      case "Home": return cur("H");
      case "End": return cur("F");
      case "Insert": return tilde(2);
      case "Delete": return tilde(3);
      case "PageUp": return tilde(5);
      case "PageDown": return tilde(6);
      case "F1": return fn("P");
      case "F2": return fn("Q");
      case "F3": return fn("R");
      case "F4": return fn("S");
      case "F5": return tilde(15);
      case "F6": return tilde(17);
      case "F7": return tilde(18);
      case "F8": return tilde(19);
      case "F9": return tilde(20);
      case "F10": return tilde(21);
      case "F11": return tilde(23);
      case "F12": return tilde(24);
      default: break;
    }
    if (e.ctrlKey && !e.metaKey && k.length === 1) {
      const c = k.toUpperCase().charCodeAt(0);
      const pre = e.altKey ? "\x1b" : "";
      if (c >= 64 && c <= 95) return pre + String.fromCharCode(c - 64);
      if (k === " ") return pre + "\x00";
      if (k === "/") return pre + "\x1f";
      if (k === "?") return pre + "\x7f";
      if (k >= "2" && k <= "8") return pre + ["\x00", "\x1b", "\x1c", "\x1d", "\x1e", "\x1f", "\x7f"][k.charCodeAt(0) - 50];
    }
    if (e.altKey && !H.mac && !e.ctrlKey && !e.metaKey && k.length === 1) return "\x1b" + k;
    return null;
  }

  // ================================================================ the panel
  const panel = {
    views: new Map(),
    order: [],
    active: null,
    es: null,
    retry: 0,
    metrics: { cw: 7.8, lh: 17 },
    loaded: false,

    get el() { return $("#termpanel"); },

    build() {
      const el = this.el;
      if (!el || el.dataset.built) return;
      el.dataset.built = "1";
      this.tabsEl = h("div", { class: "tp-tabs", role: "tablist", "aria-label": "Terminals" });
      this.body = h("div", { class: "tp-body" });
      this.empty = h("div", { class: "panel-empty tp-empty hidden" }, h("p", {}, "No terminal is open."),
        h("button", { class: "btn ghost sm", type: "button", onclick: () => this.create() }, icon("plus"), "New terminal"));
      this.probe = h("span", { class: "t-probe", "aria-hidden": "true" }, "MMMMMMMMMMMMMMMMMMMM");
      el.append(h("div", { class: "tp-sash", title: "Drag to resize" }),
        h("div", { class: "tp-head" },
          h("span", { class: "tp-title" }, "Terminal"), this.tabsEl,
          h("button", { class: "icon-btn sm", type: "button", title: "New terminal", "aria-label": "New terminal", html: icon("plus"), onclick: () => this.create() }),
          h("button", { class: "icon-btn sm", type: "button", title: "Close this terminal", "aria-label": "Close this terminal", html: icon("trash"),
            onclick: () => { if (this.active) this.close(this.active); } }),
          h("button", { class: "icon-btn sm", type: "button", title: H.keys("Hide the terminal (⌃`)"), "aria-label": "Hide the terminal", html: icon("chevron-down"),
            onclick: () => this.toggle(false) })),
        this.body);
      this.body.append(this.empty, this.probe);
      this.applyFont();
      new ResizeObserver(() => this.fit()).observe(this.body);
      this.bindSash(el.querySelector(".tp-sash"));
    },

    applyFont() {
      const fs = (S.config && S.config.terminal_font_size) || 13;
      const el = this.el;
      el.style.setProperty("--term-fs", fs + "px");
      el.style.setProperty("--term-lh", Math.round(fs * 1.35) + "px");
      if (this.probe) {
        const r = this.probe.getBoundingClientRect();
        if (r.width) {
          this.metrics = { cw: r.width / 20, lh: Math.round(fs * 1.35) };
          el.style.setProperty("--t-cw", r.width / 20 + "px");
        }
      }
      for (const v of this.views.values()) { v.cache = []; v.vt.markAll(); v.schedule(); }
      this.fit();
    },

    bindSash(sash) {
      const hgt = H.store.get("term-h");
      if (hgt) document.documentElement.style.setProperty("--term-h", hgt + "px");
      sash.addEventListener("mousedown", (e) => {
        e.preventDefault();
        const start = e.clientY, startH = this.el.getBoundingClientRect().height;
        document.body.classList.add("resizing", "resizing-rows");
        const move = (ev) => {
          const nh = Math.max(110, Math.min(innerHeight - 160, startH - (ev.clientY - start)));
          document.documentElement.style.setProperty("--term-h", nh + "px");
        };
        const up = () => {
          document.body.classList.remove("resizing", "resizing-rows");
          window.removeEventListener("mousemove", move);
          window.removeEventListener("mouseup", up);
          H.store.set("term-h", Math.round(this.el.getBoundingClientRect().height));
        };
        window.addEventListener("mousemove", move);
        window.addEventListener("mouseup", up);
      });
      sash.addEventListener("dblclick", () => { document.documentElement.style.removeProperty("--term-h"); H.store.set("term-h", null); });
    },

    size() {
      const r = this.body.getBoundingClientRect();
      const m = this.metrics;
      return { cols: Math.max(20, Math.floor((r.width - 24 - 12) / m.cw)), rows: Math.max(4, Math.floor((r.height - 8) / m.lh)) };
    },

    fit() {
      const v = this.active;
      if (!v || !this.isOpen() || !this.body.clientHeight) return;
      const { cols, rows } = this.size();
      if (cols === v.vt.cols && rows === v.vt.rows) return;
      v.vt.resize(cols, rows);
      v.cache = [];
      v.toBottom();
      clearTimeout(v.resizeTimer);
      v.resizeTimer = setTimeout(() => api("POST", `/api/terminals/${v.id}/resize`, { cols, rows }).catch(() => {}), 60);
    },

    isOpen() { return $("#app").classList.contains("with-term"); },

    toggle(on) {
      if (on === undefined) on = !this.isOpen();
      this.build();
      $("#app").classList.toggle("with-term", on);
      H.store.set("term-open", on);
      const btn = $("#ab-terminal");
      if (btn) btn.classList.toggle("active", on);
      if (on) {
        requestAnimationFrame(() => {
          this.applyFont();
          if (!this.views.size && this.loaded) this.create();
          else if (this.active) { this.fit(); this.active.focus(); this.active.toBottom(); }
        });
      } else if (this.el.contains(document.activeElement) && !H.VS) {
        const input = $("#input");
        if (input && S.view === "chat") input.focus();
      }
    },

    label(v) {
      const base = v.title || v.info.name;
      const same = this.order.filter((x) => (x.title || x.info.name) === base);
      return same.length > 1 ? `${base} ${same.indexOf(v) + 1}` : base;
    },

    renderTabs() {
      if (!this.tabsEl) return;
      this.tabsEl.textContent = "";
      for (const v of this.order) {
        this.tabsEl.append(h("div", { class: "tp-tab" + (v === this.active ? " active" : "") + (v.ended != null ? " ended" : ""),
          role: "tab", "aria-selected": String(v === this.active), title: (v.title ? v.title + " · " : "") + H.tildify(v.info.cwd),
          onclick: () => this.activate(v) },
        h("span", { class: "tp-ico", html: icon("terminal") }), h("span", { class: "tp-name" }, this.label(v)),
        h("button", { class: "tp-x", type: "button", title: "Close", "aria-label": "Close " + this.label(v), html: icon("x"),
          onclick: (e) => { e.stopPropagation(); this.close(v); } })));
      }
      this.empty.classList.toggle("hidden", this.views.size > 0);
    },

    add(info) {
      if (this.views.has(info.id)) return this.views.get(info.id);
      const v = new TermView(info, this);
      this.views.set(info.id, v);
      this.order.push(v);
      this.body.append(v.el);
      return v;
    },

    activate(v) {
      if (!v) return;
      this.active = v;
      H.store.set("term-active", v.id);
      for (const x of this.views.values()) x.el.classList.toggle("active", x === v);
      this.renderTabs();
      requestAnimationFrame(() => { this.fit(); v.vt.markAll(); v.paint(); v.focus(); v.toBottom(); });
    },

    async create() {
      this.build();
      if (!this.isOpen()) { this.toggle(true); return; }
      const { cols, rows } = this.size();
      try {
        const info = await api("POST", "/api/terminals", { root: S.project || null, cols, rows });
        const v = this.add(info);
        this.activate(v);
        this.connect();
      } catch (e) { toast(e.message, "error"); }
    },

    async close(v) {
      this.drop(v);
      try { await api("DELETE", `/api/terminals/${v.id}`); } catch { /* ended already */ }
    },

    drop(v) {
      if (!this.views.has(v.id)) return;
      this.views.delete(v.id);
      this.order = this.order.filter((x) => x !== v);
      v.el.remove();
      if (this.active === v) { this.active = this.order[this.order.length - 1] || null; if (this.active) this.activate(this.active); }
      this.renderTabs();
      if (!this.views.size) {
        this.disconnect();
        if (this.isOpen()) this.toggle(false);
      }
    },

    sync(list) {
      const ids = new Set(list.map((x) => x.id));
      for (const v of [...this.views.values()]) if (!ids.has(v.id)) this.drop(v);
      for (const info of list) {
        let v = this.views.get(info.id);
        if (!v) { v = this.add(info); if (!this.active) this.activate(v); }
        v.info = info;
        if (!info.alive && v.ended == null) {
          v.ended = info.code;
          if (info.code === 0) { setTimeout(() => this.close(v), 0); continue; }
          v.vt.feed(`\r\n\x1b[2m[The shell ended with code ${info.code}. Press a key to close this terminal.]\x1b[0m`);
          v.schedule();
        }
      }
      this.renderTabs();
    },

    connect() {
      if (this.es || VS) return;
      const since = [...this.views.values()].map((v) => `${v.id}:${v.offset}`).join(",");
      const es = new EventSource(H.withToken("/api/terminals/events" + (since ? "?since=" + encodeURIComponent(since) : "")));
      this.es = es;
      es.onmessage = (e) => {
        let ev;
        try { ev = JSON.parse(e.data); } catch { return; }
        this.retry = 0;
        if (ev.type === "terms") this.sync(ev.terms);
        else if (ev.type === "output") { const v = this.views.get(ev.id); if (v) v.data(ev.at, ev.data); }
      };
      es.onerror = () => {
        es.close();
        if (this.es !== es) return;
        this.es = null;
        if (!this.views.size) return;
        this.retry = Math.min(this.retry + 1, 6);
        setTimeout(() => { if (this.views.size) this.connect(); }, 400 * this.retry);
      };
    },

    disconnect() {
      if (this.es) { this.es.close(); this.es = null; }
    },

    async start() {
      this.build();
      try {
        const d = await api("GET", "/api/terminals");
        for (const info of d.terminals) this.add(info);
        if (this.order.length) {        // the one that was in front before the page was reloaded
          this.activate(this.views.get(H.store.get("term-active")) || this.order[this.order.length - 1]);
          this.connect();
        }
      } catch { /* offline */ }
      this.loaded = true;
      this.renderTabs();
      if (H.store.get("term-open")) this.toggle(true);
    },
  };

  H.terminal = {
    toggle: (on) => panel.toggle(on),
    open: () => panel.toggle(true),
    create: () => panel.create(),
    applySettings: () => panel.applyFont(),
    start: () => { if (!VS) panel.start(); },
    isOpen: () => panel.isOpen(),
    VT, keySeq,
  };
})();
