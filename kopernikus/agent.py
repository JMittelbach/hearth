"""Sessions, the agent loop, and the event stream the UI listens to.

A session keeps two parallel histories:
  messages  exactly what the model sees (raw outputs, so prompts stay cache-friendly)
  items     what the UI shows (user message, assistant message, tool call, notice,
            compaction)
Every change to items is also published as an event on the session's channel.

Sessions are chats (kind "chat") or agent runs (kind "agent"). Messages sent while a
session is working wait in its queue. "Send now" (steering) ends the current step (the
model's reply, a command, an approval wait) and delivers the message next, without
stopping the run; otherwise the queue is sent one by one after the run finishes.
"""
import hashlib
import json
import logging
import re
import platform
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import compaction, config, files, gitops, platform_util, policy, store
from .agents import AgentStore, is_due
from .engine import BACKGROUND, Cancelled, ContextFull, NeedsCompaction
from . import dialects
from .tools import EDITS, READ_ONLY, TOOLS, ToolResult, Workspace, preview_edit, run_tool

log = logging.getLogger("kopernikus.agent")
NEW_TITLE = "New chat"
COMPACT_TARGET = 0.35      # after compaction, the prompt should fill at most this share
KEEP_RECENT = 0.12         # most recent tool output kept verbatim, as a share of the window
FIT_AFTER = 0.7            # unread tool output is trimmed if the prompt would still exceed this

IDLE_COMPACT_AT = 0.5      # after a run, a chat above this share is tidied up in the background
TITLE_PROMPT = """Request:
{request}

Answer:
{answer}

Give this chat a short title: 2 to 6 words that name what the user wanted, starting with a verb or a noun (for example "Add a dark mode toggle" or "Parser error handling"). Write the title in the same language as the request. Reply with the title only, without quotes or a full stop."""
IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
MAX_IMAGE_BYTES = 20_000_000
MAX_FILE_BYTES = 50_000_000
MAX_IMAGES = 4             # per message
MAX_ATTACHMENTS = 10       # images and files per message

# A small model sometimes asks for the same tool call again and again. The third time a
# call would return what it returned twice already, it is skipped with this note; after
# a few skips the turn ends.
REPEAT_NOTE = ("Skipped: you already made this exact call twice and got the same result "
               "both times. Do not repeat it. Use the result you have, or try something "
               "different.")
MAX_REPEATS = 3

# The system prompt is the same for every chat, so the engine processes it once and
# shares it (see engine.py). Everything specific to a chat goes into the first message.
SYSTEM_PROMPT = """You are Kopernikus, a coding agent that runs entirely on the user's own computer. You help with software tasks in the user's workspace folder: understanding code, fixing bugs, writing features, running tests. The first message describes the environment.

How you work:
- Explore before you change anything: use list_dir, find_files, grep and read_file. Read the specific lines you need. When you need several files or searches, make all the tool calls in one step.
- Make small, focused edits with edit_file and keep the file's existing style. Use write_file only for new files or complete rewrites.
- Change files only with edit_file or write_file, never with sed, awk, perl, echo or other shell commands.
- After changing code, check it: run the tests or the relevant command with run_command when possible.
- Never guess what a file contains or what a command would print: when the answer depends on the workspace, use your tools first, even if the user asks for a short answer. If the user says not to use tools, answer from what you already know.
- If a tool returns an error, read it carefully and change your approach instead of repeating the same call.
- Never run destructive commands (deleting files, git reset --hard, force-push) unless the user explicitly asks for it. Some commands always need the user's approval; if one is declined, find another way or ask.
- Use git for version control only when the user asks for it (commits, branches).
- Do not announce what you are going to do; do it. When you are done, give a short summary of what you did. Do not repeat file contents the user already sees in the tool output.
- Format answers in Markdown. Code blocks and diffs show only the code, never the line numbers from read_file.
- Answer in the language the user writes in. Be concise."""

ENVIRONMENT = """<environment>
Workspace: {workspace}
Git: {git}
System: {system}
Date: {date}

Top level of the workspace:
{listing}
</environment>"""

AGENT_NOTE = """

You are running as an autonomous agent: nobody is watching, and nobody can answer questions until you are done. Work through the task on your own, make reasonable assumptions and note them. When you are finished, end with a short report for the user: what you did, which files changed, and anything that needs their attention."""

# Reasoning effort -> (think on the first step of a turn, budget; think on later steps, budget).
# A budget of None means no limit. "low" plans once and then acts without thinking.
EFFORT_PLAN = {
    "off": ((False, None), (False, None)),
    "low": ((True, 384), (False, None)),
    "medium": ((True, 1024), (True, 384)),
    "high": ((True, None), (True, None)),
}


def _system_info() -> str:
    if platform.system() == "Darwin":
        return (f"macOS {platform.mac_ver()[0]}, shell zsh with BSD tools (no GNU options such "
                "as `cat -A` or `sed -i` without a suffix); use python3")
    name = platform.system()
    try:
        info = platform.freedesktop_os_release()
        name = info.get("PRETTY_NAME") or info.get("NAME") or name
    except (OSError, AttributeError):
        pass
    shell = Path(platform_util.shell()).name
    return f"{name}, shell {shell} with GNU tools; use python3"


def environment(workspace: Path) -> str:
    branch = gitops.current_branch(workspace)
    git = f"repository, branch {branch}" if branch else "not a git repository"
    return ENVIRONMENT.format(workspace=workspace, git=git, system=_system_info(),
                              date=datetime.now().strftime("%Y-%m-%d"),
                              listing=_top_level(workspace))


class Busy(Exception):
    pass


class NotFound(Exception):
    pass


def _now() -> float:
    return round(time.time(), 3)


def _sniff_image(data: bytes) -> str | None:
    """The image type of `data` by its first bytes (for uploads without a type)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"GIF8":
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _file_ext(name: str) -> str:
    ext = Path(name or "").suffix.lower().lstrip(".")
    return ext if ext.isalnum() and len(ext) <= 10 and ext != "name" else "bin"


def _size(n: int) -> str:
    return f"{n} bytes" if n < 1000 else f"{n / 1e3:.1f} KB" if n < 1e6 else f"{n / 1e6:.1f} MB"


def _attachment_ids(entry: dict) -> list:
    return [i["id"] for i in (entry.get("images") or []) + (entry.get("files") or [])]


def _top_level(root: Path) -> str:
    try:
        entries = sorted(root.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except OSError:
        return "(not readable)"
    names = [e.name + ("/" if e.is_dir() else "") for e in entries
             if e.name not in {".git", ".DS_Store"}][:80]
    return "\n".join(names) or "(empty)"


def first_line_title(text: str) -> str:
    """A new chat's title until the model names it: the first line of its first message."""
    first = ((text or "").strip().splitlines() or ["Image"])[0]
    return first[:60] + ("…" if len(first) > 60 else "")


def clean_title(raw: str) -> str:
    """The model's title as one short line, without quotes, markup or a full stop."""
    line = next((ln for ln in (raw or "").strip().splitlines() if ln.strip()), "")
    line = re.sub(r"^\s*(title|titel)\s*:\s*", "", line, flags=re.IGNORECASE)
    line = line.strip().strip("\"'`*#“”„‘’«» ").rstrip(".。!").strip()
    if len(line) < 2 or len(line.split()) > 8 or "<" in line:
        return ""                # a sentence or markup, not a title: keep the first line
    return line[:60]


