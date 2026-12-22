"""Sessions, the agent loop, and the event stream the UI listens to.

A session keeps two parallel histories:
  messages  exactly what the model sees (raw outputs, so prompts stay cache-friendly)
  items     what the UI shows (user message, assistant message, tool call, notice,
            compaction)
Every change to items is also published as an event on the session's channel.

Sessions are chats (kind "chat") or agent runs (kind "agent"). Messages sent while a
session is working wait in its queue. "Send now" (steering) delivers a queued message
at the next step boundary without stopping the run; otherwise the queue is sent one
by one after the run finishes.
"""
import json
import logging
import os
import platform
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import compaction, config, gitops, policy
from .agents import AgentStore, is_due
from .engine import Cancelled, ContextFull, NeedsCompaction
from .streamparse import StreamSplitter, parse_tool_calls, split_output
from .tools import EDITS, TOOLS, ToolResult, Workspace, preview_edit, run_tool

log = logging.getLogger("hearth.agent")
NEW_TITLE = "New chat"
COMPACT_TARGET = 0.35      # after compaction, the prompt should fill at most this share
KEEP_RECENT = 0.12         # most recent tool output kept verbatim, as a share of the window
FIT_AFTER = 0.7            # unread tool output is trimmed if the prompt would still exceed this

SYSTEM_PROMPT = """You are Hearth, a coding agent that runs entirely on the user's Mac. You help with software tasks in the workspace folder below: understanding code, fixing bugs, writing features, running tests.

How you work:
- Explore before you change anything: use list_dir, find_files, grep and read_file. Read the specific lines you need.
- Make small, focused edits with edit_file and keep the file's existing style. Use write_file only for new files or complete rewrites.
- Change files only with edit_file or write_file, never with sed, awk, perl, echo or other shell commands.
- After changing code, check it: run the tests or the relevant command with run_command when possible.
- If a tool returns an error, read it carefully and change your approach instead of repeating the same call.
- Never run destructive commands (deleting files, git reset --hard, force-push) unless the user explicitly asks for it. Some commands always need the user's approval; if one is declined, find another way or ask.
- Use git for version control only when the user asks for it (commits, branches).
- When you are done, give a short summary of what you did. Do not repeat file contents the user already sees in the tool output.
- Answer in the language the user writes in. Be concise.

Environment:
- Workspace: {workspace}
- macOS {macos}, shell zsh with BSD tools (no GNU options such as `cat -A` or `sed -i` without a suffix); use python3
- Git: {git}
- Date: {date}

Top level of the workspace:
{listing}"""

AGENT_NOTE = """

You are running as an autonomous agent: nobody is watching, and nobody can answer questions until you are done. Work through the task on your own, make reasonable assumptions and note them. When you are finished, end with a short report for the user: what you did, which files changed, and anything that needs their attention."""


class Busy(Exception):
    pass


class NotFound(Exception):
    pass


def _now() -> float:
    return round(time.time(), 3)


