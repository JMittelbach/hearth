"""File tree and file preview for the UI's Files panel.

Only serves folders that Kopernikus already works in (projects with chats or agents), and
never anything outside them.
"""
import os
import time
from pathlib import Path

from . import gitops

HIDDEN = {".git", ".DS_Store"}
MAX_ENTRIES = 3000
MAX_PREVIEW = 1_000_000
MAX_CHAIN = 8           # compact folders: a/b/c in one row, like VS Code
_status_cache: dict = {}
# A folder takes the color of its most important change, as in VS Code.
PRIORITY = {"!": 6, "D": 5, "M": 4, "R": 3, "A": 2, "C": 2, "U": 1}


def confine(root: str, rel: str | None) -> Path:
    base = Path(root).expanduser().resolve()
    p = (base / (rel or "")).resolve()
    if p != base and base not in p.parents:
        raise ValueError("Path is outside the project")
    return p


def _git_status(root: str) -> tuple:
    """(abs path -> code, folder -> code of its most important change), cached for a
    moment (directory expansions come in bursts)."""
    hit = _status_cache.get(root)
    if hit and time.time() - hit[0] < 2.0:
        return hit[1], hit[2]
    codes, folders = {}, {}
    try:
        st = gitops.status(root)
        for f in st.get("files", []):
            codes[f["abs"].rstrip("/")] = f["code"]
    except gitops.GitError:
        pass
    for path, code in codes.items():
        parent = os.path.dirname(path)
        while parent and parent != os.path.dirname(parent):
            old = folders.get(parent)
            if old is not None and PRIORITY.get(old, 0) >= PRIORITY.get(code, 0):
                break     # this folder and the ones above it already have it
            folders[parent] = code
            parent = os.path.dirname(parent)
    _status_cache[root] = (time.time(), codes, folders)
    return codes, folders


def forget(root: str):
    _status_cache.pop(root, None)


def _chain(path: str) -> list:
    """The folders below `path` while each one holds nothing but the next: ["manuscript"]
    for doc/manuscript/..., shown as "doc / manuscript"."""
    names = []
    for _ in range(MAX_CHAIN):
        kids = []
        try:
            with os.scandir(path) as it:
                for k in it:
                    if k.name in HIDDEN:
                        continue
                    kids.append(k)
                    if len(kids) > 1:
                        break
        except OSError:
            break
        if len(kids) != 1 or not kids[0].is_dir(follow_symlinks=False):
            break
        names.append(kids[0].name)
        path = kids[0].path
    return names


def list_dir(root: str, rel: str = "", fresh: bool = False) -> dict:
    base = confine(root, rel)
    if not base.is_dir():
        raise ValueError(f"Not a folder: {rel}")
    if fresh:
        forget(root)
    try:
        entries = sorted(os.scandir(base), key=lambda e: (not e.is_dir(), e.name.lower()))
    except PermissionError:
        entries = []
    entries = [e for e in entries if e.name not in HIDDEN][:MAX_ENTRIES]
    codes, folders = _git_status(root)
    ignored = gitops.ignored(root, [e.path for e in entries])
    compact = sum(1 for e in entries if e.is_dir()) <= 300
    out = []
    for e in entries:
        is_dir = e.is_dir()
        code = codes.get(e.path)
        if code is None and is_dir:
            code = folders.get(e.path)
        if code is None:   # inside an untracked folder
            parent = os.path.dirname(e.path)
            while len(parent) > len(root) and code is None:
                if codes.get(parent) == "U":
                    code = "U"
                parent = os.path.dirname(parent)
        try:
            size = None if is_dir else e.stat().st_size
        except OSError:
            size = None
        item = {"name": e.name, "dir": is_dir, "size": size, "git": code, "ignored": e.path in ignored}
        if is_dir and compact and not e.is_symlink():
            chain = _chain(e.path)
            if chain:
                item["chain"] = chain
        out.append(item)
    rel_out = "" if base == Path(root).expanduser().resolve() else str(base.relative_to(
        Path(root).expanduser().resolve()))
    return {"path": rel_out, "entries": out, "truncated": len(entries) >= MAX_ENTRIES}


def create(root: str, rel: str, is_dir: bool) -> dict:
    """A new empty file or folder, as from VS Code's New File and New Folder.
    Folders on the way are made too (a/b/notes.md)."""
    kind = "folder" if is_dir else "file"
    rel = (rel or "").strip().strip("/")
    parts = rel.split("/") if rel else []
    if not parts or any(x in ("", ".", "..") or x != x.strip() for x in parts):
        raise ValueError(f"Give a name for the new {kind}")
    if ".git" in parts or any(ord(ch) < 32 for ch in rel):
        raise ValueError(f"That is not a name for a {kind}")
    p = confine(root, rel)
    if p.exists() or p.is_symlink():
        raise ValueError(f"{rel} already exists")
    if is_dir:
        p.mkdir(parents=True)
    else:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "x"):
            pass
    forget(root)
    return {"path": str(p.relative_to(Path(root).expanduser().resolve())), "dir": is_dir}


def read_file(root: str, rel: str) -> dict:
    p = confine(root, rel)
    if not p.is_file():
        raise ValueError(f"File not found: {rel}")
    size = p.stat().st_size
    with open(p, "rb") as f:
        raw = f.read(MAX_PREVIEW + 1)
    binary = b"\0" in raw[:8192]
    out = {"path": rel, "abs": str(p), "size": size, "binary": binary,
           "truncated": len(raw) > MAX_PREVIEW}
    if not binary:
        text = raw[:MAX_PREVIEW].decode("utf-8", errors="replace")
        out["content"] = text
        out["lines"] = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
    return out
