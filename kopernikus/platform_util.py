"""What differs between macOS and Linux: opening URLs and files, desktop notifications,
the shell for commands, and starting the background service install.sh set up.

Programs run without a shell and get every piece of text as its own argument, so names,
paths and messages cannot inject commands or options. open_* and notify() start the
program detached and return at once (True when it started); a missing tool makes them
return False and do nothing else.
"""
import html
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import config

LABEL = "local.kopernikus"      # launchd job on macOS (install.sh)
UNIT = "kopernikus.service"     # systemd user unit on Linux (install.sh)
VSCODE_CLIS = ("code", "code-insiders", "codium")
ICON = Path(__file__).parent / "web" / "icon.svg"

_URL = re.compile(r"https?://[A-Za-z0-9._~:/?#\[\]@!&+,;=%-]+", re.IGNORECASE)


def system_name() -> str:
    """"macOS", "Linux", or what platform.system() calls anything else."""
    if sys.platform == "darwin":
        return "macOS"
    if sys.platform.startswith("linux"):
        return "Linux"
    return platform.system() or sys.platform


def open_url(url: str) -> bool:
    """Open an http(s) URL in the default browser. Other schemes are refused."""
    if not isinstance(url, str) or not _URL.fullmatch(url):
        return False
    system = system_name()
    if system == "macOS":
        return _launch(["open", url])
    if system == "Linux":
        return _launch(["xdg-open", url])
    return False


def open_path(path, reveal: bool = False) -> bool:
    """Open a file or folder with its default app. With reveal=True show it in the file
    manager instead: Finder selects it; on Linux its folder opens (a folder opens itself)."""
    p = _existing(path)
    if p is None:
        return False
    system = system_name()
    if system == "macOS":
        return _launch(["open", "-R", str(p)] if reveal else ["open", str(p)])
    if system == "Linux":
        return _launch(["xdg-open", str(p.parent if reveal and not p.is_dir() else p)])
    return False


def vscode_cli() -> str | None:
    """The VS Code command line tool on PATH: code, code-insiders or codium."""
    for name in VSCODE_CLIS:
        found = shutil.which(name)
        if found:
            return found
    return None


def open_in_vscode(path) -> bool:
    """Open a file or folder in VS Code."""
    p = _existing(path)
    if p is None:
        return False
    if system_name() == "macOS":
        return _launch(["open", "-a", "Visual Studio Code", str(p)])
    cli = vscode_cli()
    return cli is not None and _launch([cli, str(p)])


