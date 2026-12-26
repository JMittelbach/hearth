"""Kopernikus in the terminal: an inline chat (no full-screen takeover, the scrollback stays
normal). prompt_toolkit draws the live area at the bottom (activity, approvals, input,
toolbar); everything finished is printed above it, rendered with rich."""
import asyncio
import functools
import os
import platform
import random
import select
import shutil
import subprocess
import sys
import tempfile
import termios
import time
import tty
from pathlib import Path

from prompt_toolkit.application import Application, run_in_terminal
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import ANSI
from prompt_toolkit.history import FileHistory, InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import ConditionalContainer, HSplit, Layout, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.layout.processors import Processor, Transformation
from prompt_toolkit.output.color_depth import ColorDepth
from prompt_toolkit.patch_stdout import patch_stdout
from prompt_toolkit.styles import Style

from . import __version__, config, mascot, models
from .platform_util import open_url
from .tui_client import Api, ApiError, EventStream
from .tui_render import (EFFORT_INFO, EFFORTS, FUN_KINDS, MODES, SPINNER, TWINKLE, Look, Renderer, activity_label,
                         approval_decisions, approval_options, clip, dark_from_env, diff_counts,
                         effort_of, elapsed, fmt_tokens, mode_label, model_label, parse_mode,
                         parse_osc11, tilde)
from .tui_state import Chat, Printer

COMMANDS = [
    ("/help", "Commands and keys"),
    ("/new", "Start a new chat"),
    ("/resume", "Continue an earlier chat in this folder"),
    ("/rename", "Give this chat a new name"),
    ("/model", "Choose the model"),
    ("/effort", "How long the model thinks: off, low, medium, high"),
    ("/mode", "Read only, Auto-edit or Approve for me"),
    ("/compact", "Free up context now"),
    ("/diff", "Uncommitted changes"),
    ("/commit", "Commit all changes with a suggested message"),
    ("/status", "Model, chat and context"),
    ("/web", "Open this chat in the browser"),
    ("/quit", "Exit"),
]
SECRETS = ("/dragon", "/ufo", "/party", "/meteors", "/eclipse")      # hidden: easter eggs
ALIASES = {"/exit": "/quit", "/q": "/quit", "/clear": "/new", "/?": "/help"}
EXIT_WORDS = ("exit", "quit")   # typed alone, as in a shell, they end kop
ARGS = {
    "/mode": [("read", MODES["ask"][0]), ("auto", MODES["edits"][0]), ("full", MODES["all"][0])],
    "/effort": [(e, EFFORT_INFO[e][1]) for e in EFFORTS],
    "/model": [("qwen4", "Qwen4 35B-A3B, the newest (downloads it)"), ("9b", "Qwen3.5 9B, the default"),
               ("qwen3.5-35b", "Qwen3.5 35B-A3B"), ("coder", "Qwen3 Coder 30B-A3B"), ("4b", "Qwen3.5 4B"),
               ("2b", "Qwen3.5 2B"), ("uncensored", "an uncensored Qwen, without refusals (downloads it)")],
}
KEYS = [
    ("enter", "send · queues while Kopernikus works"),
    ("alt+enter", "send now while working · new line when idle"),
    ("ctrl+j", "new line"),
    ("esc", "interrupt"),
    ("shift+tab", "switch mode"),
    ("ctrl+v", "paste an image"),
    ("↑ ↓", "earlier messages"),
    ("ctrl+c", "clear the input · press twice to exit"),
    ("ctrl+d", "exit · or type exit"),
]
MODE_CYCLE = ["ask", "edits", "all"]


# ---------------------------------------------------------------------- terminal helpers

def query_background(timeout=0.35):
    """Ask the terminal for its background colour (OSC 11). DA1 is sent after it, so the
    terminal's answer to DA1 tells us no OSC 11 answer is coming."""
    try:
        fd = sys.stdin.fileno()
        if not (os.isatty(fd) and sys.stdout.isatty()):
            return None
        old = termios.tcgetattr(fd)
    except (OSError, ValueError, termios.error):
        return None
    buf = b""
    try:
        tty.setraw(fd)
        os.write(sys.stdout.fileno(), b"\x1b]11;?\x1b\\\x1b[c")
        end = time.time() + timeout
        while time.time() < end:
            r, _, _ = select.select([fd], [], [], max(0.0, end - time.time()))
            if not r:
                break
            buf += os.read(fd, 1024)
            tail = buf.split(b"\x1b[?", 1)
            if len(tail) == 2 and b"c" in tail[1]:
                break
    except OSError:
        pass
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    return parse_osc11(buf.decode("latin-1"))


def detect_look() -> Look:
    from rich.console import Console
    width = shutil.get_terminal_size((100, 30)).columns
    color = None if os.environ.get("NO_COLOR") else Console().color_system
    dark = dark_from_env()
    if dark is None:
        dark = query_background()
    return Look(width=width, color=color, dark=True if dark is None else dark)


def git_branch(path: str):
    """Current branch from .git/HEAD, without running git."""
    p = Path(path).resolve()
    for d in (p, *p.parents):
        g = d / ".git"
        if g.is_file():
            try:
                line = g.read_text().strip()
                if line.startswith("gitdir:"):
                    g = (d / line[7:].strip()).resolve()
            except OSError:
                return None
        if g.is_dir():
            try:
                head = (g / "HEAD").read_text().strip()
            except OSError:
                return None
            return head[16:] if head.startswith("ref: refs/heads/") else head[:7]
    return None


IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".webp": "image/webp"}


def image_file(text: str):
    """The path in pasted or dropped text if it is one image file (terminals paste dropped
    files as paths, sometimes quoted or with escaped spaces)."""
    got = dropped_files(text)
    if got and len(got) == 1 and got[0].suffix.lower() in IMAGE_TYPES:
        return got[0]
    return None


def dropped_files(text: str):
    """The files in pasted text when it is nothing but paths of existing files: what a
    terminal pastes when files are dropped on it (quoted, with escaped spaces, or as
    file:// URLs). None for any other text."""
    import shlex
    from urllib.parse import unquote
    t = (text or "").strip()
    if not t or len(t) > 8000:
        return None
    try:
        parts = shlex.split(t.replace("\n", " "))
    except ValueError:
        return None
    out = []
    for part in parts:
        if part.startswith("file://"):
            part = unquote(part[7:])
        p = Path(part).expanduser()
        try:
            if not (p.is_absolute() or part.startswith("~")) or not p.is_file() or \
                    p.stat().st_size > 50_000_000:
                return None
        except OSError:
            return None
        out.append(p)
    return out or None


