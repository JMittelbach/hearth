"""kopernikus command line (also installed as `kop`).

  kop                       chat with Kopernikus about the current folder
  kop "fix the tests"       the same, starting with that message
  kop exec "…" | kop -p "…" one request without the chat UI: answer on stdout, steps on stderr
  kop web | kop open        open the web app in the browser
  kop serve | status | models | pull | update
"""
import argparse
import json
import logging
import os
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__, config

SUBCOMMANDS = ("open", "web", "serve", "status", "models", "pull", "update", "exec")
# Subcommands without arguments: "kop open the settings file" is a prompt, not `open`.
NO_ARGS = ("open", "web", "status", "models", "update")


def _base(cfg) -> str:
    from .tui_client import base_url
    return base_url(cfg)


def _url(cfg, path=""):
    return _base(cfg) + path


def _get(cfg, path, timeout=2.0):
    with urllib.request.urlopen(_url(cfg, path), timeout=timeout) as r:
        return json.loads(r.read())


def _running(cfg) -> bool:
    try:
        _get(cfg, "/api/status", 1.0)
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _start_daemon(cfg) -> bool:
    """Start the installed service (launchd on macOS, systemd on Linux), otherwise a
    detached background process, and wait until it answers."""
    from .platform_util import start_server
    if not start_server():
        return False
    for _ in range(60):
        if _running(cfg):
            return True
        time.sleep(0.25)
    return False


def ensure_service(cfg, api, quiet=False):
    """Status of the Kopernikus service; starts it first if it runs on this machine.
    Prints why and returns None if it cannot be reached."""
    from .tui_client import ApiError, is_local
    try:
        return api.get("/api/status", timeout=3)
    except ApiError:
        pass
    if not is_local(api.url) or os.environ.get("KOPERNIKUS_URL"):
        print(f"Kopernikus is not reachable at {api.url}.", file=sys.stderr)
        return None
    if not quiet:
        print("\x1b[2mStarting Kopernikus…\x1b[0m" if sys.stderr.isatty() else "Starting Kopernikus…",
              file=sys.stderr)
    if not _start_daemon(cfg):
        print(f"Kopernikus does not start. Log: {config.LOG_DIR / 'kopernikus.log'}", file=sys.stderr)
        return None
    try:
        return api.get("/api/status", timeout=5)
    except ApiError as e:
        print(str(e), file=sys.stderr)
        return None


def open_browser(url: str):
    from .platform_util import open_url
    if not open_url(url):
        print(f"Open {url} in your browser.")


def cmd_serve(a, cfg):
    if a.port:
        cfg["port"] = a.port
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from .server import serve
    serve(cfg)


def cmd_open(a, cfg):
    if not _running(cfg) and not _start_daemon(cfg):
        sys.exit(f"Kopernikus does not start. Log: {config.LOG_DIR / 'kopernikus.log'}")
    open_browser(_url(cfg, "/"))


def cmd_status(a, cfg):
    if not _running(cfg):
        print(f"Kopernikus is not running ({_url(cfg)}). Start it with: kop web")
        sys.exit(1)
    from . import models
    s = _get(cfg, "/api/status")
    e = s["engine"]
    state = {"idle": "not loaded", "downloading": "downloading", "loading": "loading …", "ready": "ready",
             "error": "error"}.get(e["state"], e["state"])
    if e["state"] == "idle" and e.get("local") is False:
        state = "not downloaded yet"
    print(f"Kopernikus {s['version']} is running at {_url(cfg)}")
    mem = f", {e['memory_gb']} GB" if e.get("memory_gb") else ""
    print(f"Model: {e.get('label') or e['model']} ({state}{mem})")
    for d in (s.get("downloads") or {}).values():
        if d.get("state") == "downloading":
            print(f"Downloading {models.label(d['repo'])}: {models.download_line(d)}")
    if e.get("error"):
        print(f"Error: {e['error']}")


# ---------------------------------------------------------------- models

def _style(code: str, text: str) -> str:
    if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
        return text
    return f"\x1b[{code}m{text}\x1b[0m"


