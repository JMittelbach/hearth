"""The chat as the terminal UI sees it: a mirror of one session, built from the server's
events, and the rules for what goes to the scrollback and when."""
import time

from .tui_render import Renderer, split_blocks, tool_title

FINISHED = ("done", "error", "denied", "interrupted")


class Chat:
    """Session state from the event stream (sync, item, patch, delta, remove, run, session, queue)."""

    def __init__(self):
        self.session = None
        self.items = []
        self.index = {}
        self.queue = []
        self.run = {"state": "idle"}
        self.seq = 0
        self.synced = False

    @property
    def busy(self) -> bool:
        return (self.run or {}).get("state") not in (None, "idle")

    def apply(self, ev: dict) -> str:
        t = ev.get("type")
        if t == "sync":
            self.session = ev.get("session")
            self.items = [dict(i) for i in ev.get("items") or []]
            self.index = {i["id"]: i for i in self.items}
            self.queue = list(ev.get("queue") or [])
            self.run = ev.get("run") or {"state": "idle"}
            self.seq = ev.get("seq", 0)
            self.synced = True
        elif t == "item":
            it = dict(ev.get("item") or {})
            if "id" not in it:
                return t
            old = self.index.get(it["id"])
            if old is not None:
                old.clear()
                old.update(it)
            else:
                self.items.append(it)
                self.index[it["id"]] = it
        elif t == "patch":
            it = self.index.get(ev.get("id"))
            if it is not None:
                for k, v in (ev.get("patch") or {}).items():
                    if v is None:
                        it.pop(k, None)
                    else:
                        it[k] = v
        elif t == "delta":
            it = self.index.get(ev.get("id"))
            if it is not None:
                f = ev.get("field") or "text"
                it[f] = (it.get(f) or "") + (ev.get("text") or "")
        elif t == "remove":
            it = self.index.pop(ev.get("id"), None)
            if it is not None:
                self.items.remove(it)
        elif t == "run":
            self.run = {k: v for k, v in ev.items() if k != "type"}
        elif t == "session":
            self.session = ev.get("meta") or self.session
        elif t == "queue":
            self.queue = list(ev.get("queue") or [])
        return t

    def approval(self):
        """The first tool call that waits for the user's decision."""
        return next((i for i in self.items if i.get("type") == "tool" and i.get("status") == "approval"), None)

    def last_user(self):
        return next((i for i in reversed(self.items) if i.get("type") == "user"), None)

    def turn(self) -> list:
        """Items since the last user message."""
        for k in range(len(self.items) - 1, -1, -1):
            if self.items[k].get("type") == "user":
                return self.items[k + 1:]
        return list(self.items)

    def streaming(self):
        it = next((i for i in reversed(self.items) if i.get("type") == "assistant"), None)
        return it if it and it.get("streaming") else None


