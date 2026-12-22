"""`kop exec "…"`: one request without the interactive UI. The final answer goes to stdout,
every step as a dim line to stderr, so it works in scripts and pipes."""
import os
import queue
import sys

from .tui_client import Api, ApiError, EventStream, base_url
from .tui_render import parse_mode
from .tui_state import Chat, ExecPrinter

EXIT = {"done": 0, "failed": 1, "limit": 3, "stopped": 130, "declined": 1}


def run_exec(cfg: dict, prompt: str, mode: str | None = None, yes: bool = False,
             workspace: str | None = None, err=None, out=None) -> int:
    from .cli import ensure_service
    err = err or sys.stderr
    out = out or sys.stdout
    color = hasattr(err, "isatty") and err.isatty() and not os.environ.get("NO_COLOR")
    ws = os.path.realpath(workspace or os.getcwd())
    if not prompt.strip():
        err.write('Nothing to do: give a prompt, e.g. kop exec "explain this project"\n')
        return 2
    api = Api(base_url(cfg))
    if ensure_service(cfg, api, quiet=True) is None:
        return 1
    try:
        meta = api.post("/api/sessions", {"workspace": ws})
        sid = meta["id"]
        approval = parse_mode(mode) if mode else None
        if approval and (meta.get("settings") or {}).get("approval") != approval:
            api.patch(f"/api/sessions/{sid}", {"settings": {"approval": approval}})
    except ApiError as e:
        err.write(f"✗ {e}\n")
        return 1
    events = queue.Queue()
    stream = EventStream(api, sid, events.put, lambda st: events.put({"type": "_conn", "state": st})).start()
    chat = Chat()
    printer = ExecPrinter(chat, ws, err, out, color_err=color)
    answered = set()
    outcome = None
    try:
        api.post(f"/api/sessions/{sid}/messages", {"text": prompt})
        while outcome is None:
            try:
                ev = events.get(timeout=300)
            except queue.Empty:
                continue
            if ev.get("type") == "_conn":
                if ev.get("state") == "gone":
                    err.write("✗ The chat disappeared on the server.\n")
                    return 1
                continue
            chat.apply(ev)
            printer.feed()
            item = chat.approval()
            if item and item["id"] not in answered:
                answered.add(item["id"])
                if not yes:
                    printer.step(f"⚠ Needs approval, declined (pass --yes to allow): {_what(item)}")
                api.post(f"/api/sessions/{sid}/approve",
                         {"item_id": item["id"], "decision": "allow" if yes else "skip"})
            user = next((i for i in chat.items if i.get("type") == "user"), None)
            if user and user.get("outcome") and not chat.busy:
                outcome = user["outcome"]
    except KeyboardInterrupt:
        try:
            api.post(f"/api/sessions/{sid}/stop")
        except ApiError:
            pass
        err.write("\nInterrupted.\n")
        return 130
    except ApiError as e:
        err.write(f"✗ {e}\n")
        return 1
    finally:
        stream.close()
    printer.feed()
    printer.finish()
    return EXIT.get(outcome, 1)


def _what(item: dict) -> str:
    a = item.get("args") or {}
    name = item.get("name")
    if name == "run_command":
        return (a.get("command") or "").strip().splitlines()[0] if a.get("command") else "a command"
    verb = {"edit_file": "edit", "write_file": "write"}.get(name, name)
    return f"{verb} {a.get('path', '')}".strip()
