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
    s = _get(cfg, "/api/status")
    e = s["engine"]
    state = {"idle": "not loaded", "loading": "loading …", "ready": "ready",
             "error": "error"}.get(e["state"], e["state"])
    print(f"Kopernikus {s['version']} is running at {_url(cfg)}")
    mem = f", {e['memory_gb']} GB" if e.get("memory_gb") else ""
    print(f"Model: {e['model']} ({state}{mem})")
    if e.get("error"):
        print(f"Error: {e['error']}")


def cmd_models(a, cfg):
    from .server import local_models
    models = local_models()
    if not models:
        print("No MLX models found. Download one with: kop pull mlx-community/<model>")
        return
    for m in models:
        mark = "*" if m["id"] == cfg["model"] else " "
        bits = f"{m['bits']} bit" if m["bits"] else ""
        print(f"{mark} {m['id']:<55} {m['size_gb']:>6} GB  {bits}")


def cmd_pull(a, cfg):
    from huggingface_hub import snapshot_download
    print(f"Downloading {a.model} …")
    snapshot_download(a.model, allow_patterns=["*.json", "*.safetensors", "*.jinja", "*.txt",
                                               "*.model", "*.tiktoken"])
    print("Done.")
    if a.use:
        cfg["model"] = a.model
        config.save(cfg)
        print(f"Default model: {a.model}")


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
    sub.add_parser("models", help="list local MLX models")
    p = sub.add_parser("pull", help="download a model from Hugging Face")
    p.add_argument("model", help="e.g. mlx-community/Qwen3.5-9B-4bit")
    p.add_argument("--use", action="store_true", help="make it the default model")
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