def notify(title: str, body: str) -> bool:
    """A desktop notification: Notification Center on macOS, notify-send on Linux."""
    title, body = _plain(title, 200), _plain(body, 1000)
    system = system_name()
    if system == "macOS":
        # The texts arrive as arguments, so AppleScript never parses them.
        return _launch(["osascript", "-e", "on run argv",
                        "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                        "-e", "end run", "--", title, body])
    if system == "Linux":
        cmd = ["notify-send", "--app-name=Kopernikus"]
        if ICON.is_file():
            cmd.append(f"--icon={ICON}")
        # The body may hold markup on most notification servers: show it as text.
        return _launch(cmd + ["--", title, html.escape(body, quote=False)])
    return False


def shell() -> str:
    """The shell for the agent's commands: zsh on macOS (as before), bash on Linux."""
    if system_name() == "macOS":
        return "/bin/zsh"
    for candidate in ("/bin/bash", "/usr/bin/bash"):
        if os.access(candidate, os.X_OK):
            return candidate
    return shutil.which("bash") or "/bin/sh"


def pid_file() -> Path:
    """Where a server started without launchd or systemd keeps its pid (see uninstall.sh)."""
    return config.HOME / "kopernikus.pid"


def unit_file() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / UNIT


def start_server() -> str:
    """Start the background service: through launchd (macOS) or systemd --user (Linux) when
    install.sh set one up, otherwise as a detached `kopernikus serve` with its pid in
    pid_file(). Returns "launchd", "systemd" or "process", or "" when nothing started.
    Unlike the helpers above this waits for launchctl or systemctl (a moment)."""
    system = system_name()
    if system == "macOS" and _succeeds(["launchctl", "kickstart", f"gui/{os.getuid()}/{LABEL}"]):
        return "launchd"
    if system == "Linux" and unit_file().is_file() and _succeeds(["systemctl", "--user", "start", UNIT]):
        return "systemd"
    try:
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.LOG_DIR / "kopernikus.log", "ab") as log:
            proc = subprocess.Popen([sys.executable, "-m", "kopernikus", "serve"],
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                    start_new_session=True)
    except OSError:
        return ""
    threading.Thread(target=proc.wait, name="reap-server", daemon=True).start()
    try:
        pid_file().write_text(f"{proc.pid}\n")
    except OSError:
        pass
    return "process"


def _launch(cmd: list) -> bool:
    """Start cmd detached and return at once; reap it in the background."""
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
    except (OSError, ValueError):   # program missing, or a NUL byte in an argument
        return False
    threading.Thread(target=proc.wait, name="reap", daemon=True).start()
    return True


def _succeeds(cmd: list) -> bool:
    try:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _existing(path) -> Path | None:
    """path made absolute (so it can never pass for an option) if it exists."""
    try:
        p = Path(os.path.abspath(os.fspath(path)))
        return p if p.exists() else None
    except (TypeError, ValueError, OSError):
        return None


def _plain(text, limit: int) -> str:
    s = str(text).replace("\0", "")
    return s if len(s) <= limit else s[:limit - 1] + "…"


# ---------------------------------------------------------------- memory

_GIB = 2 ** 30
_mem_cache = {"at": 0.0, "value": None}


def _machine_memory():
    """(total, used) bytes of this computer. On macOS "used" is what Activity Monitor calls
    Memory Used: app memory, wired and compressed memory, not the file cache."""
    if sys.platform == "darwin":
        total = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                                   timeout=2).stdout.strip())
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=2).stdout
        page = int(re.search(r"page size of (\d+)", out).group(1))
        pages = {k.strip().strip('"').lower(): int(v) for k, v in re.findall(r"^(.+?):\s+(\d+)\.?$", out, re.M)}
        app = pages.get("anonymous pages", pages.get("pages active", 0)) - pages.get("pages purgeable", 0)
        used = app + pages.get("pages wired down", 0) + pages.get("pages occupied by compressor", 0)
        return total, max(used, 0) * page
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, _, rest = line.partition(":")
            info[key] = int(rest.split()[0]) * 1024
    return info["MemTotal"], info["MemTotal"] - info.get("MemAvailable", info.get("MemFree", 0))


def _own_memory() -> int:
    """Bytes this process uses, the model included (on macOS its footprint, like Activity Monitor)."""
    if sys.platform == "darwin":
        import ctypes
        lib = ctypes.CDLL("/usr/lib/libproc.dylib")
        buf = ctypes.create_string_buffer(512)
        if lib.proc_pid_rusage(os.getpid(), 0, buf) == 0:      # RUSAGE_INFO_V0
            return int.from_bytes(buf.raw[72:80], "little")     # ri_phys_footprint
        return 0
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    return 0


def memory_use(max_age: float = 2.0) -> dict | None:
    """Memory of this computer and of Kopernikus in GB (2^30 bytes), at most max_age old."""
    now = time.monotonic()
    if _mem_cache["value"] is not None and now - _mem_cache["at"] < max_age:
        return _mem_cache["value"]
    try:
        total, used = _machine_memory()
        value = {"total_gb": round(total / _GIB, 1), "used_gb": round(used / _GIB, 1),
                 "app_gb": round(_own_memory() / _GIB, 1)}
    except (OSError, ValueError, AttributeError, KeyError, subprocess.SubprocessError):
        value = None
    _mem_cache.update(at=now, value=value)
    return value