def _top_level(root: Path) -> str:
    try:
        entries = sorted(root.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except OSError:
        return "(not readable)"
    names = [e.name + ("/" if e.is_dir() else "") for e in entries
             if e.name not in {".git", ".DS_Store"}][:80]
    return "\n".join(names) or "(empty)"


def notify(title: str, body: str):
    """A macOS notification (used for agents, which work while nobody watches)."""
    def q(t):
        return '"' + t.replace("\\", "\\\\").replace('"', '\\"') + '"'
    try:
        subprocess.Popen(["osascript", "-e", f"display notification {q(body)} with title {q(title)}"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


class Session:
    FIELDS = ("id", "kind", "agent_id", "title", "workspace", "created", "updated", "settings",
              "allowed", "messages", "items", "next_id", "context_tokens", "queue", "status",
              "compactions", "started", "finished")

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

    @classmethod
    def new(cls, workspace: Path, settings: dict, kind="chat", agent_id=None, title=NEW_TITLE,
            extra_system="") -> "Session":
        branch = gitops.current_branch(workspace)
        git = f"repository, branch {branch}" if branch else "not a git repository"
        system = SYSTEM_PROMPT.format(workspace=workspace, macos=platform.mac_ver()[0],
                                      date=datetime.now().strftime("%Y-%m-%d"), git=git,
                                      listing=_top_level(workspace)) + extra_system
        now = _now()
        return cls({"id": uuid.uuid4().hex[:12], "kind": kind, "agent_id": agent_id,
                    "title": title, "workspace": str(workspace), "created": now, "updated": now,
                    "settings": settings, "messages": [{"role": "system", "content": system}]})

    @property
    def path(self) -> Path:
        return config.SESSIONS_DIR / f"{self.id}.json"

    def to_json(self) -> dict:
        return {k: getattr(self, k) for k in self.FIELDS}

    def meta(self) -> dict:
        return {"id": self.id, "kind": self.kind, "agent_id": self.agent_id, "title": self.title,
                "workspace": self.workspace, "created": self.created, "updated": self.updated,
                "settings": self.settings, "context_tokens": self.context_tokens,
                "status": self.status, "queued": len(self.queue), "compactions": self.compactions,
                "started": self.started, "finished": self.finished}

    def save(self, data: str | None = None):
        """Write the session file. Pass `data` when it was serialized under a lock."""
        if data is None:
            data = json.dumps(self.to_json(), ensure_ascii=False)
        with self._write_lock:
            config.SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(f".{threading.get_ident()}.tmp")
            tmp.write_text(data)
            os.replace(tmp, self.path)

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


class Run:
    def __init__(self, max_steps=None):
        self.stop = False
        self.max_steps = max_steps
        self.outcome = None
        self.turn = None          # the user item that started the current turn
        self.state = {"state": "running", "phase": "start"}
        self._cond = threading.Condition()
        self._decisions = {}

    def request_stop(self):
        with self._cond:
            self.stop = True
            self._cond.notify_all()

    def decide(self, item_id: str, decision: str):
        with self._cond:
            self._decisions[item_id] = decision
            self._cond.notify_all()

    def wait_decision(self, item_id: str) -> str:
        with self._cond:
            self._cond.wait_for(lambda: item_id in self._decisions or self.stop)
            return self._decisions.get(item_id, "stop")


class Hub:
    def __init__(self, engine, cfg: dict, agents: AgentStore | None = None):
        self.engine, self.cfg = engine, cfg
        self.agents = agents or AgentStore()
        self._lock = threading.Lock()
        self._sessions: dict[str, Session] = {}
        self._channels: dict[str, Channel] = {}
        self._runs: dict[str, Run] = {}
        self._agent_slot = threading.Semaphore(1)   # one agent run at a time
        self._last_notice = 0.0

    # ------------------------------------------------------------------ sessions

    def list_sessions(self) -> list:
        config.SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
        out = []
        for p in config.SESSIONS_DIR.glob("*.json"):
            sid = p.stem
            try:
                s = self.get(sid)
            except NotFound:
                continue
            m = s.meta()
            run = self._runs.get(sid)
            m["running"] = run is not None
            m["phase"] = run.state.get("phase") if run else None
            out.append(m)
        return sorted(out, key=lambda m: m["updated"], reverse=True)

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
            p = config.SESSIONS_DIR / f"{sid}.json"
            if not sid.isalnum() or not p.exists():
                raise NotFound(sid)
            try:
                s = Session(json.loads(p.read_text()))
            except (OSError, ValueError) as e:
                raise NotFound(sid) from e
            s.recover()
            self._sessions[sid] = s
            return s

    def create(self, workspace: str, kind="chat", agent_id=None, title=NEW_TITLE, settings=None,
               extra_system="") -> Session:
        root = Path(workspace or "").expanduser()
        if not workspace or not root.is_dir():
            raise ValueError(f"Folder not found: {workspace}")
        settings = settings or {"thinking": self.cfg["thinking"], "approval": self.cfg["approval"]}
        s = Session.new(root.resolve(), settings, kind=kind, agent_id=agent_id, title=title,
                        extra_system=extra_system)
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
                if "thinking" in settings:
                    s.settings["thinking"] = bool(settings["thinking"])
                if settings.get("approval") in ("ask", "edits", "all"):
                    s.settings["approval"] = settings["approval"]
            ch.publish({"type": "session", "meta": s.meta()})
        self._save(s)
        return s

    def delete(self, sid: str):
        if sid in self._runs:
            raise Busy("This chat is still working. Stop it first.")
        s = self.get(sid)
        s.path.unlink(missing_ok=True)
        with self._lock:
            self._sessions.pop(sid, None)
        self.engine.drop_session(sid)

    def channel(self, sid: str) -> Channel:
        with self._lock:
            return self._channels.setdefault(sid, Channel())

    def _save(self, s: Session):
        ch = self.channel(s.id)
        with ch.cond:
            data = json.dumps(s.to_json(), ensure_ascii=False)
        s.save(data)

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

    def send(self, sid: str, text: str, mode: str = "auto") -> dict:
        """Start a run, or queue the message if one is running. mode: auto | queue | steer."""
        text = (text or "").strip()
        if not text:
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
                with ch.cond:
                    s.queue.append(queued)
        if queued is None:
            self._spawn(s, run, text)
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
        self._publish_queue(s)
        self._save(s)
        if action == "send" and not running:
            return self.send(sid, item["text"])
        return {"ok": True}

    def stop(self, sid: str):
        run = self._runs.get(sid)
        if run:
            run.request_stop()

    def approve(self, sid: str, item_id: str, decision: str):
        if decision not in ("allow", "always", "deny"):
            raise ValueError("decision must be allow, always or deny")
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
                raise Busy("Hearth is working in this chat. Try again when it is done.")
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
                self._save(s)
                with self._lock:
                    self._runs.pop(s.id, None)
                self._set_run(s, run, state="idle")
                self._publish_meta(s)

        threading.Thread(target=work, daemon=True, name=f"compact-{sid}").start()

    # ------------------------------------------------------------------ agents

    def run_agent(self, agent_id: str, trigger: str = "manual") -> Session:
        a = self.agents.get(agent_id)
        stamp = datetime.now().strftime("%b %-d, %H:%M")
        s = self.create(a["workspace"], kind="agent", agent_id=a["id"], title=f"{a['name']} · {stamp}",
                        settings={"thinking": a.get("thinking", False), "approval": a.get("mode", "all")},
                        extra_system=AGENT_NOTE)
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
                "limit": "Paused at its step limit."}.get(s.status, s.status or "")
        changed = len({it.get("path") for it in s.items
                       if it.get("type") == "tool" and it.get("name") in EDITS and it.get("status") == "done"})
        if changed and s.status == "done":
            text = f"Finished. {changed} file{'s' if changed != 1 else ''} changed."
        notify(f"Hearth: {name}", text)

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

    def _set_run(self, s, run: Run, **state):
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

    def _spawn(self, s: Session, run: Run, text: str):
        threading.Thread(target=self._run, args=(s, run, text), daemon=True,
                         name=f"run-{s.id}").start()

    def _wait_for_agent_slot(self, s: Session, run: Run) -> bool:
        self._set_run(s, run, state="running", phase="queued")
        while not self._agent_slot.acquire(timeout=0.5):
            if run.stop:
                return False
        return True

    def _run(self, s: Session, run: Run, text: str):
        agent = s.kind == "agent"
        outcome, slot = "done", False
        try:
            if agent:
                slot = self._wait_for_agent_slot(s, run)
                if not slot:
                    outcome = "stopped"
                    return
                s.status, s.started = "running", _now()
            run.turn = self._add(s, {"type": "user", "text": text, "time": _now()})
            s.messages.append({"role": "user", "content": text})
            if s.title == NEW_TITLE:
                first = text.strip().splitlines()[0]
                s.title = first[:60] + ("…" if len(first) > 60 else "")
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
                    break
                if run.stop:
                    outcome = "stopped"
                    break
                if not more and not self._has_steered(s):
                    break
        except Exception as e:  # noqa: BLE001 - shown to the user
            log.exception("run failed")
            outcome = "failed"
            self._add(s, {"type": "notice", "level": "error", "text": f"Error: {e}"})
        finally:
            if slot:
                self._agent_slot.release()
            if run.turn is not None:
                self._patch(s, run.turn, ended=_now(), outcome=outcome)
            s.updated = _now()
            if agent:
                s.status, s.finished = outcome, _now()
            ch = self.channel(s.id)
            nxt = None
            with self._lock:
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
                    self.send(s.id, nxt["text"])
                except Exception:  # noqa: BLE001
                    log.exception("could not send queued message")

    def _has_steered(self, s) -> bool:
        with self._lock:
            return any(q.get("steer") for q in s.queue)

    def _deliver_steered(self, s, run=None):
        ch = self.channel(s.id)
        with self._lock, ch.cond:
            steered = [q for q in s.queue if q.get("steer")]
            if steered:
                s.queue = [q for q in s.queue if not q.get("steer")]
        for q in steered:
            if run is not None and run.turn is not None:
                self._patch(s, run.turn, ended=_now())
            item = self._add(s, {"type": "user", "text": q["text"], "time": _now(), "steered": True})
            if run is not None:
                run.turn = item
            s.messages.append({"role": "user", "content": q["text"]})
        if steered:
            self._publish_queue(s)
            self._save(s)

    def _step(self, s: Session, run: Run, ws: Workspace) -> bool:
        """One model call plus the tool calls it asks for. Returns True to continue."""
        thinking = bool(s.settings.get("thinking"))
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
            splitter = StreamSplitter(thinking)
            started = [False]

            def on_progress(done, total):
                self._set_run(s, run, state="running", phase="prefill", done=done, total=total)

            def on_text(piece):
                if not started[0]:
                    started[0] = True
                    self._set_run(s, run, state="running", phase="generate")
                for kind, t in splitter.feed(piece):
                    if kind != "tool":
                        self._delta(s, item, kind, t)
                    elif run.state.get("phase") != "tool_call":
                        self._set_run(s, run, state="running", phase="tool_call")

            try:
                res = self.engine.generate(
                    s.id, s.messages, TOOLS,
                    {"thinking": thinking, "on_progress": on_progress, "priority": prio,
                     "compact_at": None if compacted else compact_at},
                    on_text, lambda: run.stop)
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

        raw = res["text"]
        s.messages.append({"role": "assistant", "content": raw})
        parts = split_output(raw, thinking)
        s.context_tokens = res["stats"]["context_tokens"]
        self._patch(s, item, thinking=parts["thinking"], text=parts["text"], streaming=None,
                    stats=res["stats"], stopped=True if res["stopped"] else None)
        if not parts["thinking"] and not parts["text"] and not res["stopped"]:
            self._remove(s, item)
        if res["stopped"]:
            return False
        calls = parse_tool_calls(parts["tool"])
        if not calls:
            if res["finish_reason"] == "length":
                self._add(s, {"type": "notice", "level": "warn",
                              "text": "The answer was cut off at the length limit."})
            return False
        for call in calls:
            self._tool(s, run, ws, call)
        s.updated = _now()
        self._save(s)
        return not run.stop

    def _tool(self, s: Session, run: Run, ws: Workspace, call: dict):
        name, args = call.get("name"), call.get("arguments") or {}
        item = self._add(s, {"type": "tool", "name": name or "?", "args": args, "status": "pending"})
        if run.stop:
            result = ToolResult("Skipped: the user stopped the run.", ok=False)
            self._patch(s, item, status="denied", detail="Stopped")
        elif call.get("error"):
            result = ToolResult(f"Error: {call['error']}. Use the documented tool call format.",
                                ok=False)
            self._patch(s, item, status="error", detail=call["error"])
        else:
            result = None
            d = policy.decide(name, args, s.settings.get("approval", "ask"), self.cfg, s.allowed,
                              ws.root)
            if d["decision"] == "ask":
                preview = preview_edit(ws, name, args) if name in EDITS else {}
                self._patch(s, item, status="approval", reasons=d["reasons"] or None,
                            allow_label=d["allow_label"], **preview)
                self._set_run(s, run, state="running", phase="approval")
                if s.kind == "agent":
                    s.status = "waiting"
                    self._publish_meta(s)
                    if self.cfg.get("notify", True) and time.time() - self._last_notice > 60:
                        self._last_notice = time.time()
                        notify("Hearth", f"{s.title.split(' · ')[0]} needs your approval.")
                decision = run.wait_decision(item["id"])
                if s.kind == "agent" and not run.stop:
                    s.status = "running"
                    self._publish_meta(s)
                if decision == "always" and d["allow_key"] and d["allow_key"] not in s.allowed:
                    s.allowed.append(d["allow_key"])
                if decision in ("deny", "stop"):
                    msg = ("The user declined this action. Do not repeat it or work around it. "
                           "Continue without it if you can; otherwise say what you wanted to do "
                           "and ask the user how to proceed." if decision == "deny"
                           else "Skipped: the user stopped the run.")
                    result = ToolResult(msg, ok=False)
                    self._patch(s, item, status="denied",
                                detail="Declined" if decision == "deny" else "Stopped")
            if result is None:
                self._patch(s, item, status="running")
                self._set_run(s, run, state="running", phase="tool", tool=name)
                result = run_tool(ws, name, args, lambda: run.stop)
                self._patch(s, item, status="done" if result.ok else "error", **result.display)
        s.messages.append({"role": "tool", "content": result.content, "tool": name, "args": args})

    # ------------------------------------------------------------------ compaction

    def _counter(self, seed: list, prio: int):
        cache = dict(zip(seed, self.engine.count_texts(seed, priority=prio)))

        def count(text):
            text = text or ""
            if text not in cache:
                cache[text] = self.engine.count_texts([text], priority=prio)[0]
            return cache[text]
        return count

    def _compact(self, s: Session, run: Run, manual: bool = False):
        """Shrink the model's view of the chat; see compaction.py for the strategy."""
        limit = self.cfg["max_context"]
        thinking = bool(s.settings.get("thinking"))
        prio = 1 if s.kind == "agent" else 0
        t0 = time.time()
        self._set_run(s, run, state="running", phase="compact")
        item = self._add(s, {"type": "compact", "status": "running", "time": _now()})
        try:
            before = self.engine.count_tokens(s.messages, TOOLS, thinking, priority=prio)
            target = int(limit * COMPACT_TARGET)
            keep = int(limit * KEEP_RECENT)
            if manual:
                target = min(target, int(before * 0.5))
                keep = min(keep, int(before * 0.2))
            count = self._counter([m.get("content") or "" for m in s.messages], prio)
            msgs, _, cleared = compaction.clear_outputs(s.messages, count, before, target, keep)
            after = self.engine.count_tokens(msgs, TOOLS, thinking, priority=prio)
            # output the model has not read yet stays; only the rest has to fit the target
            fresh = sum(count(msgs[i]["content"]) for i in compaction.unseen(msgs))
            goal = min(target + fresh, int(limit * FIT_AFTER))
            mode, summary = "cleared", None
            if after - fresh > target * 1.15:
                self._patch(s, item, phase="summary")
                base = s.messages if before + 2500 < limit else msgs
                request = base + [{"role": "user", "content": compaction.SUMMARY_PROMPT}]
                res = self.engine.generate(
                    s.id, request, TOOLS,
                    {"thinking": False, "max_tokens": 1500, "temperature": 0.3, "no_cache": True,
                     "priority": prio},
                    lambda piece: None, lambda: run.stop)
                if res["stopped"]:
                    raise Cancelled()
                summary = compaction.clean_summary(res["text"])
                if len(summary) < 200:
                    summary = compaction.fallback_summary(s.messages)
                msgs = compaction.rebuild(msgs, summary, count, keep)
                after = self.engine.count_tokens(msgs, TOOLS, thinking, priority=prio)
                mode = "summary"
            if after > goal * 1.15:
                msgs, _ = compaction.trim_largest(msgs, count, after, goal)
                after = self.engine.count_tokens(msgs, TOOLS, thinking, priority=prio)
            if after >= before:            # nothing gained: keep the chat as it was
                self._patch(s, item, status="done", before=before, after=before, mode="none",
                            cleared=0, seconds=round(time.time() - t0, 1), phase=None)
                return
            s.messages = msgs
            s.context_tokens = after
            s.compactions += 1
            self.engine.drop_session(s.id)
            self._patch(s, item, status="done", before=before, after=after, mode=mode,
                        cleared=cleared, summary=summary, seconds=round(time.time() - t0, 1),
                        phase=None)
            self._save(s)
            self._publish_meta(s)
            log.info("compacted %s: %d -> %d tokens (%s)", s.id, before, after, mode)
        except Cancelled:
            self._patch(s, item, status="error", error="Stopped", phase=None)
            raise
        except Exception as e:
            self._patch(s, item, status="error", error=str(e), phase=None)
            raise
