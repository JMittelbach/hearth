"""How the terminal UI looks: colours, the pixel astronomer, and rich renderables turned
into ANSI text. Nothing here talks to the network or the terminal."""
import io
import os
import re
from dataclasses import dataclass
from pathlib import Path

from rich import box
from rich.cells import cell_len
from rich.console import Console, Group
from rich.markdown import CodeBlock, Heading, ListItem, Markdown
from rich.panel import Panel
from rich.segment import Segment
from rich.syntax import Syntax
from rich.text import Text
from rich.theme import Theme as RichTheme

from . import mascot

# ---------------------------------------------------------------------- palette

DARK = {
    "accent": "#a78bfa", "deep": "#7651f0", "light": "#cdb0ff", "gold": "#e5ba7d",
    "dim": "#8d89a3", "faint": "#4b4763", "ok": "#7fd8a0", "err": "#ff7f93",
    "warn": "#efc46b", "add_bg": "#16301f", "del_bg": "#3a1922", "user_bg": "#25213a",
    "code": "#cdb0ff", "sel_bg": "#2e2850",
}
LIGHT = {
    "accent": "#7651f0", "deep": "#5a37d9", "light": "#9b7bf3", "gold": "#b47b22",
    "dim": "#6d6982", "faint": "#c8c3d8", "ok": "#17794a", "err": "#c42d4a",
    "warn": "#8f5d00", "add_bg": "#dff3e6", "del_bg": "#fbe3e8", "user_bg": "#efeaff",
    "code": "#6341d9", "sel_bg": "#e7e0ff",
}

MODES = {
    "ask": ("Read only", "Reads freely. Asks before every edit and command."),
    "edits": ("Auto-edit", "Edits files without asking. Asks before running commands."),
    "all": ("Approve for me", "Edits files and runs commands. Risky actions still ask."),
}
MODE_ALIASES = {"read": "ask", "ask": "ask", "readonly": "ask", "read-only": "ask",
                "auto": "edits", "edits": "edits", "auto-edit": "edits", "edit": "edits",
                "full": "all", "all": "all", "approve": "all"}
MODE_NAMES = {"ask": "read", "edits": "auto", "all": "full"}
EFFORTS = ("off", "low", "medium", "high")
EFFORT_INFO = {
    "off": ("Off", "Answers and acts right away."),
    "low": ("Low", "Plans briefly, then acts."),
    "medium": ("Medium", "Thinks before each step."),
    "high": ("High", "Thinks as long as it needs."),
}

SPINNER = ("◐", "◓", "◑", "◒")
TWINKLE = ("·", "✧", "✦", "✶", "✦", "✧")      # the playful spinner: a twinkling star
# The plain words that Kopernikus says in his own way when he is playful.
FUN_KINDS = {"Thinking…": "think", "Writing…": "write", "Working…": "work"}


@dataclass
class Look:
    width: int = 100
    color: str | None = "truecolor"   # rich color system, or None for plain text
    dark: bool = True

    @property
    def p(self) -> dict:
        return DARK if self.dark else LIGHT


def mode_label(mode: str) -> str:
    return MODES.get(mode or "ask", MODES["ask"])[0]


def parse_mode(word: str) -> str | None:
    return MODE_ALIASES.get((word or "").strip().lower())


def model_label(model_id: str) -> str:
    """mlx-community/Qwen3.5-9B-4bit -> Qwen3.5 9B"""
    name = (model_id or "").rstrip("/").split("/")[-1]
    while True:
        short = re.sub(r"(?i)[-_](\d+bit|bf16|fp16|f16|mlx|dwq|q\d(_k)?(_m)?|instruct|it|chat)$", "", name)
        if short == name:
            break
        name = short
    return name.replace("_", " ").replace("-", " ").strip() or model_id or "no model"


def effort_of(settings: dict) -> str:
    s = settings or {}
    e = s.get("effort")
    if e in EFFORTS:
        return e
    return "high" if s.get("thinking") else "off"


def tilde(path: str) -> str:
    home = str(Path.home())
    p = str(path or "")
    if p == home:
        return "~"
    return "~" + p[len(home):] if p.startswith(home + os.sep) else p


def rel(path: str, workspace: str) -> str:
    p = str(path or "")
    ws = str(workspace or "").rstrip("/")
    if ws and p.startswith(ws + "/"):
        return p[len(ws) + 1:]
    if ws and p == ws:
        return "."
    return tilde(p)


def clip(text: str, width: int) -> str:
    text = text.replace("\t", "    ")
    if cell_len(text) <= width:
        return text
    out, w = [], 0
    for ch in text:
        cw = cell_len(ch)
        if w + cw > width - 1:
            break
        out.append(ch)
        w += cw
    return "".join(out) + "…"