def _models_view(cfg) -> dict:
    """What /api/models answers: from the running service, else worked out here."""
    if _running(cfg):
        try:
            return _get(cfg, "/api/models", timeout=20)
        except (urllib.error.URLError, OSError, ValueError):
            pass
    from . import models
    from .server import local_models
    installed = local_models(max_age=0)
    mem = models.memory_gb()
    return {"models": installed, "current": cfg["model"], "downloads": {},
            **models.overview({m["id"] for m in installed}, mem),
            "memory_gb": mem, "free_gb": models.free_disk_gb()}


def cmd_models(a, cfg):
    from . import models
    v = _models_view(cfg)
    current, downloads = v.get("current") or cfg["model"], v.get("downloads") or {}
    hw = v.get("hardware") or {}
    where = hw.get("summary") or f"{v.get('memory_gb', 0):g} GB of memory"
    print(_style("1", "Models") + _style("2", f" · {where} · {v.get('free_gb', 0):g} GB free on disk"))
    if hw.get("note"):
        print(_style("33", "  " + hw["note"]))
    catalog = v.get("catalog") or []
    by_id = {m["id"]: m for m in catalog}
    picks = [(label, by_id.get(v.get(key))) for key, label in (("recommended", "Start with"),
                                                                ("smarter", "Smarter, still quick here"))]
    picks = [(label, m) for label, m in picks if m]
    if picks:
        print()
        print("  " + _style("2", "   ·   ").join(_style("2", label + ": ") + models.display_name(m) for label, m in picks))
    width = max(len(models.display_name(m)) for m in catalog) + 2
    fit_style = {"fits": "32", "tight": "33", "too_big": "31"}
    speed_style = {"fast": "32", "ok": "0", "slow": "33"}
    speed_words = {"fast": "fast", "ok": "medium", "slow": "slow"}

    def line(m):
        d = downloads.get(m["id"]) or {}
        notes = []
        if m["id"] == current:
            notes.append("in use")
        elif m.get("installed"):
            notes.append("downloaded")
        if d.get("state") == "downloading":
            notes.append("downloading " + models.download_line(d))
        elif m.get("partial"):
            notes.append("partly downloaded")
        if m["id"] == v.get("recommended"):
            notes.append("recommended")
        if m.get("fit") in ("tight", "too_big"):
            notes.append(_style(fit_style[m["fit"]], models.fit_text(m)))
        if m.get("tools") == "basic":
            notes.append("weaker with tools")
        if m.get("update"):
            notes.append(_style("33", "needs kop update"))
        if m.get("new"):
            notes.append("new")
        if m.get("uncensored"):
            notes.append(_style("33", "uncensored"))
        mark = _style("35", "●") if m["id"] == current else _style("32", "✓") if m.get("installed") else " "
        word = speed_words.get(m.get("speed")) if m.get("fit") != "too_big" else None
        pace = _style(speed_style.get(m.get("speed"), "0"), f"{word:<8}") if word else " " * 8
        print(f"  {mark} {models.display_name(m):<{width}}{m['size_gb']:>5.1f} GB  {pace}"
              + _style("2", ", ".join(notes)))

    sections = (("Runs well here", ("fits", "unknown", None)), ("Runs, but tight here", ("tight",)),
                ("Too big for this computer", ("too_big",)))
    for title, fits in sections:
        group = [m for m in catalog if m.get("fit") in fits]
        if group:
            print()
            print("  " + _style("1", title))
            for m in group:
                line(m)
    known = {m["id"] for m in catalog}
    others = [m for m in v.get("models") or [] if m["id"] not in known]
    if others:
        print()
        print("  " + _style("1", "Also on this computer"))
        for m in others:
            mark = _style("35", "●") if m["id"] == current else _style("32", "✓")
            print(f"  {mark} {models.label(m['id']):<{width}}{m.get('size_gb') or 0:>5.1f} GB  {' ' * 8}"
                  + _style("2", m["id"] + ("  in use" if m["id"] == current else "")))
    print()
    print(_style("2", "Speed is an estimate for this computer: fast is 25 tokens per second and more, "
                      "medium 12 and more."))
    print(_style("2", "Download one:  ") + "kop pull qwen4" + _style("2", ", a family: kop pull mistral, "
                                                                        "or any MLX model: kop pull mlx-community/<name>"))
    print(_style("2", "Switch to it:  ") + "kop pull qwen4 --use" + _style("2", ", or /model in the chat"))


