"""Git for the UI: status, diffs, commits, branches, push and pull.

Uses the git command line, so it works with the user's own configuration and
credentials (keychain, gh, ssh agent). Never prompts: network commands fail with a
message instead of waiting for a password.
"""
import os
import subprocess
from pathlib import Path

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
MAX_DIFF = 400_000


class GitError(Exception):
    pass


def _env():
    return dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", LC_ALL="C",
                GIT_PAGER="cat", PAGER="cat", GIT_ASKPASS="/usr/bin/false",
                SSH_ASKPASS="/usr/bin/false")


def _git(root, *args, timeout=20, check=True, input=None) -> str:
    try:
        # core.fsmonitor names a program git would run on status: never from Kopernikus
        r = subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", str(root), *args],
                           capture_output=True, text=True,
                           timeout=timeout, env=_env(), input=input, errors="replace")
    except FileNotFoundError:
        raise GitError("git is not installed") from None
    except subprocess.TimeoutExpired:
        raise GitError(f"git {args[0]} took too long and was stopped") from None
    if check and r.returncode != 0:
        msg = (r.stderr or r.stdout).strip()
        raise GitError(msg.splitlines()[-1] if msg else f"git {args[0]} failed")
    return r.stdout


def toplevel(root) -> str | None:
    try:
        return _git(root, "rev-parse", "--show-toplevel", timeout=5).strip() or None
    except GitError:
        return None


def current_branch(root) -> str | None:
    try:
        return _git(root, "symbolic-ref", "--short", "HEAD", timeout=5).strip() or None
    except GitError:
        return "detached HEAD" if toplevel(root) else None


def _has_head(top) -> bool:
    try:
        _git(top, "rev-parse", "--verify", "HEAD", timeout=5)
        return True
    except GitError:
        return False


def _code(xy: str) -> str:
    if xy == "??":
        return "U"
    x, y = xy[0], xy[1]
    c = y if y != "." else x
    return {"M": "M", "T": "M", "A": "A", "D": "D", "R": "R", "C": "C"}.get(c, "M")


def status(root) -> dict:
    top = toplevel(root)
    if not top:
        return {"repo": False}
    out = _git(top, "status", "--porcelain=v2", "--branch", "-z", "--untracked-files=normal",
               timeout=30)
    info = {"repo": True, "root": top, "branch": None, "upstream": None, "ahead": 0,
            "behind": 0, "detached": False, "files": [], "has_commits": True}
    entries = out.split("\0")
    i = 0

    def add(path, xy, orig=None, conflict=False):
        info["files"].append({"path": path, "abs": os.path.join(top, path), "xy": xy,
                              "code": "!" if conflict else _code(xy), "orig": orig,
                              "staged": xy[0] not in ".?" and not conflict})

    while i < len(entries):
        e = entries[i]
        if e.startswith("# branch.head "):
            head = e[len("# branch.head "):]
            info["detached"] = head == "(detached)"
            info["branch"] = None if info["detached"] else head
        elif e.startswith("# branch.oid "):
            info["has_commits"] = e.split()[-1] != "(initial)"
        elif e.startswith("# branch.upstream "):
            info["upstream"] = e[len("# branch.upstream "):]
        elif e.startswith("# branch.ab "):
            a, b = e[len("# branch.ab "):].split()
            info["ahead"], info["behind"] = int(a[1:]), int(b[1:])
        elif e.startswith("1 "):
            parts = e.split(" ", 8)
            add(parts[8], parts[1])
        elif e.startswith("2 "):
            parts = e.split(" ", 9)
            orig = entries[i + 1] if i + 1 < len(entries) else None
            add(parts[9], parts[1], orig=orig)
            i += 1
        elif e.startswith("u "):
            parts = e.split(" ", 10)
            add(parts[10], parts[1], conflict=True)
        elif e.startswith("? "):
            add(e[2:], "??")
        i += 1
    if len(info["files"]) > 2000:
        info["files"] = info["files"][:2000]
        info["truncated"] = True
    try:
        info["remotes"] = _git(top, "remote", timeout=5).split()
    except GitError:
        info["remotes"] = []
    return info


def _untracked_diff(top, path) -> str:
    out = _git(top, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-index", "--",
               "/dev/null", path, check=False)
    return out


def diff(root, path=None) -> str:
    """Changes against the last commit (staged and unstaged), new files included."""
    st = status(root)
    if not st["repo"]:
        raise GitError("Not a git repository")
    top = st["root"]
    base = "HEAD" if st["has_commits"] else EMPTY_TREE
    files = st["files"] if path is None else [f for f in st["files"] if f["path"] == path]
    if path is not None and not files:
        return ""
    out = []
    tracked = [f["path"] for f in files if f["code"] != "U"]
    if tracked:
        out.append(_git(top, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "-M", base, "--", *tracked,
                        timeout=30))
    for f in files:
        if f["code"] == "U":
            if os.path.isdir(os.path.join(top, f["path"])):
                out.append(f"New folder {f['path']}\n")
            else:
                out.append(_untracked_diff(top, f["path"]))
        if sum(len(x) for x in out) > MAX_DIFF:
            out.append("\n... (diff cut)\n")
            break
    text = "".join(out)
    return text[:MAX_DIFF]