def elapsed(seconds: float) -> str:
    s = int(max(0, seconds))
    return f"{s}s" if s < 60 else f"{s // 60}m {s % 60:02d}s"


def fmt_tokens(n: int) -> str:
    n = int(n or 0)
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


# ---------------------------------------------------------------------- mascot



def pixels(art=None, palette=None) -> list:
    """Two pixel rows per text row with half blocks, as rich Text lines."""
    art = art or mascot.SPRITE
    pal = palette or mascot.PALETTE
    rows = list(art) + ([] if len(art) % 2 == 0 else ["." * len(art[0])])
    out = []
    for top, bot in zip(rows[0::2], rows[1::2]):
        line = Text()
        for t, b in zip(top, bot):
            ct = pal.get(t)
            cb = pal.get(b)
            if ct is None and cb is None:
                line.append(" ")
            elif cb is None:
                line.append("▀", style=ct)
            elif ct is None:
                line.append("▄", style=cb)
            elif ct == cb:
                line.append("█", style=ct)
            else:
                line.append("▀", style=f"{ct} on {cb}")
        out.append(line)
    return out


def eclipse_rows(r: int = 7) -> list:
    """The Sun nearly covered by the Moon, with its corona, as rows of palette letters."""
    n = 2 * r + 5
    c = n // 2
    rows = []
    for y in range(n):
        row = ""
        for x in range(n):
            d_sun = ((x - c) ** 2 + (y - c) ** 2) ** 0.5
            d_moon = ((x - c - 1) ** 2 + (y - c) ** 2) ** 0.5
            if d_moon <= r - 0.2:
                row += "o"
            elif d_sun <= r + 0.4:
                row += "F"
            elif d_sun <= r + 2.2 and (x + y) % 2 == 0:
                row += "y"
            else:
                row += "."
        rows.append(row)
    return rows


# ---------------------------------------------------------------------- markdown

_TRAIL = re.compile(r"[ ]+((?:\x1b\[[0-9;]*m)*)$")
_BLANK = re.compile(r"^(?:\s|\x1b\[[0-9;]*m)*$")


def _tidy(ansi: str) -> str:
    """Drop trailing spaces and leading/trailing blank lines of rendered text."""
    lines = [_TRAIL.sub(r"\1", ln) for ln in ansi.split("\n")]
    while lines and _BLANK.match(lines[0]):
        lines.pop(0)
    while lines and _BLANK.match(lines[-1]):
        lines.pop()
    return "\n".join(lines) + "\n" if lines else ""


class _Heading(Heading):
    def __rich_console__(self, console, options):
        text = self.text.copy()
        text.justify = "default"
        text.stylize("bold")
        yield text


class _Code(CodeBlock):
    def __rich_console__(self, console, options):
        code = str(self.text).rstrip()
        yield Syntax(code, self.lexer_name or "text", theme=self.theme, word_wrap=True,
                     background_color="default", padding=(0, 0, 0, 2))


class _Item(ListItem):
    def render_number(self, console, options, number, last_number):
        width = len(str(last_number)) + 2
        lines = console.render_lines(self.elements, options.update(width=options.max_width - width),
                                     style=self.style)
        style = console.get_style("markdown.item.number", default="none")
        for i, line in enumerate(lines):
            yield Segment(f"{number}.".rjust(width - 1) + " " if i == 0 else " " * width, style)
            yield from line
            yield Segment("\n")


class _Markdown(Markdown):
    elements = dict(Markdown.elements, heading_open=_Heading, fence=_Code, code_block=_Code,
                    list_item_open=_Item)