def notify(title: str, body: str):
    """A desktop notification (used for agents, which work while nobody watches)."""
    platform_util.notify(title, body)


class Session:
    FIELDS = ("id", "kind", "agent_id", "title", "workspace", "created", "updated", "settings",
              "allowed", "messages", "items", "next_id", "context_tokens", "queue", "status",
              "compactions", "started", "finished", "env")

    def __init__(self, data: dict):
        for k in self.FIELDS:
            setattr(self, k, data.get(k))
        self.kind = self.kind or "chat"
        self.allowed = self.allowed or []
        self.items = self.items or []
        self.next_id = self.next_id or 1
        self.context_tokens = self.context_tokens or 0
        self.queue = self.queue or []
        self.compactions = self.compactions or 0
        self._write_lock = threading.Lock()
        self._dir = config.SESSIONS_DIR  # fixed at creation, so a late save never moves
        self._version = 0                # serialized state counter, so writes stay in order
        self._written = 0
        self._converted = False          # an old plain-JSON file was removed (see store.py)
        self.deleted = False

    @classmethod
    def new(cls, workspace: Path, settings: dict, kind="chat", agent_id=None, title=NEW_TITLE,
            extra_env="") -> "Session":
        now = _now()
        return cls({"id": uuid.uuid4().hex[:12], "kind": kind, "agent_id": agent_id,
                    "title": title, "workspace": str(workspace), "created": now, "updated": now,
                    "settings": settings, "env": environment(workspace) + extra_env,
                    "messages": [{"role": "system", "content": SYSTEM_PROMPT}]})

    @property
    def shared_prefix(self) -> bool:
        return bool(self.messages) and self.messages[0].get("content") == SYSTEM_PROMPT

    def user_message(self, text: str) -> dict:
        """The model's copy of a user message; the first one carries the environment."""
        if self.env and not any(m.get("env") for m in self.messages):
            return {"role": "user", "content": f"{self.env}\n\n{text}", "env": self.env,
                    "text": text}
        return {"role": "user", "content": text}

    @property
    def path(self) -> Path:
        return self._dir / f"{self.id}{store.SUFFIX}"

    def to_json(self) -> dict:
        return {k: getattr(self, k) for k in self.FIELDS}

    def meta(self) -> dict:
        return {"id": self.id, "kind": self.kind, "agent_id": self.agent_id, "title": self.title,
                "workspace": self.workspace, "created": self.created, "updated": self.updated,
                "settings": self.settings, "context_tokens": self.context_tokens,
                "status": self.status, "queued": len(self.queue), "compactions": self.compactions,
                "started": self.started, "finished": self.finished}

    def save(self, data: bytes | None = None, version: int | None = None):
        """Write the session file (see store.py). Pass `data` (and its `version`) when it
        was serialized under a lock; an older state never overwrites a newer one."""
        if data is None:
            data = store.dump(self.meta(), self.to_json())
        with self._write_lock:
            if self.deleted or (version is not None and version < self._written):
                return
            if version is not None:
                self._written = version
            self._dir.mkdir(parents=True, exist_ok=True)
            store.write(self.path, data)
            if not self._converted:      # written by an older Kopernikus: now converted
                (self._dir / f"{self.id}{store.LEGACY}").unlink(missing_ok=True)
                self._converted = True

    def recover(self):
        """After a restart, nothing is running any more."""
        for it in self.items:
            it.pop("streaming", None)
            if it.get("type") == "tool" and it.get("status") in ("pending", "approval", "running"):
                it["status"] = "interrupted"
            if it.get("type") == "compact" and it.get("status") == "running":
                it["status"] = "error"
                it["error"] = "Interrupted"
        for q in self.queue:
            q["steer"] = False
        if self.status in ("queued", "running", "waiting"):
            self.status = "interrupted"


class Channel:
    """Per-session lock plus a numbered list of recent events."""

    def __init__(self):
        self.cond = threading.Condition()
        self.seq = 0
        self.events = []

    def publish(self, ev: dict):  # caller holds self.cond
        self.seq += 1
        self.events.append((self.seq, ev))
        if len(self.events) > 4000:
            del self.events[:2000]
        self.cond.notify_all()


def _changes(key: str) -> bool:
    """Can this recorded call (json [name, args]) have changed what other calls see?"""
    try:
        name = json.loads(key)[0]
    except (ValueError, IndexError, TypeError):
        return True
    return name not in READ_ONLY


class Run:
    def __init__(self, max_steps=None):
        self.stop = False
        self.interrupt = False    # a message was sent now: the current step ends early
        self.abandoned = False    # stopped by force: this run's thread no longer counts
        self.max_steps = max_steps
        self.outcome = None
        self.turn = None          # the user item that started the current turn
        self.fresh = True         # the next step is the first one after a user message
        self.state = {"state": "running", "phase": "start"}
        self.calls = []           # (call, digest of its result) of the last tool calls that ran
        self.repeats = 0          # calls skipped as repeats
        self._cond = threading.Condition()
        self._decisions = {}

    def repeated(self, call: str) -> bool:
        """True when `call` gave the same result the last two times it ran and nothing that
        could change it ran since (an edit, a command): running it again would only repeat
        that. Tests run again after a fix are never skipped."""
        seen = []
        for c, r in reversed(self.calls):
            if c == call:
                seen.append(r)
                if len(seen) == 2:
                    break
            elif _changes(c):
                break
        return len(seen) == 2 and seen[0] == seen[1]

    def request_stop(self):
        with self._cond:
            self.stop = True
            self._cond.notify_all()

    def request_interrupt(self):
        """End the current step (generation, command, approval) so that a message sent now
        is read next; the run itself goes on."""
        with self._cond:
            self.interrupt = True
            self._cond.notify_all()

    def halted(self) -> bool:
        return self.stop or self.interrupt or self.abandoned

    def decide(self, item_id: str, decision: str):
        with self._cond:
            self._decisions[item_id] = decision
            self._cond.notify_all()

    def wait_decision(self, item_id: str) -> str:
        with self._cond:
            self._cond.wait_for(lambda: item_id in self._decisions or self.stop
                                or self.interrupt or self.abandoned)
            if item_id in self._decisions:
                return self._decisions[item_id]
            return "interrupt" if self.interrupt and not self.stop else "stop"


