"""hearth command line: open | serve | status | models | pull | update"""
import argparse
import json
import logging
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__, config

LABEL = "local.hearth"


def _url(cfg, path=""):
    return f"http://127.0.0.1:{cfg['port']}{path}"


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
    """Start via launchd if installed, otherwise as a detached background process."""
    uid = os.getuid()
    r = subprocess.run(["launchctl", "kickstart", f"gui/{uid}/{LABEL}"], capture_output=True)
    if r.returncode != 0:
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = open(config.LOG_DIR / "hearth.log", "ab")
        subprocess.Popen([sys.executable, "-m", "hearth", "serve"], stdout=log, stderr=log,
                         stdin=subprocess.DEVNULL, start_new_session=True)
    for _ in range(40):
        if _running(cfg):
            return True
        time.sleep(0.25)
    return False


def cmd_serve(a, cfg):
    if a.port:
        cfg["port"] = a.port
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from .server import serve
    serve(cfg)


def cmd_open(a, cfg):
    if not _running(cfg) and not _start_daemon(cfg):
        sys.exit(f"Hearth does not start. Log: {config.LOG_DIR / 'hearth.log'}")
    subprocess.run(["open", _url(cfg, "/")])


def cmd_status(a, cfg):
    if not _running(cfg):
        print(f"Hearth is not running ({_url(cfg)}). Start it with: hearth open")
        sys.exit(1)
    s = _get(cfg, "/api/status")
    e = s["engine"]
    state = {"idle": "not loaded", "loading": "loading …", "ready": "ready",
             "error": "error"}.get(e["state"], e["state"])
    print(f"Hearth {s['version']} is running at {_url(cfg)}")
    mem = f", {e['memory_gb']} GB" if e.get("memory_gb") else ""
    print(f"Model: {e['model']} ({state}{mem})")
    if e.get("error"):
        print(f"Error: {e['error']}")


def cmd_models(a, cfg):
    from .server import local_models
    models = local_models()
    if not models:
        print("No MLX models found. Download one with: hearth pull mlx-community/<model>")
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
        sys.exit("Don't know where Hearth was installed from. Run install.sh in your checkout.")
    print(f"Updating {repo} …")
    if (repo / ".git").exists():
        r = subprocess.run(["git", "-C", str(repo), "pull", "--ff-only"])
        if r.returncode != 0:
            sys.exit("git pull failed; resolve it in the checkout and run install.sh again.")
    sys.exit(subprocess.run(["/bin/bash", str(repo / "install.sh")]).returncode)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="hearth", description="A local coding agent for your Mac")
    ap.add_argument("--version", action="version", version=f"hearth {__version__}")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("open", help="open Hearth in the browser (default)")
    p = sub.add_parser("serve", help="run the service in the foreground")
    p.add_argument("--port", type=int)
    p.add_argument("-v", "--verbose", action="store_true")
    sub.add_parser("status", help="show whether Hearth runs and which model is loaded")
    sub.add_parser("models", help="list local MLX models")
    p = sub.add_parser("pull", help="download a model from Hugging Face")
    p.add_argument("model", help="e.g. mlx-community/Qwen3.5-9B-4bit")
    p.add_argument("--use", action="store_true", help="make it the default model")
    sub.add_parser("update", help="update from GitHub and reinstall")
    a = ap.parse_args(argv)
    cfg = config.load()
    handler = {"serve": cmd_serve, "open": cmd_open, "status": cmd_status,
               "models": cmd_models, "pull": cmd_pull, "update": cmd_update}.get(a.cmd or "open")
    handler(a, cfg)


if __name__ == "__main__":
    main()