_ITEM = re.compile(r"^\s*([-*+]|\d{1,9}[.)])\s")
_FENCE = re.compile(r"^\s*(```+|~~~+)")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def split_blocks(text: str, final: bool = False):
    """Split streamed markdown into finished blocks and the unfinished rest.

    A block ends at a blank line outside a code fence, or right after a closing fence. A list
    stays one block across blank lines while its items or their indented text go on, so a
    blank line ends a list only once the next line shows it does not continue. A table
    starts a block of its own. With final, the last block counts as finished too.
    Returns (blocks, consumed) where consumed is how many characters the blocks used."""
    blocks, cur, fence = [], [], None
    pos = consumed = 0
    pending = None                             # where a blank line after the block ended
    starts = []                                # where each line of cur starts

    def close(at):
        nonlocal cur, starts, consumed
        if cur:
            blocks.append("".join(cur).rstrip("\n") + "\n")
        cur, starts, consumed = [], [], at

    for line in text.splitlines(keepends=True):
        begin = pos
        pos += len(line)
        if not line.endswith("\n"):
            pos = begin
            break                              # an unfinished line is never complete
        stripped = line.strip()
        m = _FENCE.match(line)
        if fence:
            cur.append(line)
            starts.append(begin)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not stripped.strip("`~"):
                fence = None
                if not (cur and _ITEM.match(cur[0])):
                    close(pos)
            continue
        if not stripped:
            if cur and pending is None:
                pending = begin
            elif not cur:
                consumed = pos
            continue
        if pending is not None:
            goes_on = _ITEM.match(cur[0]) and (line[:1] in " \t" or _ITEM.match(line))
            if goes_on:
                cur.append("\n")
                starts.append(pending)
            else:
                close(begin)
            pending = None
        if _TABLE_SEP.match(line) and len(cur) >= 2 and "|" in cur[-1] and "|" not in cur[-2]:
            header, at = cur[-1], starts[-1]
            cur, starts = cur[:-1], starts[:-1]
            close(at)
            cur, starts = [header], [at]
        if m:
            fence = m.group(1)
        cur.append(line)
        starts.append(begin)
    if cur and not fence and (final or (pending is not None and not _ITEM.match(cur[0]))):
        close(pos)
    return [b for b in blocks if b.strip()], consumed


def _prepare(text: str) -> str:
    """Make what rich's markdown would drop readable: <br> in tables, task boxes, <url>."""
    out, fence = [], None
    for line in text.split("\n"):
        m = _FENCE.match(line)
        if fence:
            if m and m.group(1)[0] == fence[0] and not line.strip().strip("`~"):
                fence = None
        elif m:
            fence = m.group(1)
        else:
            line = re.sub(r"<br\s*/?>", " ", line, flags=re.I)
            line = re.sub(r"^(\s*[-*+]\s+)\[([ xX])\]\s+", lambda k: k.group(1) + ("☐ " if k.group(2) == " " else "☑ "), line)
            line = re.sub(r"<(https?://[^\s<>]+)>", r"\1", line)
        out.append(line)
    return "\n".join(out)


# ---------------------------------------------------------------------- renderer