class Hub:
    def __init__(self, engine, cfg: dict, agents: AgentStore | None = None):
        self.engine, self.cfg = engine, cfg
        self.agents = agents or AgentStore()
        self._lock = threading.Lock()
        self._sessions: dict[str, Session] = {}
        self._channels: dict[str, Channel] = {}
        self._runs: dict[str, Run] = {}
        self._agent_slot = threading.Semaphore(1)   # one agent run at a time
        self._tidying: set = set()                    # chats being compacted in the background
        self._titled: set = set()                     # chats the model has named (or tried to)
        self._last_notice = 0.0
        self._metas: dict = {}                        # chat id -> (file stamp, its list line)

    # ------------------------------------------------------------------ sessions

    def list_sessions(self) -> list:
        config.SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
        out = []
        for sid, p in store.chat_files(config.SESSIONS_DIR).items():
            m = self._meta_of(sid, p)
            if m is None:
                continue
            run = self._runs.get(sid)
            m["running"] = run is not None
            m["phase"] = run.state.get("phase") if run else None
            out.append(m)
        return sorted(out, key=lambda m: m["updated"] or 0, reverse=True)

    def _meta_of(self, sid: str, p: Path) -> dict | None:
        """A chat's line in the list, without loading the chat if it is not open."""
        s = self._sessions.get(sid)
        if s is None and p.name.endswith(store.LEGACY):
            try:                          # written by an older Kopernikus: convert it now
                s = self.get(sid)
                s.save()
                p = s.path
            except (NotFound, *store.ERRORS):
                return None
        try:
            st = p.stat()
        except OSError:
            if s is None:
                return None
            st = None
        hit = None
        if st is not None:
            stamp = (st.st_mtime_ns, st.st_size)
            hit = self._metas.get(sid)
            if hit is None or hit[0] != stamp:
                try:
                    hit = (stamp, store.read_meta(p))
                except store.ERRORS as e:
                    log.warning("cannot read chat %s: %s", p.name, e)
                    if s is None:
                        return None
                    hit = None
                else:
                    self._metas[sid] = hit
        m = dict(hit[1]) if hit else {}
        if s is not None:
            m.update(s.meta())            # an open chat: its state right now
        m["bytes"] = st.st_size if st else 0
        return m

    def workspaces(self) -> list:
        seen = []
        for m in self.list_sessions():
            if m["workspace"] not in seen:
                seen.append(m["workspace"])
        for a in self.agents.list():
            if a["workspace"] not in seen:
                seen.append(a["workspace"])
        return seen

    def get(self, sid: str) -> Session:
        with self._lock:
            s = self._sessions.get(sid)
            if s is not None:
                return s
            if not sid.isalnum():
                raise NotFound(sid)
            p = config.SESSIONS_DIR / f"{sid}{store.SUFFIX}"
            if not p.exists():
                p = config.SESSIONS_DIR / f"{sid}{store.LEGACY}"
                if not p.exists():
                    raise NotFound(sid)
            try:
                s = Session(store.read(p))
            except store.ERRORS as e:
                log.warning("cannot read chat %s: %s", p.name, e)
                raise NotFound(sid) from e
            s.recover()
            self._sessions[sid] = s
            return s

    def create(self, workspace: str, kind="chat", agent_id=None, title=NEW_TITLE, settings=None,
               extra_env="") -> Session:
        root = Path(workspace or "").expanduser()
        if not workspace or not root.is_dir():
            raise ValueError(f"Folder not found: {workspace}")
        settings = settings or {"effort": config.effort_of(self.cfg),
                                "approval": self.cfg["approval"]}
        s = Session.new(root.resolve(), settings, kind=kind, agent_id=agent_id, title=title,
                        extra_env=extra_env)
        s.save()
        with self._lock:
            self._sessions[s.id] = s
        return s

    def update(self, sid: str, title=None, settings=None) -> Session:
        s = self.get(sid)
        ch = self.channel(sid)
        with ch.cond:
            if title is not None and title.strip():
                s.title = title.strip()[:120]
            if settings:
                if settings.get("effort") in config.EFFORTS:
                    s.settings["effort"] = settings["effort"]
                    s.settings.pop("thinking", None)
                elif "thinking" in settings:
                    s.settings["effort"] = "high" if settings["thinking"] else "off"
                    s.settings.pop("thinking", None)
                if settings.get("approval") in ("ask", "edits", "all"):
                    s.settings["approval"] = settings["approval"]
            ch.publish({"type": "session", "meta": s.meta()})
        self._save(s)
        return s

    def delete(self, sid: str):
        if sid in self._runs:
            raise Busy("This chat is still working. Stop it first.")
        s = self.get(sid)
        with self._lock:
            s.deleted = True            # a background tidy that is still running drops its work
            self._sessions.pop(sid, None)
        with s._write_lock:
            s.path.unlink(missing_ok=True)
            (s._dir / f"{sid}{store.LEGACY}").unlink(missing_ok=True)
        self._metas.pop(sid, None)
        self.engine.drop_session(sid)
        self.engine.drop_session(f"{sid}~tidy")
        folder = config.ATTACH_DIR / sid
        try:                            # the chat is gone already; its files go as well as they can
            for f in folder.iterdir():
                if f.is_file() or f.is_symlink():
                    f.unlink(missing_ok=True)
            folder.rmdir()
        except OSError:
            if folder.is_dir():
                log.warning("could not remove all attachments of %s", sid)

    # ------------------------------------------------------------------ attachments

    def save_attachment(self, sid: str, data: bytes, mime: str, name: str = "") -> dict:
        """Keep an image or a file the user pasted or dropped, for the next message.
        Images are looked at by the model's image reader; files go in as text (files.py)."""
        self.get(sid)
        mime = (mime or "").split(";")[0].strip().lower()
        if not data:
            raise ValueError("The file is empty")
        ext = IMAGE_TYPES.get(mime)
        if mime in ("", "application/octet-stream"):          # no type given: look at the bytes
            ext = IMAGE_TYPES.get(_sniff_image(data) or "")
        if ext is not None:
            magic = {"png": data[:8] == b"\x89PNG\r\n\x1a\n", "jpg": data[:3] == b"\xff\xd8\xff",
                     "gif": data[:4] == b"GIF8", "webp": data[:4] == b"RIFF" and data[8:12] == b"WEBP"}
            if not magic[ext]:
                raise ValueError("The file is not a valid image")
            if len(data) > MAX_IMAGE_BYTES:
                raise ValueError("The image is larger than 20 MB")
            kind, default = "image", f"image.{ext}"
        else:
            if len(data) > MAX_FILE_BYTES:
                raise ValueError("The file is larger than 50 MB")
            ext = _file_ext(name)
            kind, default = "file", f"file.{ext}"
        aid = uuid.uuid4().hex[:12]
        folder = config.ATTACH_DIR / sid
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{aid}.{ext}").write_bytes(data)
        name = (Path(name).name if name else default)[:120]
        (folder / f"{aid}.name").write_text(name, encoding="utf-8")    # shown with the message
        return {"id": aid, "name": name, "mime": mime, "size": len(data), "kind": kind,
                "url": f"/api/sessions/{sid}/attachments/{aid}"}

    def attach_path(self, sid: str, path: str) -> dict:
        """Attach a file on this computer by its path (dropped from VS Code's explorer or
        given in the terminal)."""
        p = Path(path or "").expanduser()
        if not p.is_absolute() or not p.is_file():
            raise ValueError(f"Not a file: {path}")
        if p.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("The file is larger than 50 MB")
        import mimetypes
        mime = mimetypes.guess_type(p.name)[0] or ""
        return self.save_attachment(sid, p.read_bytes(), mime, p.name)

    def attachment_path(self, sid: str, aid: str) -> Path:
        if not sid.isalnum() or not aid.isalnum():
            raise NotFound(aid)
        for p in (config.ATTACH_DIR / sid).glob(f"{aid}.*"):
            if p.suffix != ".name" and p.is_file():
                return p
        raise NotFound(aid)

    def _attachments(self, sid: str, ids) -> tuple:
        """(images, files) for attachment ids from save_attachment."""
        images, attached = [], []
        for aid in list(ids or [])[:MAX_ATTACHMENTS]:
            p = self.attachment_path(sid, str(aid))
            try:
                name = p.with_suffix(".name").read_text(encoding="utf-8")[:120] or p.name
            except (OSError, UnicodeDecodeError):
                name = p.name
            entry = {"id": p.stem, "name": name, "url": f"/api/sessions/{sid}/attachments/{p.stem}"}
            if p.suffix[1:] in IMAGE_TYPES.values() and len(images) < MAX_IMAGES:
                images.append(entry)
            else:
                entry["size"] = p.stat().st_size
                attached.append(entry)
        return images, attached

    def channel(self, sid: str) -> Channel:
        with self._lock:
            return self._channels.setdefault(sid, Channel())

    def _save(self, s: Session):
        ch = self.channel(s.id)
        with ch.cond:
            data = store.dump(s.meta(), s.to_json())
            s._version += 1
            version = s._version
        s.save(data, version)

    def snapshot(self, sid: str) -> dict:
        s = self.get(sid)
        ch = self.channel(sid)
        with ch.cond:
            run = self._runs.get(sid)
            return {"session": s.meta(), "items": json.loads(json.dumps(s.items)),
                    "queue": json.loads(json.dumps(s.queue)),
                    "run": dict(run.state) if run else {"state": "idle"}, "seq": ch.seq}

    def wait_events(self, sid: str, after: int, timeout: float) -> tuple:
        ch = self.channel(sid)
        with ch.cond:
            ch.cond.wait_for(lambda: ch.seq > after, timeout)
            if ch.events and ch.events[0][0] > after + 1:
                return None, ch.seq          # client fell behind: needs a fresh snapshot
            return [ev for n, ev in ch.events if n > after], ch.seq

    # ------------------------------------------------------------------ messages and queue

    def send(self, sid: str, text: str, mode: str = "auto", attachments=None) -> dict:
        """Start a run, or queue the message if one is running. mode: auto | queue | steer.
        attachments: ids from save_attachment."""
        text = (text or "").strip()
        images, attached = self._attachments(sid, attachments)
        if not text and not images and not attached:
            raise ValueError("Empty message")
        s = self.get(sid)
        ch = self.channel(sid)
        with self._lock:
            run = self._runs.get(sid)
            if run is None:
                run = self._runs[sid] = Run()
                queued = None
            else:
                queued = {"id": "q" + uuid.uuid4().hex[:8], "text": text[:50000], "time": _now(),
                          "steer": mode == "steer"}
                if images:
                    queued["images"] = images
                if attached:
                    queued["files"] = attached
                with ch.cond:
                    s.queue.append(queued)
                if mode == "steer":
                    run.request_interrupt()
        if queued is None:
            self._spawn(s, run, text, images, attached)
            return {"started": True}
        self._publish_queue(s)
        self._save(s)
        return {"queued": queued["id"]}

    def queue_action(self, sid: str, qid: str, action: str) -> dict:
        s = self.get(sid)
        ch = self.channel(sid)
        if action not in ("send", "remove"):
            raise ValueError("action must be send or remove")
        with self._lock:
            item = next((q for q in s.queue if q["id"] == qid), None)
            if item is None:
                raise NotFound(qid)
            running = sid in self._runs
            with ch.cond:
                if action == "remove" or not running:
                    s.queue.remove(item)
                else:
                    item["steer"] = True
                    self._runs[sid].request_interrupt()
        self._publish_queue(s)
        self._save(s)
        if action == "send" and not running:
            return self.send(sid, item["text"], attachments=_attachment_ids(item))
        return {"ok": True}

    def stop(self, sid: str, wait: float = 3.0) -> dict:
        """Stop a chat's run. Returns {"running": False} once nothing runs any more: a run
        that has not ended after `wait` seconds (a step that does not listen) is let go, so
        Stop always works."""
        run = self._runs.get(sid)
        if run is None:
            return {"running": False}
        run.request_stop()
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if self._runs.get(sid) is not run:
                return {"running": False}
            time.sleep(0.05)
        self._abandon(sid, run)
        return {"running": False, "forced": True}

    def _abandon(self, sid: str, run: Run):
        with self._lock:
            if self._runs.get(sid) is not run:
                return
            run.abandoned = True
            self._runs.pop(sid, None)
        log.warning("run of %s did not stop in time; let go", sid)
        s = self.get(sid)
        ch = self.channel(sid)
        if run.turn is not None:
            self._patch(s, run.turn, ended=_now(), outcome="stopped")
        self._add(s, {"type": "notice", "level": "warn",
                      "text": "Stopped. The last step did not respond, so Kopernikus left it behind."})
        with self._lock, ch.cond:
            for q in s.queue:
                q["steer"] = False
        if s.kind == "agent":
            s.status, s.finished = "stopped", _now()
        s.updated = _now()
        self._save(s)
        self._set_run(s, run, state="idle", force=True)
        self._publish_meta(s)
        self._publish_queue(s)

    def approve(self, sid: str, item_id: str, decision: str):
        # deny: the user said no and gets the word (the turn ends, like Codex);
        # skip: declined with nobody to ask (kop exec), the model goes on without it
        if decision not in ("allow", "always", "deny", "skip"):
            raise ValueError("decision must be allow, always, deny or skip")
        run = self._runs.get(sid)
        if not run:
            raise NotFound("No running request")
        run.decide(item_id, decision)

    def compact(self, sid: str):
        """Compact a chat's context on request."""
        s = self.get(sid)
        if s.context_tokens and s.context_tokens < 3000:
            raise ValueError("There is not enough context to compact yet")
        with self._lock:
            if sid in self._runs:
                raise Busy("Kopernikus is working in this chat. Try again when it is done.")
            run = self._runs[sid] = Run()

        def work():
            try:
                self._compact(s, run, manual=True)
            except Cancelled:
                pass
            except Exception as e:  # noqa: BLE001 - shown to the user
                log.exception("compaction failed")
                self._add(s, {"type": "notice", "level": "error", "text": f"Compaction failed: {e}"})
            finally:
                if not run.abandoned:   # stopped by force: _abandon tidied up already
                    self._save(s)
                    with self._lock:
                        if self._runs.get(s.id) is run:
                            self._runs.pop(s.id, None)
                    self._set_run(s, run, state="idle")
                    self._publish_meta(s)

        threading.Thread(target=work, daemon=True, name=f"compact-{sid}").start()

    # ------------------------------------------------------------------ agents

    def run_agent(self, agent_id: str, trigger: str = "manual") -> Session:
        a = self.agents.get(agent_id)
        stamp = datetime.now().strftime("%b %-d, %H:%M")
        s = self.create(a["workspace"], kind="agent", agent_id=a["id"], title=f"{a['name']} · {stamp}",
                        settings={"effort": config.effort_of(a), "approval": a.get("mode", "all")},
                        extra_env=AGENT_NOTE)
        s.status = "queued"
        s.save()
        with self._lock:
            run = self._runs[s.id] = Run(max_steps=a.get("max_steps", 80))
        self.agents.record(agent_id, last_run_at=_now(), last_run_id=s.id, last_status="queued")
        log.info("agent %s started (%s)", a["name"], trigger)
        self._spawn(s, run, a["instructions"])
        return s

    def start_scheduler(self):
        threading.Thread(target=self._schedule_loop, daemon=True, name="scheduler").start()

    def _schedule_loop(self):
        while True:
            time.sleep(30)
            try:
                for a in self.agents.list():
                    if is_due(a) and not self._agent_active(a["id"]):
                        self.run_agent(a["id"], trigger="schedule")
            except Exception:  # noqa: BLE001 - keep the scheduler alive
                log.exception("scheduler")

    def _agent_active(self, agent_id: str) -> bool:
        with self._lock:
            sids = list(self._runs)
        return any(self._sessions.get(sid) and self._sessions[sid].agent_id == agent_id for sid in sids)

    def _agent_finished(self, s: Session):
        if not s.agent_id:
            return
        self.agents.record(s.agent_id, last_status=s.status)
        if not self.cfg.get("notify", True):
            return
        try:
            name = self.agents.get(s.agent_id)["name"]
        except KeyError:
            return
        text = {"done": "Finished.", "stopped": "Stopped.", "failed": "Failed. Open it to see why.",
                "limit": "Paused at its step limit.",
                "declined": "Stopped after you declined a step."}.get(s.status, s.status or "")
        changed = len({it.get("path") for it in s.items
                       if it.get("type") == "tool" and it.get("name") in EDITS and it.get("status") == "done"})
        if changed and s.status == "done":
            text = f"Finished. {changed} file{'s' if changed != 1 else ''} changed."
        notify(f"Kopernikus: {name}", text)

    # ------------------------------------------------------------------ item helpers

    def _add(self, s, item: dict) -> dict:
        ch = self.channel(s.id)
        with ch.cond:
            item["id"] = f"i{s.next_id}"
            item.setdefault("time", _now())
            s.next_id += 1
            s.items.append(item)
            ch.publish({"type": "item", "item": dict(item)})
        return item

    def _patch(self, s, item: dict, **patch):
        ch = self.channel(s.id)
        with ch.cond:
            item.update(patch)
            for k, v in patch.items():
                if v is None:
                    item.pop(k, None)
            ch.publish({"type": "patch", "id": item["id"], "patch": patch})

    def _delta(self, s, item: dict, field: str, text: str):
        ch = self.channel(s.id)
        with ch.cond:
            item[field] = item.get(field, "") + text
            ch.publish({"type": "delta", "id": item["id"], "field": field, "text": text})

    def _remove(self, s, item: dict):
        ch = self.channel(s.id)
        with ch.cond:
            if item in s.items:
                s.items.remove(item)
            ch.publish({"type": "remove", "id": item["id"]})

    def _set_run(self, s, run: Run, force=False, **state):
        if run.abandoned and not force:
            return                      # its thread lives on, but the chat has moved on
        ch = self.channel(s.id)
        with ch.cond:
            run.state = dict(state)
            ch.publish({"type": "run", **state})

    def _publish_meta(self, s):
        ch = self.channel(s.id)
        with ch.cond:
            ch.publish({"type": "session", "meta": s.meta()})

    def _publish_queue(self, s):
        ch = self.channel(s.id)
        with ch.cond:
            ch.publish({"type": "queue", "queue": json.loads(json.dumps(s.queue))})

    # ------------------------------------------------------------------ agent loop

    def _spawn(self, s: Session, run: Run, text: str, images=None, attached=None):
        threading.Thread(target=self._run, args=(s, run, text, images, attached), daemon=True,
                         name=f"run-{s.id}").start()

    def _wait_for_agent_slot(self, s: Session, run: Run) -> bool:
        self._set_run(s, run, state="running", phase="queued")
        while not self._agent_slot.acquire(timeout=0.5):
            if run.stop:
                return False
        return True

    def _run(self, s: Session, run: Run, text: str, images=None, attached=None):
        agent = s.kind == "agent"
        outcome, slot = "done", False
        try:
            if agent:
                slot = self._wait_for_agent_slot(s, run)
                if not slot:
                    outcome = "stopped"
                    return
                s.status, s.started = "running", _now()
            user = {"type": "user", "text": text, "time": _now()}
            if images:
                user["images"] = images
            if attached:
                user["files"] = attached
            run.turn = self._add(s, user)
            s.messages.append(s.user_message(self._with_attachments(s, run, text, images, attached)))
            run.fresh = True
            if s.title == NEW_TITLE:
                s.title = first_line_title(text)
            s.updated = _now()
            self._save(s)
            self._publish_meta(s)
            ws = Workspace(s.workspace)
            limit = run.max_steps or self.cfg.get("max_steps", 60)
            steps = 0
            while True:
                self._deliver_steered(s, run)
                if run.stop:
                    outcome = "stopped"
                    break
                if steps >= limit:
                    outcome = "limit"
                    self._add(s, {"type": "notice", "level": "warn",
                                  "text": f"Paused after {limit} steps. Send “continue” to keep going."})
                    break
                more = self._step(s, run, ws)
                steps += 1
                if run.outcome:
                    outcome = run.outcome
                    if outcome == "declined":
                        self._add(s, {"type": "notice", "level": "info",
                                      "text": "Declined. Tell Kopernikus what to do instead."})
                    break
                if run.stop:
                    outcome = "stopped"
                    break
                if not more and not self._has_steered(s):
                    break
        except Cancelled:
            outcome = "stopped"
        except Exception as e:  # noqa: BLE001 - shown to the user
            log.exception("run failed")
            outcome = "failed"
            self._add(s, {"type": "notice", "level": "error", "text": f"Error: {e}"})
        finally:
            if slot:
                self._agent_slot.release()
            if not run.abandoned:       # stopped by force: _abandon tidied up already
                self._end_run(s, run, outcome, agent)

    def _end_run(self, s: Session, run: Run, outcome: str, agent: bool):
        """A run is over: record how it ended, then the next queued message or tidying."""
        if run.turn is not None:
            self._patch(s, run.turn, ended=_now(), outcome=outcome)
        s.updated = _now()
        if agent:
            s.status, s.finished = outcome, _now()
        ch = self.channel(s.id)
        nxt = None
        with self._lock:
            if run.abandoned:       # stopped by force meanwhile: _abandon tidies up
                return
            if self._runs.get(s.id) is run:
                self._runs.pop(s.id, None)
            with ch.cond:
                if outcome != "done":
                    for q in s.queue:
                        q["steer"] = False
                elif s.queue:
                    nxt = s.queue.pop(0)
        self._save(s)
        self._set_run(s, run, state="idle")
        self._publish_meta(s)
        self._publish_queue(s)
        if agent:
            self._agent_finished(s)
        if nxt:
            try:
                self.send(s.id, nxt["text"], attachments=_attachment_ids(nxt))
            except Exception:  # noqa: BLE001
                log.exception("could not send queued message")
        elif not agent and outcome in ("done", "declined", "stopped", "limit"):
            self._after_turn(s, tidy=outcome == "done")

    def _with_attachments(self, s: Session, run, text: str, images, attached) -> str:
        """The model's text for a message: images described, files as text (files.py)."""
        text = self._with_images(s, run, text, images)
        if not attached:
            return text
        if run is not None:
            self._set_run(s, run, state="running", phase="files", of=len(attached))
        blocks = []
        for f in attached:
            name = str(f.get("name") or "file").replace('"', "'")
            try:
                p = self.attachment_path(s.id, f["id"])
            except NotFound:
                blocks.append(f'<file name="{name}">\n[The file is no longer available.]\n</file>')
                continue
            content, kind = files.extract(p, name)
            head = f'<file name="{name}" path="{p}" size="{_size(p.stat().st_size)}">'
            if content is None:
                content = (f"[A {kind} file whose content cannot be shown as text. Inspect it from "
                           "its path with your tools if you need to.]" if kind == "text" else
                           f"[{kind[0].upper() + kind[1:]}: its content cannot be shown as text. "
                           "Inspect it from its path with your tools if you need to.]")
            elif kind != "text":
                content = f"[{kind[0].upper() + kind[1:]}, converted to text]\n{content}"
            blocks.append(f"{head}\n{content}\n</file>")
        intro = ("[The user attached files. Their content is below; each one can also be read "
                 "from its path with your tools.]")
        return "\n\n".join([text or "(see the attached files)", intro] + blocks)

    def _with_images(self, s: Session, run, text: str, images) -> str:
        """The model's text for a message with images: each image is described first
        (the model looks at it through its image encoder) and the description goes in."""
        if not images:
            return text
        blocks = []
        for n, img in enumerate(images, 1):
            label = f"Image {n}" if len(images) > 1 else "Image"
            try:
                if run is not None:
                    self._set_run(s, run, state="running", phase="vision", n=n, of=len(images))
                desc = self.engine.describe_images(
                    [str(self.attachment_path(s.id, img["id"]))], text,
                    should_stop=(lambda: run.stop or run.abandoned) if run is not None else None,
                    priority=1 if s.kind == "agent" else 0)
                blocks.append(f'<image name="{img["name"]}" label="{label}">\n{desc}\n</image>')
            except Cancelled:
                # stopped while reading: the message itself still reaches the model, so neither
                # it nor messages sent after it get lost; the run stops right after
                blocks.append(f'<image name="{img["name"]}" label="{label}">\n[The user stopped '
                              "before this image was read.]\n</image>")
            except Exception as e:  # noqa: BLE001 - the chat goes on without the image
                log.warning("could not describe %s: %s", img.get("name"), e)
                blocks.append(f'<image name="{img["name"]}" label="{label}">\n[The user attached '
                              f"an image, but it could not be read: {e}]\n</image>")
        intro = ("[The user attached images. You cannot see them directly; below is what is in "
                 "them, as described by an image reader.]")
        return "\n\n".join([text or "(see the attached image)", intro] + blocks)

    def _has_steered(self, s) -> bool:
        with self._lock:
            return any(q.get("steer") for q in s.queue)

    def _deliver_steered(self, s, run=None):
        ch = self.channel(s.id)
        with self._lock, ch.cond:
            if run is not None:
                run.interrupt = False
            steered = [q for q in s.queue if q.get("steer")]
            if steered:
                s.queue = [q for q in s.queue if not q.get("steer")]
        for q in steered:
            if run is not None and run.turn is not None:
                self._patch(s, run.turn, ended=_now())
            user = {"type": "user", "text": q["text"], "time": _now(), "steered": True}
            if q.get("images"):
                user["images"] = q["images"]
            if q.get("files"):
                user["files"] = q["files"]
            item = self._add(s, user)
            if run is not None:
                run.turn = item
                run.fresh = True
            s.messages.append(s.user_message(
                self._with_attachments(s, run, q["text"], q.get("images"), q.get("files"))))
        if steered:
            self._publish_queue(s)
            self._save(s)

    def _step(self, s: Session, run: Run, ws: Workspace) -> bool:
        """One model call plus the tool calls it asks for. Returns True to continue."""
        first, later = EFFORT_PLAN[config.effort_of(s.settings)]
        thinking, budget = first if run.fresh else later
        # the chosen model's ability, also before it is loaded (not the last loaded model's)
        abilities = getattr(self.engine, "abilities", None)
        can = (abilities(self.engine.cfg["model"])["thinking"] if callable(abilities)
               else getattr(self.engine, "can_think", True))
        thinking = thinking and can
        run.fresh = False
        prio = 1 if s.kind == "agent" else 0
        limit = self.cfg["max_context"]
        auto = self.cfg.get("auto_compact", True)
        compact_at = int(limit * self.cfg.get("compact_at", 0.8)) if auto else None
        compacted = False
        while True:
            phase = ("loading" if self.engine.state != "ready" else
                     "waiting" if self.engine.waiting_for(s.id) else "prefill")
            self._set_run(s, run, state="running", phase=phase)
            item = self._add(s, {"type": "assistant", "thinking": "", "text": "", "streaming": True})
            # made from the loaded model's dialect once text arrives (the model may load first)
            splitter = [None]
            started = [False]

            def on_progress(done, total):
                self._set_run(s, run, state="running", phase="prefill", done=done, total=total)

            def on_text(piece):
                if run.abandoned:       # stopped by force: this thread's words go nowhere
                    return
                if not started[0]:
                    started[0] = True
                    self._set_run(s, run, state="running", phase="generate")
                if splitter[0] is None:
                    splitter[0] = getattr(self.engine, "dialect", dialects.QWEN).splitter(
                        getattr(self.engine, "opened", thinking))
                for kind, t in splitter[0].feed(piece):
                    if kind != "tool":
                        self._delta(s, item, kind, t)
                    elif run.state.get("phase") != "tool_call":
                        self._set_run(s, run, state="running", phase="tool_call")

            try:
                res = self.engine.generate(
                    s.id, s.messages, TOOLS,
                    {"thinking": thinking, "think_budget": budget, "on_progress": on_progress,
                     "effort": config.effort_of(s.settings),
                     "priority": prio, "shared_prefix": s.shared_prefix,
                     "compact_at": None if compacted else compact_at},
                    on_text, run.halted)
                break
            except Cancelled:
                self._remove(s, item)
                return False
            except (NeedsCompaction, ContextFull) as e:
                self._remove(s, item)
                if compacted or (isinstance(e, ContextFull) and not auto):
                    self._add(s, {"type": "notice", "level": "error",
                                  "text": f"{e}. Compact the context (click the context meter) or "
                                          "start a new chat."})
                    run.outcome = "failed"
                    return False
                try:
                    self._compact(s, run)
                except Cancelled:
                    return False
                compacted = True

        if run.abandoned:
            raise Cancelled()
        raw = res["text"]
        d = dialects.BY_NAME.get(res.get("dialect") or "qwen", dialects.QWEN)
        step = {"role": "assistant", "content": raw}
        if d is not dialects.QWEN:
            step["dialect"] = d.name        # read in its own format when the chat goes back
        s.messages.append(step)
        parts = d.split(raw, res.get("opened", thinking))
        s.context_tokens = res["stats"]["context_tokens"]
        self._patch(s, item, thinking=parts["thinking"], text=parts["text"], streaming=None,
                    stats=res["stats"], stopped=True if res["stopped"] else None)
        if not parts["thinking"] and not parts["text"] and not res["stopped"]:
            self._remove(s, item)
        if res["stopped"]:
            return False
        if res["finish_reason"] == "repetition":
            self._add(s, {"type": "notice", "level": "warn",
                          "text": "The model kept repeating itself, so Kopernikus stopped this "
                                  "reply. Send “continue” or put the request differently."})
            run.outcome = "stopped"
            return False
        calls = d.parse(parts["tool"], TOOLS)
        if not calls:
            if res["finish_reason"] == "length":
                self._add(s, {"type": "notice", "level": "warn",
                              "text": "The answer was cut off at the length limit."})
            return False
        for call in calls:
            self._tool(s, run, ws, call)
        s.updated = _now()
        self._save(s)
        if run.repeats >= MAX_REPEATS and not run.outcome:
            self._add(s, {"type": "notice", "level": "warn",
                          "text": "The model kept making the same tool call, so Kopernikus "
                                  "stopped this turn. Tell it what to do next."})
            run.outcome = "stopped"
        return not run.stop

    def _tool(self, s: Session, run: Run, ws: Workspace, call: dict):
        name, args = call.get("name"), call.get("arguments") or {}
        if run.abandoned:
            raise Cancelled()
        item = self._add(s, {"type": "tool", "name": name or "?", "args": args, "status": "pending"})
        key = json.dumps([name, args], sort_keys=True, default=str)
        ran = False
        if run.stop:
            result = ToolResult("Skipped: the user stopped the run.", ok=False)
            self._patch(s, item, status="denied", detail="Stopped")
        elif run.interrupt:
            result = ToolResult("Skipped: the user sent a new message, which comes next.", ok=False)
            self._patch(s, item, status="denied", detail="Skipped: a new message came first")
        elif run.outcome == "declined":
            result = ToolResult("Skipped: the user declined an earlier step.", ok=False)
            self._patch(s, item, status="denied", detail="Skipped")
        elif call.get("error"):
            result = ToolResult(f"Error: {call['error']}. Use the documented tool call format.",
                                ok=False)
            self._patch(s, item, status="error", detail=call["error"])
        elif run.repeated(key):
            run.repeats += 1
            result = ToolResult(REPEAT_NOTE, ok=False)
            self._patch(s, item, status="denied", detail="Skipped: the same call again")
        else:
            result = None
            d = policy.decide(name, args, s.settings.get("approval", "ask"), self.cfg, s.allowed,
                              ws.root)
            sandbox = d.get("sandbox") if self.cfg.get("sandbox", True) else None
            if d["decision"] == "ask":
                preview = preview_edit(ws, name, args) if name in EDITS else {}
                decision = self._ask(s, run, item, d["reasons"], d["allow_label"], preview)
                if decision == "always" and d["allow_key"] and d["allow_key"] not in s.allowed:
                    s.allowed.append(d["allow_key"])
                if decision in ("deny", "skip", "stop", "interrupt"):
                    result = self._declined(s, run, item, decision)
                sandbox = None          # the user saw this command and allowed it
            if result is None:
                result = self._execute(s, run, ws, item, name, args, sandbox)
                if result.display.get("sandbox_blocked") and not run.halted():
                    result = self._escalate(s, run, ws, item, name, args, sandbox, result)
                ran = True
        if ran:
            digest = hashlib.sha1(str(result.content).encode()).hexdigest()
            run.calls = run.calls[-7:] + [(key, digest)]
        s.messages.append({"role": "tool", "content": result.content, "tool": name, "args": args})

    def _ask(self, s: Session, run: Run, item: dict, reasons, allow_label, extra: dict) -> str:
        """Show an approval card on `item` and wait for the user's answer."""
        self._patch(s, item, status="approval", reasons=reasons or None, allow_label=allow_label,
                    **extra)
        self._set_run(s, run, state="running", phase="approval")
        if s.kind == "agent":
            s.status = "waiting"
            self._publish_meta(s)
            if self.cfg.get("notify", True) and time.time() - self._last_notice > 60:
                self._last_notice = time.time()
                notify("Kopernikus", f"{s.title.split(' · ')[0]} needs your approval.")
        decision = run.wait_decision(item["id"])
        if s.kind == "agent" and not run.stop:
            s.status = "running"
            self._publish_meta(s)
        return decision

    def _declined(self, s: Session, run: Run, item: dict, decision: str) -> ToolResult:
        if decision == "deny":
            # As in Codex: a "no" ends the turn and the user says what to do instead,
            # rather than the model trying one workaround after another.
            run.outcome = "declined"
            msg = ("The user declined this action and stopped the turn to tell you what to do "
                   "instead. Do not try it again unless they ask for it.")
        elif decision == "skip":
            msg = ("The user declined this action. Do not repeat it or work around it. "
                   "Continue without it if you can; otherwise say what you wanted to do.")
        elif decision == "interrupt":
            msg = "Not run: the user sent a new message instead of answering. Read it first."
        else:
            msg = "Skipped: the user stopped the run."
        detail = {"stop": "Stopped", "interrupt": "Skipped: a new message came first"}.get(decision, "Declined")
        self._patch(s, item, status="denied", detail=detail)
        return ToolResult(msg, ok=False)

    def _execute(self, s: Session, run: Run, ws: Workspace, item: dict, name, args, sandbox):
        self._patch(s, item, status="running")
        self._set_run(s, run, state="running", phase="tool", tool=name)
        result = run_tool(ws, name, args, run.halted, sandbox=sandbox)
        if run.abandoned:
            raise Cancelled()
        self._patch(s, item, status="done" if result.ok else "error", **result.display)
        return result

    def _escalate(self, s: Session, run: Run, ws: Workspace, item: dict, name, args, sandbox,
                  blocked: ToolResult) -> ToolResult:
        """The sandbox stopped a command: ask whether it may run without the sandbox."""
        what = ("write outside the project folder" if sandbox == "write"
                else "write files or use the network")
        decision = self._ask(s, run, item, [f"The sandbox stopped it: it tried to {what}. "
                                            "Run it without the sandbox?"], None, {})
        if decision in ("allow", "always"):
            return self._execute(s, run, ws, item, name, args, None)
        self._patch(s, item, status="denied", detail="Blocked by the sandbox")
        if decision == "deny":          # the user gets the word, as with any other "no"
            run.outcome = "declined"
            then = "and stopped the turn to tell you what to do instead."
        else:
            then = "- work inside the project folder, or tell the user what you need."
        return ToolResult(f"{blocked.content}\n\n[The sandbox blocked this command: it may not {what}. "
                          f"The user did not allow running it without the sandbox {then}]", ok=False)

    # ------------------------------------------------------------------ compaction

    def _counter(self, seed: list, prio: int):
        cache = dict(zip(seed, self.engine.count_texts(seed, priority=prio)))

        def count(text):
            text = text or ""
            if text not in cache:
                cache[text] = self.engine.count_texts([text], priority=prio)[0]
            return cache[text]
        return count

    def _plan_compaction(self, s: Session, messages: list, should_stop, prio: int,
                         manual: bool = False) -> dict | None:
        """Work out a smaller version of `messages`; see compaction.py for the strategy.
        Returns None when nothing would be gained."""
        limit = self.cfg["max_context"]
        before = self.engine.count_tokens(messages, TOOLS, False, priority=prio)
        target = int(limit * COMPACT_TARGET)
        keep = int(limit * KEEP_RECENT)
        if manual:
            target = min(target, int(before * 0.5))
            keep = min(keep, int(before * 0.2))
        count = self._counter([m.get("content") or "" for m in messages], prio)
        msgs, _, cleared = compaction.clear_outputs(messages, count, before, target, keep)
        after = self.engine.count_tokens(msgs, TOOLS, False, priority=prio)
        # output the model has not read yet stays; only the rest has to fit the target
        fresh = sum(count(msgs[i]["content"]) for i in compaction.unseen(msgs))
        goal = min(target + fresh, int(limit * FIT_AFTER))
        mode, summary = "cleared", None
        if after - fresh > target * 1.15:
            base = messages if before + 2500 < limit else msgs
            room = limit - 1800          # the prompt and the summary itself need room too
            size = self.engine.count_tokens(base, TOOLS, False, priority=prio)
            if size > room:              # unread output alone can be too large: shorten it first
                base, _ = compaction.trim_largest(base, count, size, room)
            request = base + [{"role": "user", "content": compaction.SUMMARY_PROMPT}]
            try:
                res = self.engine.generate(
                    s.id, request, TOOLS,
                    {"thinking": False, "max_tokens": 1200, "temperature": 0.3, "no_cache": True,
                     "priority": prio},
                    lambda piece: None, should_stop)
                if res["stopped"]:
                    raise Cancelled()
                summary = compaction.clean_summary(res)
            except (ContextFull, NeedsCompaction):
                summary = ""             # still too large: a summary without the model
            if len(summary) < 200:
                summary = compaction.fallback_summary(messages)
            msgs = compaction.rebuild(msgs, summary, count, keep)
            after = self.engine.count_tokens(msgs, TOOLS, False, priority=prio)
            mode = "summary"
        if after > goal * 1.15:
            msgs, _ = compaction.trim_largest(msgs, count, after, goal)
            after = self.engine.count_tokens(msgs, TOOLS, False, priority=prio)
        if after >= before:
            return None
        return {"messages": msgs, "before": before, "after": after, "mode": mode,
                "cleared": cleared, "summary": summary}

    def _commit_compaction(self, s: Session, plan: dict, ch: Channel):
        with ch.cond:
            s.messages = plan["messages"]
            s.context_tokens = plan["after"]
            s.compactions += 1
        log.info("compacted %s: %d -> %d tokens (%s)", s.id, plan["before"], plan["after"],
                 plan["mode"])

    def _compact(self, s: Session, run: Run, manual: bool = False):
        """Compact while a run waits for room (automatic) or on request (manual).
        Automatic compaction leaves no trace in the chat; the activity line shows it."""
        prio = 1 if s.kind == "agent" else 0
        self._set_run(s, run, state="running", phase="compact")
        plan = self._plan_compaction(s, list(s.messages), lambda: run.stop or run.abandoned,
                                     prio, manual)
        if run.abandoned:
            raise Cancelled()
        if plan is None:
            if manual:
                self._add(s, {"type": "notice", "level": "info",
                              "text": "The context is already as small as it gets."})
            return
        self._commit_compaction(s, plan, self.channel(s.id))
        self.engine.drop_session(s.id)
        if manual:
            self._add(s, {"type": "notice", "level": "info",
                          "text": f"Context compacted from {plan['before']:,} to "
                                  f"{plan['after']:,} tokens."})
        self._save(s)
        self._publish_meta(s)

    # ------------------------------------------------------------------ background work

    def warm(self):
        """The user is about to chat: load the model and prepare the shared prompt."""
        sample = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": "Hi"}]
        self.engine.warm(sample, TOOLS, effort=config.effort_of(self.cfg))

    def _after_turn(self, s: Session, tidy: bool = True):
        """Background work after a turn, one job after the other so they never make each
        other give way: name a new chat, then (after a finished turn) tidy a large one."""
        if self._wants_title(s):
            threading.Thread(target=self._title_then_tidy, args=(s, tidy), daemon=True,
                             name=f"title-{s.id}").start()
        elif tidy:
            self._maybe_tidy(s)

    def _wants_title(self, s: Session) -> bool:
        if not self.cfg.get("auto_title", True) or s.kind != "chat" or s.id in self._titled:
            return False
        first = next((it for it in s.items if it.get("type") == "user"), None)
        return first is not None and s.title == first_line_title(first.get("text") or "")

    def _title_then_tidy(self, s: Session, tidy: bool):
        try:
            self._name_chat(s)
        except Exception:  # noqa: BLE001 - a chat without a model title is fine
            log.exception("could not name chat %s", s.id)
        if tidy:
            self._maybe_tidy(s)

    def _name_chat(self, s: Session):
        """Let the model name the chat in a few words, like Codex does. Runs while the
        user reads; gives way at once when the user (or anyone else) needs the model, and
        never replaces a title the user has set."""
        self._titled.add(s.id)
        items = list(s.items)
        first = next(it for it in items if it.get("type") == "user")
        answer = next((it["text"] for it in reversed(items)
                       if it.get("type") == "assistant" and it.get("text")), "")
        auto = s.title
        prompt = TITLE_PROMPT.format(request=(first.get("text") or "").strip()[:800] or "(an image)",
                                     answer=answer.strip()[:400])
        res = self.engine.generate(
            f"{s.id}~title", [{"role": "user", "content": prompt}], None,
            {"thinking": False, "max_tokens": 24, "temperature": 0.2, "no_cache": True,
             "priority": BACKGROUND},
            lambda piece: None,
            lambda: s.deleted or s.id in self._runs or self.engine.others_waiting())
        if res.get("stopped"):
            self._titled.discard(s.id)      # try again after the next turn
            return
        title = clean_title(dialects.split_result(res)["text"])
        ch = self.channel(s.id)
        with ch.cond:
            if not title or s.deleted or s.title != auto:
                return
            s.title = title
            ch.publish({"type": "session", "meta": s.meta()})
        self._save(s)

    def _maybe_tidy(self, s: Session):
        """After a run, compact a large chat in the background while the user reads, and
        prepare its cache, so the next message starts small and fast. If the user writes
        before it is done, the work is dropped and nothing changes."""
        if not self.cfg.get("auto_compact", True) or not hasattr(self.engine, "prewarm"):
            return
        if (s.context_tokens or 0) < self.cfg["max_context"] * IDLE_COMPACT_AT:
            return
        with self._lock:
            if s.id in self._tidying or s.id in self._runs:
                return
            self._tidying.add(s.id)
        threading.Thread(target=self._tidy, args=(s,), daemon=True, name=f"tidy-{s.id}").start()

    def _tidy(self, s: Session):
        key = f"{s.id}~tidy"
        staged = False
        try:
            time.sleep(self.cfg.get("tidy_delay", 2.0))
            msgs0, n0 = s.messages, len(s.messages)

            def changed():
                return (s.deleted or s.id in self._runs or s.messages is not msgs0
                        or len(s.messages) != n0)

            def stop():
                return changed() or self.engine.others_waiting()

            if stop():
                return
            plan = self._plan_compaction(s, list(msgs0), stop, BACKGROUND)
            if plan is None or stop():
                return
            staged = self.engine.prewarm(key, plan["messages"], TOOLS, effort=config.effort_of(s.settings))
            if not staged:
                return
            ch = self.channel(s.id)     # (takes self._lock, so not inside it)
            with self._lock:
                if changed():
                    return
                self._commit_compaction(s, plan, ch)
                staged = False          # the engine picks the staged cache up by itself
            self._save(s)
            self._publish_meta(s)
        except Cancelled:
            pass
        except Exception:  # noqa: BLE001 - housekeeping must never break a chat
            log.exception("background compaction of %s failed", s.id)
        finally:
            with self._lock:
                self._tidying.discard(s.id)
            if staged:
                self.engine.drop_session(key)