def clipboard_image():
    """(bytes, name, mime) of an image on the clipboard, or None."""
    try:
        if platform.system() == "Darwin":
            fd, tmp = tempfile.mkstemp(suffix=".png", prefix="kopernikus-")
            os.close(fd)
            # The path arrives as an argument, so AppleScript never parses it.
            script = ['on run argv', 'set png to (the clipboard as «class PNGf»)',
                      'set f to open for access POSIX file (item 1 of argv) with write permission',
                      'set eof f to 0', 'write png to f', 'close access f', 'end run']
            args = ["osascript"]
            for line in script:
                args += ["-e", line]
            r = subprocess.run(args + ["--", tmp], capture_output=True, timeout=10)
            try:
                data = Path(tmp).read_bytes() if r.returncode == 0 else b""
            finally:
                Path(tmp).unlink(missing_ok=True)
            if data:
                return data, "pasted.png", "image/png"
            # an image file copied in Finder
            r = subprocess.run(["osascript", "-e", "POSIX path of (the clipboard as «class furl»)"],
                               capture_output=True, text=True, timeout=10)
            f = image_file(r.stdout) if r.returncode == 0 else None
            if f:
                return f.read_bytes(), f.name, IMAGE_TYPES[f.suffix.lower()]
            return None
        if shutil.which("wl-paste"):
            types = subprocess.run(["wl-paste", "--list-types"], capture_output=True, text=True, timeout=5).stdout
            if "image/png" in types:
                data = subprocess.run(["wl-paste", "--type", "image/png"], capture_output=True, timeout=10).stdout
                return (data, "pasted.png", "image/png") if data else None
        if shutil.which("xclip"):
            targets = subprocess.run(["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"],
                                     capture_output=True, text=True, timeout=5).stdout
            if "image/png" in targets:
                data = subprocess.run(["xclip", "-selection", "clipboard", "-t", "image/png", "-o"],
                                      capture_output=True, timeout=10).stdout
                return (data, "pasted.png", "image/png") if data else None
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def ago(ts) -> str:
    if not ts:
        return ""
    s = max(0, time.time() - float(ts))
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    days = int(s // 86400)
    return "yesterday" if days == 1 else f"{days} days ago"


def _mix(a: str, b: str, t: float) -> str:
    a, b = a.lstrip("#"), b.lstrip("#")
    ca = [int(a[i:i + 2], 16) for i in (0, 2, 4)]
    cb = [int(b[i:i + 2], 16) for i in (0, 2, 4)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


class _Placeholder(Processor):
    def __init__(self, text):
        self.text = text

    def apply_transformation(self, ti):
        if ti.lineno == 0 and not ti.document.text:
            return Transformation(list(ti.fragments) + [("class:placeholder", self.text())])
        return Transformation(ti.fragments)


class Choice:
    """A panel above the input: an approval or a picker."""

    def __init__(self, kind, options, on_choose, title="", item_id=None, hint="", selected=0,
                 values=None):
        self.kind, self.options, self.on_choose = kind, options, on_choose
        self.title, self.item_id, self.hint = title, item_id, hint
        self.selected = selected
        self.values = values if values is not None else list(range(len(options)))
        self.top = 0

    def move(self, d):
        if self.options:
            self.selected = (self.selected + d) % len(self.options)


# ---------------------------------------------------------------------- the app

class TUI:
    def __init__(self, cfg: dict, api: Api, workspace: str, look: Look, status: dict, server_cfg: dict,
                 prompt: str | None = None):
        self.cfg, self.api, self.ws = cfg, api, workspace
        self.look, self.r = look, Renderer(look)
        self.engine = (status or {}).get("engine") or {}
        self.version = (status or {}).get("version") or __version__
        self.server_cfg = server_cfg or {}
        self.first_prompt = prompt
        self.mode = self.server_cfg.get("approval") or cfg.get("approval") or "ask"
        self.effort = self.server_cfg.get("effort") or effort_of(
            {"thinking": self.server_cfg.get("thinking", cfg.get("thinking"))})
        if self.effort not in EFFORTS:
            self.effort = "off"
        self.chat = Chat()
        self.printer = Printer(self.chat, self.r, workspace)
        self.sid = None
        self.stream = None
        self.gen = 0
        self.replay_next = False
        self.panel = None
        self.menu_sel = 0
        self.images = {}
        self.flash = ("", "info", 0.0)
        self.ctrl_c_at = 0.0
        self.run_t0 = None
        self._dragon_turn, self._dragon_at, self._dragon_last = None, None, -1e9
        self.job = None              # (label, t0) for slow commands like /commit
        self.loading = False         # a model is loading after /model
        self.dl_repo = None          # a model /model is downloading
        self.downloads = (status or {}).get("downloads") or {}
        self._status_at, self._status_busy, self._was_waiting = 0.0, False, False
        self.memory, self._memory_at = None, 0.0
        self.commit_msg = None       # editing a commit message in the input
        self.branch = git_branch(workspace)
        self.conn = "connected"
        self._out, self._flush_due = [], False
        self._pv_key, self._pv = None, []
        self.stdout = sys.stdout
        self.loop = None
        self.buffer = Buffer(multiline=True, history=self._history(), on_text_changed=self._changed)
        self.app = self._build()

    # -- setup

    def _history(self):
        try:
            config.HOME.mkdir(parents=True, exist_ok=True)
            return FileHistory(str(config.HOME / "prompt_history"))
        except OSError:
            return InMemoryHistory()

    def _style(self):
        p = self.r.p
        return Style.from_dict({
            "rule": p["faint"],
            "prompt": f"bold {p['accent']}",
            "placeholder": p["dim"],
            "toolbar": p["dim"],
            "toolbar.sep": p["faint"],
            "dim": p["dim"],
            "spinner": f"bold {p['accent']}",
            "slash.name": "",
            "slash.desc": p["dim"],
            "slash.sel": f"bold {p['accent']}",
            "slash.seldesc": p["accent"],
            "flash.info": p["dim"],
            "flash.ok": p["ok"],
            "flash.warn": p["warn"],
            "flash.error": p["err"],
            "queue": p["dim"],
            "queue.mark": p["accent"],
        })

    def _build(self):
        kb = self._keys()
        no_panel = Condition(lambda: self.panel is None)
        rows = [
            ConditionalContainer(Window(FormattedTextControl(self._preview), dont_extend_height=True),
                                 Condition(lambda: bool(self.printer.partial()))),
            ConditionalContainer(Window(FormattedTextControl(self._activity), height=Dimension.exact(2)),
                                 Condition(self._show_activity)),
            ConditionalContainer(Window(FormattedTextControl(self._queue), dont_extend_height=True),
                                 Condition(lambda: bool(self.chat.queue))),
            ConditionalContainer(Window(FormattedTextControl(self._panel), dont_extend_height=True),
                                 Condition(lambda: self.panel is not None)),
            ConditionalContainer(Window(char="─", height=1, style="class:rule"), no_panel),
            ConditionalContainer(
                Window(BufferControl(self.buffer, input_processors=[_Placeholder(self._placeholder)]),
                       height=Dimension(min=1, max=12), dont_extend_height=True, wrap_lines=True,
                       get_line_prefix=self._prefix),
                no_panel),
            ConditionalContainer(Window(FormattedTextControl(self._menu), dont_extend_height=True),
                                 Condition(lambda: bool(self._menu_items()))),
            ConditionalContainer(Window(char="─", height=1, style="class:rule"), no_panel),
            Window(FormattedTextControl(self._toolbar), height=1),
        ]
        depth = {"truecolor": ColorDepth.TRUE_COLOR, "256": ColorDepth.DEPTH_8_BIT,
                 "standard": ColorDepth.DEPTH_4_BIT}.get(self.look.color, ColorDepth.DEPTH_1_BIT)
        app = Application(layout=Layout(HSplit(rows), focused_element=self.buffer), key_bindings=kb,
                          style=self._style(), full_screen=False, erase_when_done=True,
                          color_depth=depth, mouse_support=False, include_default_pygments_style=False)
        app.ttimeoutlen = 0.05
        app.timeoutlen = 0.2
        return app

    # -- output to the scrollback

    def _width(self):
        try:
            return self.app.output.get_size().columns
        except Exception:  # noqa: BLE001
            return shutil.get_terminal_size((100, 30)).columns

    def emit(self, text: str):
        if not text:
            return
        self._out.append(text)
        if not self._flush_due and self.loop is not None:
            self._flush_due = True
            self.loop.call_soon(self._flush)
        elif self.loop is None:
            self._flush()

    def _flush(self):
        self._flush_due = False
        text, self._out = "".join(self._out), []
        if not text:
            return
        if self.app.is_running:
            run_in_terminal(functools.partial(self._write, text), in_executor=False)
        else:
            self._write(text)

    def _write(self, text):
        self.stdout.write(text)
        self.stdout.flush()

    def note(self, text, level="info"):
        self.emit(self.r.note(text, level))

    def set_flash(self, text, level="info", secs=2.5):
        self.flash = (text, level, time.monotonic() + secs)
        self.app.invalidate()

    # -- the live area

    def _show_activity(self):
        return self.chat.busy or self.job is not None or self.loading

    def _download_text(self):
        """Downloading Qwen3.5 9B · 45 % · 2.7 GB of 6.0 GB · 12 MB/s · 2 min left"""
        e = self.engine
        if e.get("state") == "downloading":
            name = e.get("label") or model_label(e.get("model") or "")
            return f"Downloading {name} · {models.download_line(e.get('download')) or 'starting…'}"
        d = self.downloads.get(self.dl_repo) if self.dl_repo else None
        if d and d.get("state") == "downloading":
            return f"Downloading {self._name(self.dl_repo)} · {models.download_line(d)}"
        return None

    @staticmethod
    def _name(repo):
        m = models.entry(repo)
        return models.display_name(m) if m else model_label(repo)

    async def _refresh_status(self):
        """Follow the engine while a message waits for the model (it may be downloading)."""
        self._status_busy = True
        try:
            st = await self.call("GET", "/api/status", timeout=5)
            self.engine = st.get("engine") or self.engine
            self.downloads = st.get("downloads") or {}
            self.memory = st.get("memory")
        except ApiError:
            pass
        finally:
            self._status_busy = False

    def _activity(self):
        p = self.r.p
        now = time.monotonic()
        playful = self.playful()
        spin = TWINKLE if playful else SPINNER
        frame = spin[int(now * 7) % len(spin)]
        dragon = ""
        if self.chat.busy:
            label = activity_label(self.chat.run, self.chat.items, self.ws)
            if (self.chat.run or {}).get("phase") == "loading":
                label = self._download_text() or label
            t0 = self.run_t0 or now
            if playful and label in FUN_KINDS:       # "Stargazing…" instead of "Thinking…"
                label = mascot.fun_verb(FUN_KINDS[label], t0, now, night=time.localtime().tm_hour < 5) + "…"
            tail = f" ({elapsed(now - t0)} · esc to interrupt)"
            if playful:
                dragon = self._dragon(t0, now, len(label) + len(tail) + 2)
        elif self.job:
            label, t0 = self.job
            tail = f" ({elapsed(now - t0)})"
        else:
            label = self._download_text()
            tail = " (esc to stop the download)" if label and self.dl_repo else ""
            label = label or "Loading model…"
        if self.conn == "reconnecting":
            label, tail = "Reconnecting to Kopernikus…", ""
        frags = [("class:spinner", frame + " ")]
        pos = (now * 14) % (len(label) + 16) - 8
        for i, ch in enumerate(label):
            glow = max(0.0, 1.0 - abs(i - pos) / 4.0)
            frags.append((f"bold fg:{_mix(p['accent'], p['light'] if self.look.dark else '#c7b6ff', glow)}", ch))
        frags.append(("class:dim", tail))
        if dragon:
            frags.append(("", dragon))
        frags.append(("", "\n"))
        return frags

    def playful(self) -> bool:
        return self.server_cfg.get("playful", self.cfg.get("playful", True)) is not False

    def _dragon(self, t0: float, now: float, used: int) -> str:
        """Now and then, in a long turn, Kopernikus's dragon flies along the status line,
        breathing a little fire: one roll per turn after 40 s, at most every 8 minutes."""
        if self._dragon_turn != t0:
            self._dragon_turn, self._dragon_at = t0, None
            if random.random() < 0.3 and t0 - self._dragon_last > 480:
                self._dragon_at = t0 + 40 + random.random() * 40
                self._dragon_last = self._dragon_at
        at = self._dragon_at
        travel = min(30, self._width() - used - 6)
        if at is None or not at <= now < at + 4.0 or travel < 8:
            return ""
        x = int((now - at) / 4.0 * travel)
        return "  " + " " * (travel - x) + ("🔥" if 1.4 < now - at < 2.4 else "  ") + "🐉"

    def _preview(self):
        part = self.printer.partial()
        if not part:
            return []
        text, first = part
        key = (text, first, self._width())
        if key != self._pv_key:
            self.look.width = self._width()
            lines = self.r.markdown(text, first).rstrip("\n").split("\n")
            self._pv_key, self._pv = key, ANSI("\n".join(lines[-14:]) + "\n")
        return self._pv

    def _queue(self):
        w = self._width()
        out = []
        q = self.chat.queue
        for x in q[:3]:
            first = (x.get("text") or "").strip().splitlines() or [""]
            mark = "↳ sending now: " if x.get("steer") else "⧗ queued: "
            out += [("class:queue.mark", "  " + mark), ("class:queue", clip(first[0], w - 22) + "\n")]
        if len(q) > 3:
            out.append(("class:queue", f"  … +{len(q) - 3} more\n"))
        return out

    def _panel(self):
        c = self.panel
        if c is None:
            return []
        self.look.width = self._width()
        if c.kind == "approval":
            item = self.chat.index.get(c.item_id)
            if not item:
                return []
            rows = max(4, shutil.get_terminal_size((100, 30)).lines - 16)
            return ANSI(self.r.approval(item, self.ws, c.selected, max_lines=min(14, rows)))
        rows = 10
        if c.selected < c.top:
            c.top = c.selected
        elif c.selected >= c.top + rows:
            c.top = c.selected - rows + 1
        return ANSI(self.r.picker(c.title, c.options, c.selected, c.hint, top=c.top, rows=rows))

    def _prefix(self, lineno, wrap_count):
        if lineno == 0 and wrap_count == 0:
            return [("class:prompt", "✎ " if self.commit_msg is not None else "› ")]
        return [("", "  ")]

    def _placeholder(self):
        if self.commit_msg is not None:
            return ""
        if self.chat.busy:
            return "Type to queue a message · alt+enter sends it now"
        return 'Ask Kopernikus to change, fix or explain something · "/" for commands'

    def _menu_items(self):
        if self.panel is not None or self.commit_msg is not None:
            return []
        text = self.buffer.text
        if not text.startswith("/") or "\n" in text:
            return []
        if " " in text:
            cmd, _, arg = text.partition(" ")
            cmd = ALIASES.get(cmd, cmd)
            return [(f"{cmd} {v}", d) for v, d in ARGS.get(cmd, []) if v.startswith(arg.strip().lower())]
        return [(c, d) for c, d in COMMANDS if c.startswith(text)]

    def _menu(self):
        items = self._menu_items()
        if not items:
            return []
        sel = min(self.menu_sel, len(items) - 1)
        nw = max(len(c) for c, _ in items) + 3
        out = []
        for i, (c, d) in enumerate(items[:9]):
            on = i == sel
            out += [("class:slash.sel" if on else "class:slash.name", ("❯ " if on else "  ") + c.ljust(nw)),
                    ("class:slash.seldesc" if on else "class:slash.desc", d + "\n")]
        return out

    def _toolbar(self):
        w = self._width()
        e = self.engine
        sep = ("class:toolbar.sep", " · ")
        parts = [e.get("label") or model_label(e.get("model") or self.cfg.get("model", ""))]
        if e.get("state") == "downloading" and (e.get("download") or {}).get("total"):
            parts[0] += f" · {int(e['download'].get('pct') or 0)} %"
        if self.effort != "off" and e.get("thinking") is not False:
            parts[0] += f" · {self.effort} effort"
        parts.append(mode_label(self.mode))
        folder = tilde(self.ws) + (f" ({self.branch})" if self.branch else "")
        meta = self.chat.session or {}
        limit = self.server_cfg.get("max_context") or self.cfg.get("max_context") or 65536
        pct = int(round(100 * (meta.get("context_tokens") or 0) / limit))
        tail = f"{pct}% context"
        m = self.memory
        if m and m.get("total_gb"):
            gb = lambda v: f"{round(v, 1):g}"
            tail = f"RAM {gb(m['used_gb'])}/{gb(m['total_gb'])} GB · {tail}"
        text, level, until = self.flash
        if text and time.monotonic() < until:
            hints = [text, clip(text, 40)]
            style = f"class:flash.{level}"
        else:
            style = "class:toolbar"
            if self.panel is not None and self.panel.kind == "approval":
                hints = ["↑↓ choose · enter confirm · esc decline", "esc decline"]
            elif self.panel is not None:
                hints = ["↑↓ choose · enter select · esc cancel", "esc cancel"]
            elif self.commit_msg is not None:
                hints = ["enter commit · esc cancel", "esc cancel"]
            elif self.chat.busy:
                hints = ["enter queue · alt+enter send now · esc interrupt", "alt+enter send now"]
            else:
                hints = ["/ commands · shift+tab mode", "/ commands"]
        short_folder = Path(self.ws).name + (f" ({self.branch})" if self.branch else "")
        for hint, folder_txt in ((hints[0], folder), (hints[0], short_folder), (hints[0], None),
                                 (hints[1], short_folder), (hints[1], None), (None, None)):
            items = parts + ([folder_txt] if folder_txt else []) + [tail]
            left = []
            for i, t in enumerate(items):
                if i:
                    left.append(sep)
                left.append(("class:toolbar", t))
            llen = 2 + sum(len(t) for _, t in left)
            if hint is None:
                return [("", "  ")] + left
            if llen + len(hint) + 5 <= w:
                return [("", "  ")] + left + [("", " " * (w - llen - len(hint) - 2)), (style, hint)]
        return []

    # -- keys

    def _keys(self):
        kb = KeyBindings()
        panel = Condition(lambda: self.panel is not None)
        inp = Condition(lambda: self.panel is None)
        menu = Condition(lambda: bool(self._menu_items()))
        empty = Condition(lambda: not self.buffer.text)

        @kb.add("enter", filter=inp)
        def _(e):
            items = self._menu_items()
            if items:
                pick = items[min(self.menu_sel, len(items) - 1)][0]
                self.buffer.document = Document(pick, len(pick))
            self._submit(steer=False)

        @kb.add("escape", "enter", filter=inp)
        def _(e):
            if self.chat.busy and self.buffer.text.strip() and self.commit_msg is None:
                self._submit(steer=True)
            else:
                self.buffer.insert_text("\n")

        @kb.add("c-j", filter=inp)
        def _(e):
            self.buffer.insert_text("\n")

        @kb.add("tab", filter=inp & menu)
        def _(e):
            items = self._menu_items()
            pick = items[min(self.menu_sel, len(items) - 1)][0]
            add = " " if pick in ARGS else ""
            self.buffer.document = Document(pick + add, len(pick + add))

        @kb.add("up", filter=inp & menu)
        def _(e):
            self.menu_sel = (self.menu_sel - 1) % len(self._menu_items())

        @kb.add("down", filter=inp & menu)
        def _(e):
            self.menu_sel = (self.menu_sel + 1) % len(self._menu_items())

        @kb.add("escape", filter=inp)
        def _(e):
            if self.commit_msg is not None:
                self.commit_msg = None
                self.buffer.reset()
                self.set_flash("Commit cancelled")
            elif self._menu_items():
                self.buffer.reset()
            elif self.chat.busy:
                self._interrupt()
            elif self.dl_repo:
                self._task(self.call("POST", "/api/models/cancel", {"model": self.dl_repo}))
                self.set_flash("Stopping the download…", "warn", 1.5)

        @kb.add("c-c")
        def _(e):
            if self.panel is not None:
                self._cancel_panel()
                return
            if self.buffer.text:
                self.buffer.reset()
                self.commit_msg = None
                return
            now = time.monotonic()
            if now - self.ctrl_c_at < 1.5:
                self.app.exit()
                return
            self.ctrl_c_at = now
            self.set_flash("Press Ctrl+C again to exit", "warn", 1.5)

        @kb.add("c-d", filter=inp & empty)
        def _(e):
            self.app.exit()

        @kb.add("s-tab", filter=inp)
        def _(e):
            nxt = MODE_CYCLE[(MODE_CYCLE.index(self.mode) + 1) % 3] if self.mode in MODE_CYCLE else "ask"
            self._task(self._set_mode(nxt, quiet=True))

        @kb.add("c-v", filter=inp)
        def _(e):
            self._task(self._paste_image())

        @kb.add(Keys.BracketedPaste, filter=inp)
        def _(e):
            data = e.data.replace("\r\n", "\n").replace("\r", "\n")
            got = dropped_files(data)
            if got:
                self._task(self._attach_files(got))
            else:
                self.buffer.insert_text(data)

        # panel keys
        @kb.add("up", filter=panel)
        @kb.add("k", filter=panel)
        def _(e):
            self.panel.move(-1)

        @kb.add("down", filter=panel)
        @kb.add("j", filter=panel)
        @kb.add("tab", filter=panel)
        def _(e):
            self.panel.move(1)

        @kb.add("enter", filter=panel)
        def _(e):
            self._choose(self.panel.selected)

        for n in range(1, 10):
            @kb.add(str(n), filter=panel)
            def _(e, n=n):
                if n <= len(self.panel.options):
                    self._choose(n - 1)

        @kb.add("y", filter=panel)
        def _(e):
            if self.panel.kind == "approval":
                self._choose(0)

        @kb.add("n", filter=panel)
        def _(e):
            if self.panel.kind == "approval":
                self._choose(len(self.panel.options) - 1)

        @kb.add("escape", filter=panel)
        def _(e):
            self._cancel_panel()

        @kb.add(Keys.Any, filter=panel)
        @kb.add(Keys.BracketedPaste, filter=panel)
        def _(e):
            pass

        return kb

    def _changed(self, _buf):
        self.menu_sel = 0
        # drop images whose placeholder was deleted
        if self.images:
            self.images = {k: v for k, v in self.images.items() if k in self.buffer.text}

    def _task(self, coro):
        return self.app.create_background_task(self._guard(coro))

    async def _guard(self, coro):
        try:
            await coro
        except ApiError as e:
            self.note(str(e), "error")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - shown, never crashes the UI
            self.note(f"{type(e).__name__}: {e}", "error")

    async def call(self, method, path, body=None, timeout=None):
        fn = functools.partial(self.api.request, method, path, body, timeout)
        return await asyncio.get_running_loop().run_in_executor(None, fn)

    # -- sessions

    def attach(self, sid: str, replay=False):
        if self.stream:
            self.stream.close()
        self.gen += 1
        gen = self.gen
        self.sid = sid
        self.chat = Chat()
        self.printer = Printer(self.chat, self.r, self.ws)
        self.replay_next = replay
        self.run_t0 = None
        loop = self.loop
        self.stream = EventStream(
            self.api, sid,
            lambda ev: loop.call_soon_threadsafe(self._event, gen, ev),
            lambda st: loop.call_soon_threadsafe(self._conn_state, gen, st)).start()

    async def ensure_session(self):
        if self.sid:
            return self.sid
        meta = await self.call("POST", "/api/sessions", {"workspace": self.ws})
        self.attach(meta["id"])
        s = meta.get("settings") or {}
        want = {}
        if s.get("approval") != self.mode:
            want["approval"] = self.mode
        if effort_of(s) != self.effort:
            want["effort"] = self.effort
        if want:
            await self.call("PATCH", f"/api/sessions/{self.sid}", {"settings": want})
        return self.sid

    def _conn_state(self, gen, state):
        if gen != self.gen:
            return
        if state == "gone":
            self.note("This chat no longer exists on the server. Starting a new one.", "warn")
            self.sid, self.stream = None, None
            self.chat = Chat()
            self.printer = Printer(self.chat, self.r, self.ws)
        self.conn = state
        self.app.invalidate()

    def _event(self, gen, ev):
        if gen != self.gen:
            return
        self.look.width = self._width()
        kind = self.chat.apply(ev)
        if kind == "sync" and self.replay_next:
            self.replay_next = False
            self.emit(self.printer.replay())
        else:
            self.emit(self.printer.after())
        if self.chat.busy and self.run_t0 is None:
            self.run_t0 = time.monotonic()
        elif not self.chat.busy and self.run_t0 is not None:
            self.run_t0 = None
            self.branch = git_branch(self.ws)
            if self.flash[0] == "Interrupting…":
                self.flash = ("", "info", 0.0)
        if kind in ("sync", "session") and self.chat.session:
            s = self.chat.session.get("settings") or {}
            self.mode = s.get("approval") or self.mode
            self.effort = effort_of(s) if ("effort" in s or "thinking" in s) else self.effort
        self._sync_approval()
        self.app.invalidate()

    def _sync_approval(self):
        item = self.chat.approval()
        cur = self.panel
        if item:
            if cur is None or cur.kind != "approval" or cur.item_id != item["id"]:
                self.panel = Choice("approval", approval_options(item), self._decide, item_id=item["id"],
                                    values=approval_decisions(item))
                self._bell()
        elif cur is not None and cur.kind == "approval":
            self.panel = None

    def _bell(self):
        if not self.app.is_running:
            return
        try:
            self.app.output.bell()
        except Exception:  # noqa: BLE001
            pass

    # -- panels

    def _choose(self, index):
        c = self.panel
        if c is None:
            return
        self.panel = None
        self._task(c.on_choose(c.values[index] if index is not None else None, c))

    def _cancel_panel(self):
        c = self.panel
        if c is None:
            return
        if c.kind == "approval":
            self._choose(len(c.options) - 1)
        else:
            self.panel = None

    async def _decide(self, decision, c):
        await self.call("POST", f"/api/sessions/{self.sid}/approve", {"item_id": c.item_id, "decision": decision})

    # -- input

    def _submit(self, steer=False):
        text = self.buffer.text
        if self.commit_msg is not None:
            msg = text.strip()
            self.commit_msg = None
            self.buffer.reset()
            if msg:
                self._task(self._commit_now(msg))
            return
        if not text.strip():
            return
        stripped = text.strip()
        if stripped.lower() in EXIT_WORDS:
            self.buffer.reset()
            self._task(self.command("/quit"))
            return
        self.buffer.reset(append_to_history=True)
        if stripped.startswith("/") and "\n" not in stripped and not stripped.startswith("//"):
            self._task(self.command(stripped))
            return
        images = [aid for tag, aid in self.images.items() if tag in text]
        self.images = {}
        self._task(self.send(text, steer, images))

    async def send(self, text, steer=False, attachments=None):
        await self.ensure_session()
        mode = "steer" if steer and self.chat.busy else ("queue" if self.chat.busy else "auto")
        body = {"text": text, "mode": mode}
        if attachments:
            body["attachments"] = attachments
        await self.call("POST", f"/api/sessions/{self.sid}/messages", body)

    def _interrupt(self):
        if self.sid:
            self._task(self.call("POST", f"/api/sessions/{self.sid}/stop"))
            self.set_flash("Interrupting…", "warn", 1.5)

    async def _paste_image(self):
        got = await asyncio.get_running_loop().run_in_executor(None, clipboard_image)
        if not got:
            self.set_flash("No image on the clipboard", "warn")
            return
        await self.attach_image(*got)

    async def _attach_file(self, path: Path):
        await self._attach_files([path])

    async def _attach_files(self, paths):
        """Dropped files: images and files outside the project are attached; files inside
        the project are mentioned by path (the model reads them itself)."""
        import mimetypes
        root = Path(self.ws).expanduser().resolve()
        for path in paths:
            try:
                rel = path.resolve().relative_to(root)
            except (OSError, ValueError):
                rel = None
            if rel is not None and path.suffix.lower() not in IMAGE_TYPES:
                self.buffer.insert_text(f"`{rel.as_posix()}` ")
                continue
            data = await asyncio.get_running_loop().run_in_executor(None, path.read_bytes)
            mime = IMAGE_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or ""
            await self.attach_image(data, path.name, mime)

    async def attach_image(self, data: bytes, name: str, mime: str):
        """Upload an image or a file for the next message (a tag in the input marks it)."""
        await self.ensure_session()
        image = mime in IMAGE_TYPES.values()
        n = sum(1 for t in self.images if t.startswith("[Image" if image else "[File")) + 1
        try:
            res = await asyncio.get_running_loop().run_in_executor(
                None, self.api.upload, self.sid, data, name, mime or "application/octet-stream")
        except ApiError as e:
            if e.status in (404, 405):
                self.note("This Kopernikus service cannot take attachments yet. Update it with: kop update", "warn")
            else:
                self.note(f"Could not attach {name}: {e}", "error")
            return
        tag = f"[Image #{n}]" if res.get("kind", "image") == "image" else f"[File #{n}: {name}]"
        self.images[tag] = res.get("id")
        self.buffer.insert_text(tag + " ")
        size = f"{max(1, len(data) // 1024)} KB" if len(data) < 1_000_000 else f"{len(data) / 1e6:.1f} MB"
        self.set_flash(f"Attached {name} ({size})", "ok")

    # -- commands

    async def command(self, line):
        cmd, _, arg = line.partition(" ")
        cmd = ALIASES.get(cmd.lower(), cmd.lower())
        arg = arg.strip()
        handler = {
            "/help": self.c_help, "/new": self.c_new, "/resume": self.c_resume, "/rename": self.c_rename,
            "/model": self.c_model,
            "/effort": self.c_effort, "/mode": self.c_mode, "/compact": self.c_compact,
            "/diff": self.c_diff, "/commit": self.c_commit, "/status": self.c_status,
            "/web": self.c_web, "/quit": self.c_quit,
        }.get(cmd)
        if handler is None and cmd in SECRETS and self.playful():   # not listed anywhere
            self.emit(self.r.fun(cmd[1:]) or self.r.note("Your terminal cannot show pixels.", "info"))
            return
        if handler is None:
            matches = [c for c, _ in COMMANDS if c.startswith(cmd)]
            hint = f" Did you mean {matches[0]}?" if matches else " /help lists them."
            self.note(f"Unknown command {cmd}.{hint}", "warn")
            return
        await handler(arg)

    async def c_help(self, arg):
        self.emit(self.r.help(COMMANDS, KEYS))

    async def c_quit(self, arg):
        self.app.exit()

    async def c_new(self, arg):
        if self.chat.busy:
            self.note("Kopernikus is still working in this chat. Press esc first.", "warn")
            return
        if self.stream:
            self.stream.close()
        self.gen += 1
        self.sid, self.stream = None, None
        self.chat = Chat()
        self.printer = Printer(self.chat, self.r, self.ws)
        self.emit(self.r.separator("New chat"))

    async def c_rename(self, arg):
        title = " ".join(arg.split()).strip("\"'“”")
        if not self.sid:
            self.note("The chat starts with your first message; rename it after that.", "info")
            return
        if not title:
            self.note("Type the new name after the command: /rename Fix the login test", "info")
            return
        meta = await self.call("PATCH", f"/api/sessions/{self.sid}", {"title": title})
        self.chat.session = {**(self.chat.session or {}), **(meta or {})}
        self.note(f"Renamed the chat to “{(meta or {}).get('title') or title}”.", "info")

    async def c_resume(self, arg):
        sessions = await self.call("GET", f"/api/sessions?workspace={_q(self.ws)}&kind=chat")
        items = [s for s in sessions.get("sessions", []) if s["id"] != self.sid]
        items = [s for s in items if s.get("updated") and (s.get("context_tokens") or s.get("title") != "New chat")]
        if not items:
            self.note("No earlier chats in this folder.", "info")
            return
        opts = [(s.get("title") or "Untitled", f"{ago(s.get('updated'))} · {fmt_tokens(s.get('context_tokens'))} tokens", False)
                for s in items]

        async def pick(value, c):
            if value is None:
                return
            s = items[value]
            self.emit(self.r.separator(f"Resumed · {clip(s.get('title') or '', 50)}"))
            self.attach(s["id"], replay=True)

        self.panel = Choice("pick", opts, pick, title="Resume a chat", hint="↑↓ choose · enter open · esc cancel")
        self.app.invalidate()

    async def c_model(self, arg):
        data = await self.call("GET", "/api/models", timeout=30)
        local = data.get("models") or []
        downloads = data.get("downloads") or {}
        current = data.get("current") or self.engine.get("model")
        installed = {m["id"] for m in local}
        if arg:
            hit = [m for m in local if arg.lower() in m["id"].lower()]
            if len(hit) == 1:
                await self._use_model(hit[0]["id"])
                return
            try:
                repo = models.resolve(arg, data.get("memory_gb"))
            except ValueError as e:
                self.note(str(e), "warn")
                return
            if repo in installed:
                await self._use_model(repo)
                return
            self._confirm_download(repo, data)
            return
        order = {"fits": 0, "unknown": 0, "tight": 1, "too_big": 2}
        offered = sorted((m for m in data.get("catalog") or [] if m["id"] not in installed),
                         key=lambda m: order.get(m.get("fit"), 0))     # stable: the catalog order within
        rows = [m["id"] for m in local] + [m["id"] for m in offered]
        cat = {m["id"]: m for m in data.get("catalog") or []}
        opts = []
        for repo in rows:
            m = cat.get(repo)
            if repo in installed:
                info = next(x for x in local if x["id"] == repo)
                bits = [f"{info.get('size_gb', '?')} GB"]
                if info.get("bits"):
                    bits.append(f"{info['bits']}-bit")
                if info.get("thinking"):
                    bits.append("thinks")
                if info.get("vision"):
                    bits.append("images")
                opts.append((self._name(repo), " · ".join(bits), repo == current))
                continue
            d = downloads.get(repo) or {}
            if d.get("state") == "downloading":
                detail = "downloading · " + models.download_line(d)
            else:
                detail = ("continue the download" if m.get("partial") else "download") + f" {m['size_gb']:.1f} GB"
                if m.get("fit") in ("tight", "too_big") and models.fit_text(m):
                    detail += " · " + models.fit_text(m)
                elif m.get("speed"):
                    detail += " · " + models.SPEEDS[m["speed"]].lower() + " here"
                if m.get("tools") == "basic":
                    detail += " · weaker with tools"
                if m.get("update"):
                    detail += " · needs kop update"
                if m.get("new"):
                    detail += " · new"
                if m.get("uncensored"):
                    detail += " · uncensored"
                if m.get("maker"):
                    detail = f"{m['maker']} · {detail}"
            opts.append((self._name(repo), detail, False))
        sel = rows.index(current) if current in rows else 0

        async def pick(value, c):
            if value is None or rows[value] == current:
                return
            await self._use_model(rows[value])

        self.panel = Choice("pick", opts, pick, title="Choose a model", selected=sel,
                            hint="↑↓ choose · enter use (downloads it first if needed) · esc cancel")
        self.app.invalidate()

    def _confirm_download(self, repo, data):
        m = models.entry(repo)
        size = f"{m['size_gb']:.1f} GB" if m else "its size is shown once it starts"
        detail = f"{size}, then Kopernikus switches to it"
        seen = next((x for x in data.get("catalog") or [] if x["id"] == repo), None)
        if m and (seen.get("fit") if seen else models.fit(m["size_gb"], data.get("memory_gb") or 0)) \
                not in ("fits", "unknown", None):
            detail += f" · needs about {models.need_gb(m['size_gb'])} GB of memory"

        async def pick(value, c):
            if value == 0:
                await self._use_model(repo)

        self.panel = Choice("pick", [("Download", detail, False), ("Cancel", "", False)], pick,
                            title=f"{self._name(repo)} is not downloaded yet",
                            hint="enter choose · esc cancel")
        self.app.invalidate()

    async def _use_model(self, repo):
        """Switch models; one that is not downloaded is downloaded first (esc stops it)."""
        r = await self.call("POST", "/api/models/load", {"model": repo})
        name = self._name(repo)
        if r.get("downloading"):
            self.dl_repo = repo
            self.downloads = dict(self.downloads, **{repo: r.get("download") or {}})
            self.note(f"Downloading {name}. Kopernikus switches to it when it is done; "
                      "you can keep working meanwhile.", "info")
        else:
            self.engine = dict(self.engine, model=repo, label=name, state="loading")
        self.loading = True
        self.app.invalidate()
        ok = False
        try:
            loads = 0
            while loads < 1200:
                await asyncio.sleep(0.5)
                try:
                    st = await self.call("GET", "/api/status", timeout=10)
                except ApiError:
                    continue
                self.downloads = st.get("downloads") or {}
                if self.dl_repo:
                    d = self.downloads.get(repo) or {}
                    if d.get("state") == "downloading":
                        continue
                    if d.get("state") != "done":
                        if d.get("state") == "cancelled":
                            self.note(f"Stopped downloading {name}. /model {repo} continues where it stopped.", "warn")
                        else:
                            self.note(f"Could not download {name}: {d.get('error') or 'the download stopped'}", "error")
                        return
                    self.dl_repo = None
                loads += 1
                e = st.get("engine") or {}
                if e.get("model") == repo or loads > 20:
                    self.engine = e
                if e.get("model") == repo and e.get("state") in ("ready", "error"):
                    ok = e.get("state") == "ready"
                    break
        finally:
            self.loading = False
            self.dl_repo = None
        if ok:
            self.note(f"{name} is ready", "ok")
        elif self.engine.get("state") == "error":
            self.note(f"Could not load {name}: {self.engine.get('error')}", "error")

    async def c_effort(self, arg):
        if arg:
            e = arg.lower()
            if e not in EFFORTS:
                self.note("Effort is one of: off, low, medium, high", "warn")
                return
            await self._set_effort(e)
            return
        opts = [(EFFORT_INFO[e][0], EFFORT_INFO[e][1], e == self.effort) for e in EFFORTS]

        async def pick(value, c):
            if value is not None:
                await self._set_effort(EFFORTS[value])

        self.panel = Choice("pick", opts, pick, title="Reasoning effort", selected=EFFORTS.index(self.effort),
                            hint="↑↓ choose · enter select · esc cancel")
        self.app.invalidate()

    async def _set_effort(self, e):
        self.effort = e
        if self.sid:
            await self.call("PATCH", f"/api/sessions/{self.sid}", {"settings": {"effort": e}})
        if self.engine.get("thinking") is False and e != "off":
            self.note(f"{model_label(self.engine.get('model', ''))} does not think; effort has no effect.", "info")
        self.set_flash(f"Effort: {EFFORT_INFO[e][0]}", "ok")

    async def c_mode(self, arg):
        if arg:
            m = parse_mode(arg)
            if not m:
                self.note("Mode is one of: read, auto, full", "warn")
                return
            await self._set_mode(m)
            return
        keys = ["ask", "edits", "all"]
        opts = [(MODES[k][0], MODES[k][1], k == self.mode) for k in keys]

        async def pick(value, c):
            if value is not None:
                await self._set_mode(keys[value])

        self.panel = Choice("pick", opts, pick, title="Mode", selected=keys.index(self.mode) if self.mode in keys else 0,
                            hint="↑↓ choose · enter select · esc cancel")
        self.app.invalidate()

    async def _set_mode(self, m, quiet=False):
        self.mode = m
        self.app.invalidate()
        if self.sid:
            await self.call("PATCH", f"/api/sessions/{self.sid}", {"settings": {"approval": m}})
        self.set_flash(f"{mode_label(m)} · {MODES[m][1]}", "ok", 3)

    async def c_compact(self, arg):
        if not self.sid:
            self.note("Nothing to compact yet.", "info")
            return
        try:
            await self.call("POST", f"/api/sessions/{self.sid}/compact")
        except ApiError as e:
            if e.status not in (400, 409):     # 400: too little context yet, 409: still working
                raise
            msg = str(e).strip()
            self.note(msg if msg.endswith((".", "!", "?")) else msg + ".", "info" if e.status == 400 else "warn")

    async def c_status(self, arg):
        st = await self.call("GET", "/api/status")
        self.engine = st.get("engine") or self.engine
        e = self.engine
        state = {"idle": "not loaded", "loading": "loading…", "ready": "ready", "error": "error"}.get(e.get("state"), e.get("state"))
        mem = f" · {e['memory_gb']} GB" if e.get("memory_gb") else ""
        meta = self.chat.session or {}
        limit = self.server_cfg.get("max_context") or self.cfg.get("max_context") or 65536
        used = meta.get("context_tokens") or 0
        rows = [("Kopernikus", f"{st.get('version', '?')} at {self.api.url}"),
                ("Model", f"{model_label(e.get('model', ''))} ({state}{mem})"),
                ("Mode", f"{mode_label(self.mode)} · {MODES.get(self.mode, ('', ''))[1]}"),
                ("Effort", EFFORT_INFO.get(self.effort, ("Off",))[0] + ("" if e.get("thinking") is not False else " (this model does not think)")),
                ("Folder", tilde(self.ws) + (f" ({self.branch})" if self.branch else "")),
                ("Chat", f"{meta.get('title', 'not started yet')}" + (f" · {self.sid}" if self.sid else "")),
                ("Context", f"{fmt_tokens(used)} of {fmt_tokens(limit)} tokens ({int(100 * used / limit)}%)")]
        if e.get("error"):
            rows.append(("Error", e["error"]))
        self.emit(self.r.table(rows, "Status"))

    async def _root(self):
        await self.ensure_session()
        return (self.chat.session or {}).get("workspace") or self.ws

    async def c_diff(self, arg):
        root = await self._root()
        st = await self.call("GET", f"/api/git?root={_q(root)}")
        counts = {}
        if st.get("repo") and st.get("files"):
            try:
                d = await self.call("GET", f"/api/git/diff?root={_q(root)}")
                counts = diff_counts(d.get("diff") or "")
            except ApiError:
                pass
        self.emit(self.r.git_summary(st, counts))

    async def c_commit(self, arg):
        root = await self._root()
        st = await self.call("GET", f"/api/git?root={_q(root)}")
        if not st.get("repo"):
            self.note("This folder is not a git repository.", "info")
            return
        if not st.get("files"):
            self.note("Nothing to commit, working tree clean.", "info")
            return
        if arg:
            await self._confirm_commit(arg, root, len(st["files"]))
            return
        self.job = ("Writing a commit message…", time.monotonic())
        try:
            res = await self.call("POST", "/api/git/suggest", {"root": root}, timeout=180)
        finally:
            self.job = None
        await self._confirm_commit(res.get("message", ""), root, len(st["files"]))

    async def _confirm_commit(self, msg, root, nfiles):
        self.emit(self.r.table([("Message", msg.splitlines()[0] if msg else "")] +
                               ([("", ln) for ln in msg.splitlines()[1:] if ln.strip()][:6]),
                               f"Commit {nfiles} changed file{'s' if nfiles != 1 else ''}"))
        opts = [("Commit", "", False), ("Edit the message", "", False), ("Cancel", "esc", False)]

        async def pick(value, c):
            if value == 0:
                await self._commit_now(msg, root)
            elif value == 1:
                self.commit_msg = msg
                self.buffer.document = Document(msg, len(msg))
                self.app.invalidate()

        self.panel = Choice("pick", opts, pick, title="Commit with this message?",
                            hint="enter select · esc cancel")
        self.app.invalidate()

    async def _commit_now(self, msg, root=None):
        root = root or await self._root()
        res = await self.call("POST", "/api/git/commit", {"root": root, "message": msg}, timeout=90)
        self.emit(self.r.note(f"Committed {res.get('hash', '')} {res.get('subject', '')}", "ok"))
        self.branch = git_branch(self.ws)

    async def c_web(self, arg):
        url = self.api.url + "/" + (f"#s={self.sid}" if self.sid else "")
        if open_url(url):
            self.set_flash("Opened in the browser", "ok")
        else:
            self.note(f"Open {url} in your browser", "info")

    # -- running

    async def _ticker(self):
        while True:
            waiting = self.chat.busy and (self.chat.run or {}).get("phase") == "loading"
            # While a message waits for the model, and once more when it got it.
            if (waiting or self._was_waiting) and not self._status_busy and \
                    (time.monotonic() - self._status_at > 0.8 or not waiting):
                self._status_at = time.monotonic()
                self._was_waiting = waiting
                self.app.create_background_task(self._refresh_status())
            elif not self._status_busy and time.monotonic() - self._memory_at > 3:
                # The memory meter (when it is on in the settings) follows every few seconds.
                self._memory_at = self._status_at = time.monotonic()
                self.app.create_background_task(self._refresh_status())
            live = self._show_activity() or self.printer.partial() is not None or time.monotonic() < self.flash[2] + 0.2
            self.app.invalidate()
            await asyncio.sleep(0.1 if live else 0.5)

    async def run(self):
        self.loop = asyncio.get_running_loop()
        self.loop.run_in_executor(None, self._warm)
        if self.first_prompt:
            self._task(self.send(self.first_prompt))
        ticker = asyncio.ensure_future(self._ticker())
        try:
            with patch_stdout(raw=True):
                await self.app.run_async()
        finally:
            ticker.cancel()
            if self.stream:
                self.stream.close()
        rest = "".join(self._out)
        self._out = []
        if rest:
            self._write(rest)

    def _warm(self):
        try:
            self.api.request("POST", "/api/warm", {}, timeout=10)
        except ApiError:
            pass


def _q(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")


def run(cfg: dict, prompt: str | None = None, workspace: str | None = None) -> int:
    """Start the interactive UI. Returns an exit code."""
    from .cli import ensure_service
    from .tui_client import base_url
    ws = os.path.realpath(workspace or os.getcwd())
    url = base_url(cfg)
    api = Api(url)
    look = detect_look()
    r = Renderer(look)
    status = ensure_service(cfg, api, quiet=False)
    if status is None:
        return 1
    try:
        server_cfg = api.get("/api/config")
    except ApiError:
        server_cfg = {}
    engine = status.get("engine") or {}
    tui = TUI(cfg, api, ws, look, status, server_cfg, prompt=prompt)
    sys.stdout.write(r.header(status.get("version", __version__), engine.get("model") or cfg.get("model", ""),
                              tui.mode, ws, tui.branch, day=mascot.fun_day() if tui.playful() else None))
    if engine.get("state") == "error" and engine.get("error"):
        sys.stdout.write(r.note(f"The model could not be loaded: {engine['error']}", "error"))
    elif engine.get("local") is False and engine.get("state") == "idle":
        m = models.entry(engine.get("model") or "")
        size = f" ({m['size_gb']:.1f} GB)" if m else ""
        sys.stdout.write(r.note(f"{TUI._name(engine.get('model') or '')} is not downloaded yet{size}. "
                                "Your first message downloads it; /model shows other models.", "info"))
    sys.stdout.flush()
    try:
        asyncio.run(tui.run())
    except KeyboardInterrupt:
        pass
    if tui.sid and tui.chat.items:
        sys.stdout.write(r.note("Chat saved. Continue it with /resume next time, or in the browser with kop web.", "info"))
        sys.stdout.flush()
    return 0