class Renderer:
    """Builds the ANSI text the UI prints. One per terminal look (width, colours, theme)."""

    def __init__(self, look: Look | None = None):
        self.look = look or Look()

    @property
    def p(self):
        return self.look.p

    @property
    def width(self):
        return max(40, self.look.width)

    def _theme(self):
        p = self.p
        return RichTheme({
            "markdown.code": p["code"], "markdown.code_block": "none",
            "markdown.h1": f"bold {p['accent']}", "markdown.h2": f"bold {p['accent']}",
            "markdown.h3": "bold", "markdown.h4": "bold", "markdown.h5": "bold", "markdown.h6": "bold",
            "markdown.h1.border": p["faint"],
            "markdown.item.bullet": p["accent"], "markdown.item.number": p["accent"],
            "markdown.link": f"underline {p['accent']}", "markdown.link_url": p["dim"],
            "markdown.block_quote": f"italic {p['dim']}", "markdown.hr": p["faint"],
            "markdown.table.border": p["faint"], "markdown.table.header": "bold",
            "markdown.strong": "bold", "markdown.em": "italic",
        }, inherit=True)

    def render(self, *items, width=None) -> str:
        buf = io.StringIO()
        con = Console(file=buf, width=width or self.width, color_system=self.look.color,
                      force_terminal=self.look.color is not None, no_color=self.look.color is None,
                      highlight=False, emoji=False, markup=False, theme=self._theme(),
                      legacy_windows=False, soft_wrap=False)
        for it in items:
            con.print(it)
        return buf.getvalue()

    # -- building blocks

    def _indent(self, ansi: str, first: str, rest: str) -> str:
        lines = ansi.rstrip("\n").split("\n")
        return "\n".join((first if i == 0 else rest if not _BLANK.match(ln) else "") + ln
                         for i, ln in enumerate(lines)) + "\n"

    def _prefix(self, glyph: str, style: str) -> str:
        return self.render(Text(glyph, style=style), width=8).rstrip("\n")

    def code_theme(self) -> str:
        return "ansi_dark" if self.look.dark else "ansi_light"

    # -- transcript pieces

    def header(self, version: str, model: str, mode: str, folder: str, branch: str | None,
               plain=False, day: str | None = None) -> str:
        p = self.p
        title = Text.assemble(("Kopernikus", f"bold {p['accent']}"), (f" {version}", p["dim"]))
        place = Text(tilde(folder), style=p["dim"])
        if branch:
            place.append(f" ({branch})", style=p["faint"] if self.look.dark else p["dim"])
        lines = [title,
                 Text.assemble((model_label(model), ""), (" · ", p["dim"]), (mode_label(mode), "")),
                 place,
                 Text("/help for commands · esc to interrupt", style=p["dim"])]
        if mascot.FUN_LINES.get(day or ""):
            lines.append(Text(mascot.FUN_LINES[day], style=f"bold {p['accent']}"))
        if plain or self.look.color in (None, "standard", "windows"):
            star = Text("✦ ", style=p["gold"])
            out = [Text.assemble(star, lines[0])] + [Text.assemble("  ", ln) for ln in lines[1:]]
            return "\n" + self.render(*out) + "\n"
        sprite, pal = mascot.dressed(day, mascot.PALETTE if self.look.dark else mascot.PALETTE_LIGHT, light=not self.look.dark)
        art = pixels(sprite, pal)
        pad = (len(art) - len(lines)) // 2
        info = [Text()] * pad + lines + [Text()] * (len(art) - len(lines) - pad)
        rows = []
        for a, b in zip(art, info):
            rows.append(Text.assemble(" ", a, "   ", b))
        return "\n" + self.render(*rows) + "\n"

    def user(self, text: str, steered=False, images=None, files=None) -> str:
        p = self.p
        w = self.width - 1
        lines = (text or "").rstrip().split("\n") or [""]
        if not (text or "").strip() and (images or files):
            n = len(images or []) + len(files or [])
            lines = [f"[{n} attachment{'s' if n != 1 else ''}]"]
        out = []
        for i, line in enumerate(lines):
            lead = Text("› ", style=f"bold {p['accent']}") if i == 0 else Text("  ")
            body = Text(clip(line, w - 3))
            t = Text.assemble(lead, body)
            t.pad_right(max(0, w - cell_len(t.plain)))
            t.stylize(f"on {p['user_bg']}")
            out.append(t)
        if images:
            names = ", ".join(i.get("name") or "image" for i in images[:4])
            more = f" +{len(images) - 4}" if len(images) > 4 else ""
            out.append(Text(f"  ⎿ {len(images)} image{'s' if len(images) != 1 else ''} · {clip(names, w - 20)}{more}",
                            style=p["dim"]))
        if files:
            names = ", ".join(f.get("name") or "file" for f in files[:4])
            more = f" +{len(files) - 4}" if len(files) > 4 else ""
            out.append(Text(f"  ⎿ {len(files)} file{'s' if len(files) != 1 else ''} · {clip(names, w - 20)}{more}",
                            style=p["dim"]))
        if steered:
            out.append(Text("  ↳ sent while working", style=p["dim"]))
        return self.render(*out) + "\n"

    def markdown(self, text: str, first=True) -> str:
        """Finished markdown of an assistant message, one block after the other with one
        blank line between them (rich's own spacing between elements is uneven)."""
        blocks, used = split_blocks(text.strip("\n") + "\n\n", final=True)
        out = []
        for b in blocks or [text]:
            md = _Markdown(_prepare(b.strip("\n")), code_theme=self.code_theme(), hyperlinks=False,
                           justify="default")
            body = _tidy(self.render(md, width=self.width - 2))
            if not body.strip():
                continue
            lead = self._prefix("● ", "bold") if first and not out else "  "
            out.append(self._indent(body, lead, "  ") + "\n")
        return "".join(out)

    def thought(self, seconds: float | None) -> str:
        label = f"✻ Thought for {elapsed(seconds)}" if seconds else "✻ Thought"
        return self.render(Text(label, style=f"italic {self.p['dim']}")) + "\n"

    def stats(self, stats: dict, seconds: float | None = None) -> str:
        bits = []
        if stats.get("gen_tps"):
            bits.append(f"{stats['gen_tps']:.0f} tok/s")
        if stats.get("ttft_s") is not None and stats.get("ttft_s") != "":
            bits.append(f"{float(stats['ttft_s']):.1f} s to first token")
        if seconds:
            bits.append(f"{seconds:.1f} s")
        if not bits:
            return ""
        return self.render(Text("  " + " · ".join(bits), style=self.p["dim"])) + "\n"

    def fun(self, kind: str) -> str | None:
        """The hidden commands' pictures (/dragon, /ufo, /party, /meteors, /eclipse), or None
        when the terminal cannot show pixels."""
        p = self.p
        if self.look.color in (None, "standard", "windows"):
            return None
        pal = {**(mascot.PALETTE if self.look.dark else mascot.PALETTE_LIGHT),
               **(mascot.ART_PALETTE if self.look.dark else mascot.ART_PALETTE_LIGHT)}
        if kind == "dragon":
            rows = [r + "....." for r in mascot.DRAGON["mid"]]
            for x, y, c in mascot.FIRE:
                rows[y] = rows[y][:x] + c + rows[y][x + 1:]
            art, words = rows, "Kopernikus's dragon says hello."
        elif kind == "ufo":
            art, words = mascot.UFO[0], "We come in peace. Carry on coding."
        elif kind == "party":
            art, words = mascot.wizard_frame("up", 3, dy=-1), "Party in the observatory!"
        elif kind == "eclipse":
            art, words = eclipse_rows(), "Totality! The Sun's corona is out."
        elif kind == "meteors":
            import random
            rnd = random.Random(7)
            sky = []
            for _ in range(4):
                line = Text("  ")
                for _ in range(min(self.width - 4, 56) // 4):
                    line.append(rnd.choice(["   ", "   ", " · ", " ✦ ", " ˚ ", " ✧ "]),
                                style=rnd.choice([p["gold"], p["light"], p["dim"]]))
                sky.append(line)
            sky.append(Text("  Make a wish.", style=f"bold {p['accent']}"))
            return "\n" + self.render(*sky) + "\n"
        else:
            return None
        rows = [Text.assemble("  ", a) for a in pixels(art, pal)]
        rows.append(Text("  " + words, style=f"bold {p['accent']}"))
        return "\n" + self.render(*rows) + "\n"

    def note(self, text: str, level="info") -> str:
        p = self.p
        glyph, style = {"error": ("✗", p["err"]), "warn": ("⚠", p["warn"]),
                        "ok": ("✓", p["ok"])}.get(level, ("·", p["dim"]))
        return self.render(Text.assemble((glyph + " ", style), (text, style if level != "info" else p["dim"]))) + "\n"

    def interrupted(self, what="Interrupted") -> str:
        return self.render(Text.assemble(("  ⎿ ", self.p["dim"]), (what, self.p["warn"]))) + "\n"

    def separator(self, label: str) -> str:
        p = self.p
        w = self.width - 1
        side = max(2, (w - cell_len(label) - 2) // 2)
        t = Text.assemble(("─" * side, p["faint"]), (f" {label} ", p["dim"]),
                          ("─" * max(2, w - side - cell_len(label) - 2), p["faint"]))
        return self.render(t) + "\n"

    # -- tools

    def tool(self, item: dict, workspace: str) -> str:
        p = self.p
        name = item.get("name") or "?"
        status = item.get("status")
        verb, target, extra = tool_title(item, workspace)
        color = {"done": p["accent"], "error": p["err"], "denied": p["dim"],
                 "interrupted": p["dim"]}.get(status, p["dim"])
        if name == "run_command" and status == "done" and item.get("exit_code") not in (0, None):
            color = p["err"]
        w = self.width - 1
        head = Text.assemble(("● ", color), (verb, "bold"), " ")
        head.append(clip(target, max(10, w - cell_len(head.plain) - cell_len(extra) - 1)))
        if extra:
            head.append(" " + extra, style=p["dim"])
        out = [head]
        sub = []
        if status == "denied":
            sub.append(Text(item.get("detail") or "Declined", style=p["warn"]))
        elif status == "interrupted":
            sub.append(Text("Interrupted", style=p["warn"]))
        elif status == "error":
            msg = (item.get("output") or item.get("detail") or "Failed").strip().splitlines()
            sub.append(Text(clip(msg[-1] if msg else "Failed", w - 6), style=p["err"]))
        elif name in ("edit_file", "write_file") and item.get("diff"):
            return self.render(*out) + self.diff(item["diff"], limit=12) + "\n"
        elif name == "run_command":
            sub += self._output_tail(item, w)
        elif item.get("detail"):
            sub.append(Text(item["detail"], style=p["dim"]))
        for i, t in enumerate(sub):
            out.append(Text.assemble(("  ⎿ " if i == 0 else "    ", p["dim"]), t))
        return self.render(*out) + "\n"

    def _output_tail(self, item, w):
        p = self.p
        lines = [ln for ln in (item.get("output") or "").rstrip().splitlines()
                 if ln.strip() and not re.fullmatch(r"\s*[-=_*~#.]{8,}\s*", ln)]
        rows = []
        if not lines:
            rows.append(Text("(no output)", style=p["dim"]))
        else:
            shown = lines[-4:] if len(lines) > 5 else lines
            if len(lines) > 5:
                rows.append(Text(f"… +{len(lines) - 4} lines", style=p["dim"]))
            rows += [Text(clip(ln, w - 6), style=p["dim"]) for ln in shown]
        code = item.get("exit_code")
        if code not in (0, None):
            rows.append(Text(item.get("detail") or f"exit {code}", style=p["err"]))
        return rows

    def diff(self, diff: str, limit=12, indent=4) -> str:
        p = self.p
        rows = diff_rows(diff, context=1)
        w = self.width - 1
        shown = rows[:limit]
        width_no = max([len(str(r[1] or r[2] or "")) for r in shown] + [2])
        out = []
        for kind, old, new, line in shown:
            if kind == "gap":
                out.append(Text(" " * indent + " " * width_no + "  ⋮", style=p["faint"]))
                continue
            no = new if kind in ("+", " ") else old
            body = clip(line, w - indent - width_no - 3)
            t = Text(" " * indent)
            if kind == " ":
                t.append(f"{no:>{width_no}}   {body}", style=p["dim"])
            else:
                fg, bg = (p["ok"], p["add_bg"]) if kind == "+" else (p["err"], p["del_bg"])
                seg = Text(f"{no:>{width_no}} {kind} ", style=fg)
                seg.append(body)
                seg.pad_right(max(0, w - indent - cell_len(seg.plain)))
                seg.stylize(f"on {bg}")
                t.append(seg)
            out.append(t)
        if len(rows) > limit:
            out.append(Text(" " * indent + f"… +{len(rows) - limit} lines", style=p["dim"]))
        return self.render(*out) if out else ""

    # -- panels shown above the input

    def approval(self, item: dict, workspace: str, selected: int, max_lines=14) -> str:
        p = self.p
        name = item.get("name")
        args = item.get("args") or {}
        parts = [Text(approval_question(item), style="bold")]
        if name == "run_command":
            cmd = (args.get("command") or "").rstrip()
            lines = cmd.splitlines() or [""]
            parts.append(Text(""))
            for ln in lines[:max_lines]:
                parts.append(Text("  " + ln, style=p["code"]))
            if len(lines) > max_lines:
                parts.append(Text(f"  … +{len(lines) - max_lines} lines", style=p["dim"]))
        elif name in ("edit_file", "write_file"):
            target = rel(item.get("path") or args.get("path") or "", workspace)
            parts.append(Text(""))
            parts.append(Text.assemble(("  ", ""), (target, "bold")))
            if item.get("diff"):
                parts.append(Text.from_ansi(self.diff(item["diff"], limit=max_lines, indent=2).rstrip("\n")))
        else:
            parts.append(Text("  " + clip(str(args), self.width - 10), style=p["dim"]))
        for r in item.get("reasons") or []:
            parts.append(Text(""))
            parts.append(Text(f"⚠ {r}", style=p["warn"]))
        parts.append(Text(""))
        for i, label in enumerate(approval_options(item)):
            on = i == selected
            parts.append(Text.assemble(("❯ " if on else "  ", f"bold {p['accent']}"),
                                       (f"{i + 1}. ", p["accent"] if on else p["dim"]),
                                       (label, f"bold {p['accent']}" if on else "")))
        panel = Panel(Group(*parts), box=box.ROUNDED, border_style=p["accent"], padding=(0, 1),
                      width=min(self.width - 1, 110))
        return self.render(panel)

    def picker(self, title: str, options: list, selected: int, hint: str, top: int = 0,
               rows: int = 10) -> str:
        """options: (label, detail, marked)."""
        p = self.p
        parts = [Text(title, style="bold"), Text("")]
        view = options[top:top + rows]
        lw = max([cell_len(o[0]) for o in view] + [8])
        lw = min(lw, max(20, self.width - 40))
        for i, (label, detail, marked) in enumerate(view, start=top):
            on = i == selected
            t = Text.assemble(("❯ " if on else "  ", f"bold {p['accent']}"),
                              (clip(label, lw).ljust(lw), f"bold {p['accent']}" if on else ""))
            if detail:
                t.append("  " + clip(detail, max(10, self.width - lw - 16)), style=p["dim"])
            if marked:
                t.append("  ✓", style=p["ok"])
            parts.append(t)
        if len(options) > rows:
            parts.append(Text(f"  {top + 1}–{min(len(options), top + rows)} of {len(options)}",
                              style=p["faint"] if self.look.dark else p["dim"]))
        parts += [Text(""), Text(hint, style=p["dim"])]
        panel = Panel(Group(*parts), box=box.ROUNDED, border_style=p["accent"], padding=(0, 1),
                      width=min(self.width - 1, 110))
        return self.render(panel)

    def help(self, commands: list, keys: list) -> str:
        p = self.p
        out = [Text("Commands", style=f"bold {p['accent']}")]
        cw = max(len(c) for c, _ in commands) + 3
        for c, d in commands:
            out.append(Text.assemble(("  " + c.ljust(cw), "bold"), (d, p["dim"])))
        out += [Text(""), Text("Keys", style=f"bold {p['accent']}")]
        kw = max(len(k) for k, _ in keys) + 3
        for k, d in keys:
            out.append(Text.assemble(("  " + k.ljust(kw), "bold"), (d, p["dim"])))
        return self.render(*out) + "\n"

    def table(self, rows: list, title: str | None = None) -> str:
        """Simple two column key/value list."""
        p = self.p
        out = [Text(title, style=f"bold {p['accent']}")] if title else []
        kw = max(len(k) for k, _ in rows) + 3 if rows else 0
        for k, v in rows:
            out.append(Text.assemble(("  " + k.ljust(kw), p["dim"]), (str(v), "")))
        return self.render(*out) + "\n"

    def git_summary(self, st: dict, counts: dict) -> str:
        p = self.p
        if not st.get("repo"):
            return self.note("This folder is not a git repository.", "info")
        head = Text.assemble(("● ", p["accent"]), ("Changes", "bold"))
        br = st.get("branch") or "detached HEAD"
        head.append(f" on {br}", style=p["dim"])
        if st.get("ahead") or st.get("behind"):
            head.append(f" · ↑{st.get('ahead', 0)} ↓{st.get('behind', 0)}", style=p["dim"])
        out = [head]
        files = st.get("files") or []
        if not files:
            out.append(Text.assemble(("  ⎿ ", p["dim"]), ("Nothing to commit, working tree clean", p["dim"])))
        colors = {"M": p["warn"], "A": p["ok"], "U": p["ok"], "D": p["err"], "R": p["accent"],
                  "!": p["err"]}
        for i, f in enumerate(files[:30]):
            code = f.get("code", "M")
            t = Text.assemble(("  ⎿ " if i == 0 else "    ", p["dim"]),
                              (code if code != "U" else "?", f"bold {colors.get(code, '')}"), " ",
                              (clip(f.get("path", ""), self.width - 24), ""))
            a, r = counts.get(f.get("path"), (0, 0))
            if a or r:
                t.append(f"  +{a}", style=p["ok"])
                t.append(f" −{r}", style=p["err"])
            out.append(t)
        if len(files) > 30:
            out.append(Text(f"    … +{len(files) - 30} files", style=p["dim"]))
        return self.render(*out) + "\n"


# ---------------------------------------------------------------------- helpers on items

def tool_title(item: dict, workspace: str):
    """('Read', 'calc.py', '') style summary of a tool call, in the past tense."""
    name = item.get("name") or "?"
    a = item.get("args") or {}
    path = rel(item.get("path") or a.get("path") or "", workspace)
    if name == "read_file":
        rng = ""
        if a.get("start_line") or a.get("end_line"):
            rng = f"lines {a.get('start_line') or 1}–{a.get('end_line') or '…'}"
        return "Read", path or "?", rng if item.get("status") != "done" else ""
    if name == "list_dir":
        return "Listed", path if path not in ("", ".") else "project folder", ""
    if name == "find_files":
        return "Searched", a.get("pattern") or "*", ""
    if name == "grep":
        where = rel(a.get("path") or ".", workspace)
        return "Searched for", f"\"{a.get('pattern', '')}\"" + (f" in {where}" if where not in (".", "") else ""), ""
    if name == "edit_file":
        return "Edited", path, f"({item['detail']})" if str(item.get("detail", "")).startswith("+") else ""
    if name == "write_file":
        created = item.get("created") or "@@ -0,0 " in (item.get("diff") or "")
        n = (item.get("diff") or "").count("\n+") - (1 if item.get("diff") else 0)
        if created:
            return "Created", path, f"({n} lines)" if n > 0 else ""
        return "Wrote", path, f"({item['detail']})" if str(item.get("detail", "")).startswith("+") else ""
    if name == "run_command":
        cmd = (a.get("command") or "").strip().splitlines()
        return "Ran", (cmd[0] + (" …" if len(cmd) > 1 else "")) if cmd else "?", ""
    return name, ", ".join(f"{k}={v}" for k, v in a.items())[:80], ""


def activity_label(run: dict, items: list, workspace: str) -> str:
    """What Kopernikus is doing right now, for the live line above the input."""
    phase = (run or {}).get("phase")
    if phase == "loading":
        return "Loading model…"
    if phase == "waiting":
        return "Waiting for the model…"
    if phase == "queued":
        return "Queued…"
    if phase == "approval":
        return "Waiting for approval"
    if phase == "compact":
        return "Tidying context…"
    if phase == "vision":
        return "Looking at the image…"
    if phase == "prefill":
        total = run.get("total") or 0
        if total >= 4000 and run.get("done"):
            return f"Reading context… {int(100 * run['done'] / total)}%"
        return "Thinking…"
    if phase == "tool":
        it = next((i for i in reversed(items or []) if i.get("type") == "tool"
                   and i.get("status") == "running"), None)
        if it:
            return tool_doing(it, workspace)
        return "Working…"
    if phase == "generate":
        it = next((i for i in reversed(items or []) if i.get("type") == "assistant"), None)
        if it and it.get("text"):
            return "Writing…"
        return "Thinking…"
    if phase == "tool_call":
        return "Working…"
    return "Thinking…"


def tool_doing(item: dict, workspace: str) -> str:
    name = item.get("name")
    a = item.get("args") or {}
    path = rel(a.get("path") or "", workspace)
    if name == "read_file":
        return f"Reading {path}"
    if name == "list_dir":
        return f"Listing {path or '.'}"
    if name == "find_files":
        return f"Finding {a.get('pattern', 'files')}"
    if name == "grep":
        return f"Searching for {a.get('pattern', '')}"
    if name == "edit_file":
        return f"Editing {path}"
    if name == "write_file":
        return f"Writing {path}"
    if name == "run_command":
        cmd = (a.get("command") or "").strip().splitlines()
        return f"Running `{clip(cmd[0], 50) if cmd else ''}`…"
    return f"Running {name}…"


def approval_question(item: dict) -> str:
    name = item.get("name")
    if name == "run_command":
        return "Run this command?"
    if name == "edit_file":
        return "Apply this edit?"
    if name == "write_file":
        diff = item.get("diff") or ""
        return "Create this file?" if (not diff or "@@ -0,0 " in diff) else "Overwrite this file?"
    return "Allow this action?"


def always_label(label: str) -> str:
    m = re.match(r"(?i)always allow (.+)$", label.strip())
    if m:
        return f"Yes, and don't ask again for {m.group(1)} in this chat"
    if label.lower().startswith("allow "):
        return "Yes, " + label[0].lower() + label[1:]
    return "Yes, " + label


def approval_options(item: dict) -> list:
    opts = ["Yes"]
    if item.get("allow_label"):
        opts.append(always_label(item["allow_label"]))
    opts.append("No, and tell Kopernikus what to do instead (esc)")
    return opts


def approval_decisions(item: dict) -> list:
    return ["allow"] + (["always"] if item.get("allow_label") else []) + ["deny"]


def diff_rows(diff: str, context: int = 1) -> list:
    """Parse a unified diff into (kind, old_no, new_no, text); kind is + - space or gap.
    Only `context` unchanged lines are kept around each change."""
    rows = []
    o = n = 0
    for line in (diff or "").splitlines():
        if line.startswith(("--- ", "+++ ")):
            continue
        m = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
        if m:
            o, n = int(m.group(1)), int(m.group(2))
            if rows:
                rows.append(("gap", None, None, ""))
            continue
        if line.startswith("\\"):
            continue
        if line.startswith("+"):
            rows.append(("+", None, n, line[1:]))
            n += 1
        elif line.startswith("-"):
            rows.append(("-", o, None, line[1:]))
            o += 1
        else:
            rows.append((" ", o, n, line[1:]))
            o += 1
            n += 1
    if context is None:
        return rows
    changed = [i for i, r in enumerate(rows) if r[0] in "+-"]
    keep = set()
    for i in changed:
        keep.update(range(i - context, i + context + 1))
    out, last = [], None
    for i, r in enumerate(rows):
        if r[0] == "gap" or i not in keep:
            continue
        if last is not None and i != last + 1 and out and out[-1][0] != "gap":
            out.append(("gap", None, None, ""))
        out.append(r)
        last = i
    return out


def diff_counts(diff: str) -> dict:
    """Added and removed lines per file of a git diff."""
    counts, cur = {}, None
    for line in (diff or "").splitlines():
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(.+?) b/(.+)$", line)
            cur = m.group(2) if m else None
            if cur:
                counts.setdefault(cur, [0, 0])
        elif cur and line.startswith("+") and not line.startswith("+++"):
            counts[cur][0] += 1
        elif cur and line.startswith("-") and not line.startswith("---"):
            counts[cur][1] += 1
    return {k: tuple(v) for k, v in counts.items()}


def parse_osc11(reply: str):
    """True for a dark background, False for light, None if the reply is not understood."""
    m = re.search(r"rgb:([0-9a-fA-F]+)/([0-9a-fA-F]+)/([0-9a-fA-F]+)", reply or "")
    if not m:
        return None
    vals = [int(x, 16) / (16 ** len(x) - 1) for x in m.groups()]
    lum = 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]
    return lum < 0.5


def dark_from_env(env=None):
    env = os.environ if env is None else env
    t = (env.get("KOPERNIKUS_THEME") or "").lower()
    if t in ("light", "dark"):
        return t == "dark"
    fgbg = env.get("COLORFGBG", "")
    if fgbg:
        try:
            bg = int(fgbg.split(";")[-1])
            return bg in (0, 1, 2, 3, 4, 5, 6, 8)
        except ValueError:
            pass
    return None