class _Progress:
    """One line that follows a download: a pixel bar, the size, the speed and the time left."""

    def __init__(self):
        self.total = self.done = 0
        self.samples = []
        self.tty = sys.stdout.isatty()
        self.shown = -1
        self.t_line = 0.0

    def update(self, msg: dict):
        from . import models
        if "total" in msg:
            self.total = int(msg["total"])
        if "done" in msg:
            self.done = int(msg["done"])
            now = time.time()
            self.samples = [x for x in self.samples if x[0] >= now - 4] + [(now, self.done)]
        if not self.total:
            return
        speed = 0.0
        if len(self.samples) >= 2 and self.samples[-1][0] > self.samples[0][0]:
            speed = (self.samples[-1][1] - self.samples[0][1]) / (self.samples[-1][0] - self.samples[0][0])
        pct = 100 * self.done / self.total
        eta = (self.total - self.done) / speed if speed > 0 else None
        line = models.download_line({"total": self.total, "done": self.done, "pct": pct,
                                     "speed": speed, "eta_s": eta})
        if self.tty:
            cells = 24
            full = int(cells * self.done / self.total)
            bar = _style("35", "█" * full) + _style("2", "░" * (cells - full))
            sys.stdout.write(f"\r  {bar}  {line}\x1b[K")
            sys.stdout.flush()
        elif int(pct) // 10 != self.shown or time.time() - self.t_line > 30:
            self.shown, self.t_line = int(pct) // 10, time.time()
            print(f"  {line}", flush=True)

    def end(self):
        if self.tty and self.total:
            sys.stdout.write("\n")
            sys.stdout.flush()


def _use(cfg, repo: str, name: str):
    if _running(cfg):
        from .tui_client import Api, ApiError
        try:
            Api(_base(cfg)).post("/api/models/load", {"model": repo}, timeout=10)
            print(f"Kopernikus now uses {name}. It is loading.")
            return
        except ApiError as e:
            sys.exit(f"Could not switch the model: {e}")
    cfg["model"] = repo
    config.save(cfg)
    print(f"Kopernikus will use {name}.")


def cmd_pull(a, cfg):
    from . import models
    mem = models.memory_gb()
    try:
        repo = models.resolve(a.model, mem)
    except ValueError as e:
        sys.exit(str(e))
    m = models.entry(repo)
    name = models.display_name(m) if m else models.label(repo)
    if models.local_path(repo):
        print(f"{name} is already downloaded.")
    else:
        if m and models.fit(m["size_gb"], mem) == "too_big" and not a.yes:
            warn = (f"{name} needs about {models.need_gb(m['size_gb'])} GB of memory; "
                    f"this computer has {mem:g} GB, so it will be very slow or not run.")
            if not sys.stdin.isatty():
                sys.exit(warn + " Add --yes to download it anyway.")
            if input(f"{warn}\nDownload it anyway? [y/N] ").strip().lower() not in ("y", "yes"):
                sys.exit(1)
        size = f", {m['size_gb']:.1f} GB" if m else ""
        print(f"Downloading {name} ({repo}{size})")
        bar = _Progress()
        try:
            models.download(repo, bar.update)
        except KeyboardInterrupt:
            bar.end()
            sys.exit("Stopped. Run the same command again to continue where it stopped.")
        except ValueError as e:
            bar.end()
            sys.exit(str(e))
        except Exception as e:  # noqa: BLE001 - explained in plain words
            bar.end()
            sys.exit(models._friendly(e, repo))
        bar.end()
        print(f"{name} is downloaded.")
    if a.use:
        _use(cfg, repo, name)
    elif repo != cfg.get("model"):
        print(f"Use it with: kop pull {a.model} --use, or /model in the chat.")


def cmd_update(a, cfg):
    src = config.HOME / "source"
    repo = Path(src.read_text().strip()) if src.exists() else None
    if not repo or not (repo / "install.sh").exists():
        sys.exit("Don't know where Kopernikus was installed from. Run install.sh in your checkout.")
    print(f"Updating {repo} …")
    if (repo / ".git").exists():
        r = subprocess.run(["git", "-C", str(repo), "pull", "--ff-only"])
        if r.returncode != 0:
            sys.exit("git pull failed; resolve it in the checkout and run install.sh again.")
    sys.exit(subprocess.run(["/bin/bash", str(repo / "install.sh")]).returncode)


