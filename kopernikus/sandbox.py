"""Run the agent's commands in an OS sandbox.

Commands that run without the user's explicit OK run sandboxed:
  write  every file may be read, but only the project folder, the temp folders and the
         package caches may be written; git hooks and git config stay read-only.
  read   for commands judged read-only: no writes outside the temp folders, no network.

macOS uses Seatbelt (sandbox-exec), Linux uses bubblewrap (bwrap) when it is installed.
Without either, commands run unsandboxed and the command analysis in policy.py is the only
safety net. When the sandbox blocks a command, the agent asks the user whether to run it
without the sandbox.
"""
import os
import re
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

HOME = Path.home()
# Package and build caches a sandboxed command may write (only those that exist are used).
CACHES = [
    "Library/Caches", ".cache", ".npm", ".cargo/registry", ".cargo/git", "go/pkg/mod",
    ".gradle", ".m2", "Library/pnpm", ".local/share/pnpm", ".bun/install/cache",
    "Library/Developer/Xcode/DerivedData", "Library/org.swift.swiftpm",
]
_SEATBELT = "/usr/bin/sandbox-exec"
_DEVICES = ('(literal "/dev/null") (literal "/dev/zero") (literal "/dev/dtracehelper") '
            '(regex #"^/dev/tty") (regex #"^/dev/fd/") (regex #"^/dev/ptmx$") (regex #"^/dev/pty")')
_WRITE_BLOCKED = re.compile(r"operation not permitted|read-only file system", re.I)
_NET_BLOCKED = re.compile(r"could not resolve host|network is unreachable|name resolution|"
                          r"nodename nor servname|name or service not known", re.I)


@lru_cache(maxsize=1)
def kind() -> str | None:
    """"seatbelt", "bubblewrap" or None when no sandbox can be used here."""
    if sys.platform == "darwin":
        if os.path.exists(_SEATBELT) and _works([_SEATBELT, "-p", "(version 1)(allow default)",
                                                  "/usr/bin/true"]):
            return "seatbelt"
        return None
    bwrap = shutil.which("bwrap")
    if bwrap and _works([bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                         "--unshare-pid", "--die-with-parent", "--", "/bin/sh", "-c", "true"]):
        return "bubblewrap"
    return None


def _works(cmd) -> bool:
    try:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def temp_dirs() -> list:
    dirs = {"/tmp", "/var/tmp", os.environ.get("TMPDIR") or "/tmp"}
    if sys.platform == "darwin":
        dirs |= {"/private/tmp", "/private/var/folders"}
    return sorted({os.path.realpath(d) for d in dirs if os.path.isdir(d)})


def caches() -> list:
    return [str((HOME / c).resolve()) for c in CACHES if (HOME / c).is_dir()]


def _q(path: str) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def seatbelt_profile(root: str, mode: str) -> str:
    rules = ["(version 1)", "(allow default)", "(deny file-write*)"]
    writable = temp_dirs()
    if mode == "write":
        writable = [root] + writable + caches()
    rules.append("(allow file-write* " + " ".join(f"(subpath {_q(p)})" for p in writable)
                 + " " + _DEVICES + ")")
    if mode == "read":                   # even when the project lies in a temp folder
        rules.append(f"(deny file-write* (subpath {_q(root)}))")
    # git runs hooks and reads its config: a sandboxed command must not plant either
    rules.append('(deny file-write* (regex #"/\\.git/hooks(/|$)") (regex #"/\\.git/config$"))')
    rules.append("(deny appleevent-send)")
    if mode == "read":
        rules.append("(deny network-outbound (remote ip) (remote unix-socket))")
        rules.append("(deny network-bind network-inbound)")
    return "\n".join(rules)


def bwrap_args(root: str, mode: str) -> list:
    args = [shutil.which("bwrap") or "bwrap", "--ro-bind", "/", "/", "--dev", "/dev",
            "--proc", "/proc", "--unshare-pid", "--die-with-parent"]
    writable = temp_dirs()
    if mode == "write":
        writable = [root] + writable + caches()
    for p in writable:
        args += ["--bind", p, p]
    if mode == "read":
        args += ["--ro-bind", root, root]
    for sub in (".git/hooks", ".git/config"):
        p = os.path.join(root, sub)
        if os.path.exists(p):
            args += ["--ro-bind", p, p]
    if mode == "read":
        args.append("--unshare-net")
    return args + ["--"]


def wrap(argv: list, root: str, mode: str) -> list:
    """argv to run `argv` sandboxed; unchanged when no sandbox is available."""
    k = kind()
    root = os.path.realpath(root)
    if k == "seatbelt":
        return [_SEATBELT, "-p", seatbelt_profile(root, mode)] + argv
    if k == "bubblewrap":
        return bwrap_args(root, mode) + argv
    return argv


def blocked(output: str, exit_code, mode: str) -> bool:
    """Whether a sandboxed command probably failed because the sandbox stopped it."""
    if exit_code in (0, None) or not output:
        return False
    return bool(_WRITE_BLOCKED.search(output) or (mode == "read" and _NET_BLOCKED.search(output)))
