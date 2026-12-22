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
_status_cache: dict = {}


def confine(root: str, rel: str | None) -> Path:
    base = Path(root).expanduser().resolve()
    p = (base / (rel or "")).resolve()
    if p != base and base not in p.parents:
        raise ValueError("Path is outside the project")
    return p


def _git_status(root: str) -> dict:
    """abs path -> status code, cached for a moment (directory expansions come in bursts)."""
    hit = _status_cache.get(root)
    if hit and time.time() - hit[0] < 2.0:
        return hit[1]
    codes = {}
    try:
        st = gitops.status(root)
        for f in st.get("files", []):
            codes[f["abs"].rstrip("/")] = f["code"]
    except gitops.GitError:
        pass
    _status_cache[root] = (time.time(), codes)
    return codes


def forget(root: str):
    _status_cache.pop(root, None)


def list_dir(root: str, rel: str = "") -> dict:
    base = confine(root, rel)
    if not base.is_dir():
        raise ValueError(f"Not a folder: {rel}")
    try:
        entries = sorted(os.scandir(base), key=lambda e: (not e.is_dir(), e.name.lower()))
    except PermissionError:
        entries = []
    entries = [e for e in entries if e.name not in HIDDEN][:MAX_ENTRIES]
    codes = _git_status(root)
    ignored = gitops.ignored(root, [e.path for e in entries]) if codes is not None else set()
    out = []
    for e in entries:
        is_dir = e.is_dir()
        code = codes.get(e.path)
        if code is None and is_dir:
            prefix = e.path + "/"
            inner = {c for p, c in codes.items() if p.startswith(prefix)}
            if inner:
                code = "U" if inner == {"U"} else "M"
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
        out.append({"name": e.name, "dir": is_dir, "size": size, "git": code,
                    "ignored": e.path in ignored})
    rel_out = "" if base == Path(root).expanduser().resolve() else str(base.relative_to(
        Path(root).expanduser().resolve()))
    return {"path": rel_out, "entries": out, "truncated": len(entries) >= MAX_ENTRIES}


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