def log(root, n=15) -> list:
    top = toplevel(root)
    if not top or not _has_head(top):
        return []
    out = _git(top, "log", f"-n{n}", "--format=%h%x00%s%x00%an%x00%ct", timeout=10)
    commits = []
    for line in out.splitlines():
        parts = line.split("\0")
        if len(parts) == 4:
            commits.append({"hash": parts[0], "subject": parts[1], "author": parts[2],
                            "time": int(parts[3])})
    return commits


def branches(root) -> list:
    top = toplevel(root)
    if not top:
        return []
    out = _git(top, "for-each-ref", "--format=%(refname:short)%00%(HEAD)", "--sort=-committerdate",
               "refs/heads", timeout=10)
    res = []
    for line in out.splitlines():
        name, _, head = line.partition("\0")
        res.append({"name": name, "current": head.strip() == "*"})
    return res


def commit(root, message: str, paths=None) -> dict:
    message = (message or "").strip()
    if not message:
        raise GitError("Write a commit message first")
    top = toplevel(root)
    if not top:
        raise GitError("Not a git repository")
    if paths:
        _git(top, "add", "-A", "--", *paths, timeout=60)
        _git(top, "commit", "-q", "-m", message, "--", *paths, timeout=60)
    else:
        _git(top, "add", "-A", timeout=60)
        _git(top, "commit", "-q", "-m", message, timeout=60)
    head = _git(top, "log", "-n1", "--format=%h%x00%s", timeout=10).strip().split("\0")
    return {"hash": head[0], "subject": head[1] if len(head) > 1 else message}


def push(root) -> str:
    st = status(root)
    if not st["repo"]:
        raise GitError("Not a git repository")
    if st["detached"]:
        raise GitError("Check out a branch before pushing")
    if st["upstream"]:
        _git(st["root"], "push", timeout=180)
    else:
        if not st["remotes"]:
            raise GitError("This repository has no remote yet")
        remote = "origin" if "origin" in st["remotes"] else st["remotes"][0]
        _git(st["root"], "push", "-u", remote, "HEAD", timeout=180)
    return "Pushed"


def pull(root) -> str:
    top = toplevel(root)
    if not top:
        raise GitError("Not a git repository")
    out = _git(top, "pull", "--ff-only", timeout=180)
    return out.strip().splitlines()[-1] if out.strip() else "Up to date"


def switch(root, branch: str, create: bool = False) -> str:
    top = toplevel(root)
    if not top:
        raise GitError("Not a git repository")
    branch = (branch or "").strip()
    if not branch or branch.startswith("-") or any(c in branch for c in " ~^:?*[\\"):
        raise GitError("Not a valid branch name")
    _git(top, "switch", *(["-c"] if create else []), branch, timeout=30)
    return branch


def init(root) -> str:
    if toplevel(root):
        raise GitError("This folder is already in a git repository")
    _git(root, "init", "-q", timeout=10)
    return "Initialized"


def ignored(root, paths: list) -> set:
    """Which of the given absolute paths git ignores."""
    if not paths or not toplevel(root):
        return set()
    out = _git(root, "check-ignore", "--stdin", "-z", input="\0".join(paths) + "\0", check=False,
               timeout=10)
    return {p for p in out.split("\0") if p}


def changes_for_message(root, limit: int = 14000) -> str:
    """A compact view of all changes, for writing a commit message."""
    st = status(root)
    if not st["repo"]:
        raise GitError("Not a git repository")
    if not st["files"]:
        raise GitError("There are no changes to commit")
    names = "\n".join(f"{f['code']} {f['path']}" for f in st["files"][:200])
    text = diff(root)
    if len(text) > limit:
        text = text[:limit] + "\n... (diff cut)"
    return f"Changed files:\n{names}\n\nDiff:\n{text}"


def clean_message(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`").split("\n", 1)[-1] if "\n" in text else text.strip("`")
        text = text.rsplit("```", 1)[0]
    lines = [l.rstrip() for l in text.strip().splitlines()]
    while lines and lines[0].lower().rstrip(":") in ("commit message", "message"):
        lines.pop(0)
    if lines:
        first = lines[0].strip()
        if first.lower().startswith(("commit message:", "message:")):
            first = first.split(":", 1)[1].strip()
        if len(first) > 1 and first[0] == first[-1] and first[0] in "\"'`":
            first = first[1:-1].strip()
        lines[0] = first
    return "\n".join(lines).strip()


def workspace_root(path) -> Path:
    return Path(path).expanduser().resolve()