def _piped_stdin() -> bool:
    """True when stdin is a pipe or a file (not a terminal, socket or closed descriptor)."""
    try:
        mode = os.fstat(sys.stdin.fileno()).st_mode
    except (OSError, ValueError, AttributeError):
        return False
    return stat.S_ISFIFO(mode) or stat.S_ISREG(mode)


def cmd_exec(a, cfg):
    prompt = " ".join(a.prompt).strip()
    if prompt == "-":
        prompt = ""
    if _piped_stdin():
        piped = sys.stdin.read().strip()
        if piped:
            prompt = f"{prompt}\n\n{piped}" if prompt else piped
    from .tui_exec import run_exec
    sys.exit(run_exec(cfg, prompt, mode=a.mode, yes=a.yes))


def chat(prompt=None):
    """The interactive terminal UI (exec mode when there is no terminal)."""
    cfg = config.load()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        if prompt or _piped_stdin():
            cmd_exec(argparse.Namespace(prompt=[prompt or ""], mode=None, yes=False), cfg)
        sys.exit('kop needs a terminal for the chat. In scripts use: kop exec "your request"')
    try:
        from . import tui
    except ImportError as e:
        sys.exit(f"The terminal UI needs {e.name or 'rich and prompt_toolkit'}. Install it with: kop update")
    sys.exit(tui.run(cfg, prompt))


def _parser():
    ap = argparse.ArgumentParser(
        prog="kop", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Kopernikus, a local coding agent.",
        epilog='Without a command, kop opens the chat for the current folder.\n'
               'kop "fix the failing test" starts the chat with that message.')
    ap.add_argument("--version", action="version", version=f"kopernikus {__version__}")
    sub = ap.add_subparsers(dest="cmd", metavar="command")
    p = sub.add_parser("exec", help="run one request without the chat UI (also: kop -p)")
    p.add_argument("prompt", nargs="*", help="what to do; text piped on stdin is appended")
    p.add_argument("--mode", choices=("read", "auto", "full"),
                   help="read: ask before edits and commands; auto: edit freely; full: approve for me")
    p.add_argument("-y", "--yes", action="store_true", help="allow actions that need approval (default: decline)")
    sub.add_parser("web", help="open the web app in the browser")
    sub.add_parser("open", help="same as web")
    p = sub.add_parser("serve", help="run the service in the foreground")
    p.add_argument("--port", type=int)
    p.add_argument("-v", "--verbose", action="store_true")
    sub.add_parser("status", help="show whether Kopernikus runs and which model is loaded")
    sub.add_parser("models", help="list the models: what fits this computer and what is downloaded")
    p = sub.add_parser("pull", help="download a model, e.g. kop pull qwen4")
    p.add_argument("model", help="a short name (qwen4, 9b, coder) or a Hugging Face name such as "
                                 "mlx-community/Qwen3.5-9B-4bit")
    p.add_argument("--use", action="store_true", help="switch Kopernikus to it")
    p.add_argument("-y", "--yes", action="store_true", help="download even if it is too big for this computer")
    sub.add_parser("update", help="update from GitHub and reinstall")
    return ap


def route(argv):
    """('chat', prompt) for the chat UI, or ('cli', argv) for a subcommand."""
    argv = list(argv)
    if argv and argv[0] in ("-p", "--print"):
        argv = ["exec"] + argv[1:]
    if not argv:
        return "chat", None
    first = argv[0]
    if first.startswith("-"):
        return "cli", argv
    if first in SUBCOMMANDS and not (first in NO_ARGS and len(argv) > 1 and not argv[1].startswith("-")):
        return "cli", argv
    return "chat", " ".join(argv)


def main(argv=None):
    kind, rest = route(sys.argv[1:] if argv is None else argv)
    if kind == "chat":
        return chat(rest)
    a = _parser().parse_args(rest)
    cfg = config.load()
    handler = {"serve": cmd_serve, "open": cmd_open, "web": cmd_open, "status": cmd_status,
               "models": cmd_models, "pull": cmd_pull, "update": cmd_update,
               "exec": cmd_exec}.get(a.cmd)
    if handler is None:
        _parser().print_help()
        return
    handler(a, cfg)


if __name__ == "__main__":
    main()