class Printer:
    """Turns chat changes into scrollback text. Items print in order and only once: user
    messages at once, assistant text block by block as blocks finish, tool calls when they
    are done. Compaction is never shown."""

    def __init__(self, chat: Chat, r: Renderer, workspace: str, clock=time.monotonic):
        self.chat, self.r, self.ws = chat, r, workspace
        self.clock = clock
        self.done = set()
        self.offset = {}       # assistant item id -> characters of its text already printed
        self.blocks = {}       # assistant item id -> number of blocks printed
        self.think = {}        # assistant item id -> [first thinking seen, first text seen]
        self.was_busy = False
        self.ended_turn = None # last user message whose turn was summed up
        self.history = False   # True while replaying an existing chat (no timings)

    def replay(self, limit=60) -> str:
        """Print an existing chat after /resume: its last `limit` items."""
        items = self.chat.items
        out = []
        if len(items) > limit:
            for it in items[:-limit]:
                self.done.add(it["id"])
            n = sum(1 for it in items[:-limit] if it.get("type") in ("user", "assistant"))
            if n:
                out.append(self.r.note(f"{n} earlier messages not shown", "info"))
        self.history = True
        out.append(self.catch_up())
        self.history = False
        self.was_busy = self.chat.busy
        last = self.chat.last_user()
        if last is not None and not self.chat.busy:
            self.ended_turn = last["id"]
        return "".join(out)

    def catch_up(self) -> str:
        out = []
        for it in self.chat.items:
            if it["id"] in self.done:
                continue
            text, finished = self._item(it)
            out.append(text)
            if not finished:
                break
            self.done.add(it["id"])
        return "".join(out)

    def after(self) -> str:
        """Call after every applied event: returns what to print."""
        out = self.catch_up()
        busy = self.chat.busy
        if self.was_busy and not busy:
            out += self.turn_end()
        self.was_busy = busy
        return out

    def turn_end(self) -> str:
        user = self.chat.last_user()
        if user is None or user["id"] == self.ended_turn:
            return ""                  # e.g. a manual compaction: no new answer to sum up
        self.ended_turn = user["id"]
        turn = self.chat.turn()
        out = ""
        outcome = (user or {}).get("outcome")
        if outcome == "stopped" and not any(i.get("stopped") for i in turn if i.get("type") == "assistant"):
            out += self.r.interrupted("Interrupted · what should Kopernikus do instead?")
        stats = next((i["stats"] for i in reversed(turn) if i.get("type") == "assistant" and i.get("stats")), None)
        if stats and outcome in ("done", None):
            secs = None
            if user and user.get("ended") and user.get("time"):
                secs = max(0.0, float(user["ended"]) - float(user["time"]))
            out += self.r.stats(stats, secs)
        return out

    def partial(self):
        """(text, first) of the streaming answer that is not printed yet, for the live area."""
        it = self.chat.streaming()
        if not it or it["id"] in self.done:
            return None
        text = (it.get("text") or "")[self.offset.get(it["id"], 0):]
        if not text.strip():
            return None
        return text, self.blocks.get(it["id"], 0) == 0

    # -- items

    def _item(self, it: dict):
        kind = it.get("type")
        if kind == "user":
            return self.r.user(it.get("text") or "", steered=bool(it.get("steered")),
                               images=it.get("images"), files=it.get("files")), True
        if kind == "assistant":
            return self._assistant(it)
        if kind == "tool":
            if it.get("status") in FINISHED:
                return self.r.tool(it, self.ws), True
            return "", False
        if kind == "notice":
            return self.r.note(it.get("text") or "", it.get("level") or "info"), True
        return "", True          # compaction and anything unknown: nothing to show

    def _assistant(self, it: dict):
        iid = it["id"]
        text = it.get("text") or ""
        out = ""
        if not self.history:
            now = self.clock()
            t = self.think.get(iid)
            if it.get("thinking") and t is None:
                t = self.think[iid] = [now, None]
            if t and t[1] is None and (text or not it.get("streaming")):
                t[1] = now
                out += self.r.thought(t[1] - t[0])
        off = self.offset.get(iid, 0)
        if it.get("streaming"):
            blocks, used = split_blocks(text[off:])
            for b in blocks:
                out += self.r.markdown(b, first=self.blocks.get(iid, 0) == 0)
                self.blocks[iid] = self.blocks.get(iid, 0) + 1
            self.offset[iid] = off + used
            return out, False
        rest = text[off:]
        if rest.strip():
            out += self.r.markdown(rest, first=self.blocks.get(iid, 0) == 0)
            self.blocks[iid] = self.blocks.get(iid, 0) + 1
        self.offset[iid] = len(text)
        if it.get("stopped"):
            out += self.r.interrupted()
        return out, True


class ExecPrinter:
    """For `kop exec`: each step as one dim line on stderr, the final answer on stdout."""

    def __init__(self, chat: Chat, workspace: str, err, out, color_err=False):
        self.chat, self.ws = chat, workspace
        self.err, self.out = err, out
        self.color = color_err
        self.done = set()
        self.pending_text = None     # the latest answer text; final unless a step follows

    def step(self, s: str):
        self.err.write((f"\x1b[2m{s}\x1b[0m" if self.color and s else s) + "\n")
        self.err.flush()

    def feed(self):
        for it in self.chat.items:
            if it["id"] in self.done:
                continue
            kind = it.get("type")
            if kind == "assistant":
                if it.get("streaming"):
                    return
                text = (it.get("text") or "").strip()
                if text:
                    self._flush_pending()
                    self.pending_text = text
            elif kind == "tool":
                self._flush_pending()          # a step follows, so that text was not the answer
                if it.get("status") not in FINISHED:
                    return
                self.step(self.tool_line(it))
            elif kind == "notice":
                self._flush_pending()
                self.step(("✗ " if it.get("level") == "error" else "⚠ ") + (it.get("text") or ""))
            self.done.add(it["id"])

    def _flush_pending(self):
        if self.pending_text:
            for line in self.pending_text.splitlines():
                self.step("  " + line if line.strip() else "")
            self.pending_text = None

    def tool_line(self, it: dict) -> str:
        verb, target, extra = tool_title(it, self.ws)
        status = it.get("status")
        bits = [f"● {verb} {target}" + (f" {extra}" if extra else "")]
        if status == "denied":
            bits.append(it.get("detail") or "Declined")
        elif status == "error":
            msg = (it.get("output") or it.get("detail") or "failed").strip().splitlines()
            bits.append(msg[-1] if msg else "failed")
        elif it.get("name") == "run_command":
            bits.append(it.get("detail") or "")
        elif it.get("detail") and it.get("name") not in ("edit_file", "write_file"):
            bits.append(it["detail"])
        return " · ".join(b for b in bits if b)

    def finish(self) -> str:
        """Print the final answer to stdout and return it."""
        text = self.pending_text or ""
        self.pending_text = None
        if text:
            self.out.write(text + "\n")
            self.out.flush()
        return text
