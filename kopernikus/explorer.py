"""File tree, the editor's files and raw files (PDFs, images) for the web app.

Only serves folders that Kopernikus already works in (projects with chats or agents), and
never anything outside them.
"""
import os
import stat
import tempfile
import time
from pathlib import Path

from . import gitops

HIDDEN = {".git", ".DS_Store"}
MAX_ENTRIES = 3000
MAX_PREVIEW = 1_000_000
MAX_SAVE = 5_000_000    # the largest text the editor saves (the request limit as well)
# Shown as they are (PDF viewer, <img>); everything else is text or "binary".
RAW_TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg",
             ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
             ".avif": "image/avif", ".bmp": "image/bmp", ".ico": "image/x-icon",
             ".svg": "image/svg+xml"}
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


def inside_git(root: str, p: Path) -> bool:
    """Does the resolved path lie in a .git folder of the project (any case: macOS
    folders ignore it; through a symlink too)? Writing there could make git run code."""
    base = Path(root).expanduser().resolve()
    try:
        parts = p.resolve().relative_to(base).parts
    except ValueError:
        return False
    return any(x.lower() == ".git" for x in parts)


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
    if any(x.lower() == ".git" for x in parts) or any(ord(ch) < 32 for ch in rel):
        raise ValueError(f"That is not a name for a {kind}")
    p = confine(root, rel)
    if inside_git(root, p):
        raise ValueError(f"That is not a name for a {kind}")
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


class Conflict(Exception):
    """The file changed (or went away) on disk since the editor read it."""

    def __init__(self, message: str, version: str | None):
        super().__init__(message)
        self.version = version


def version_of(st: os.stat_result) -> str:
    """What the editor sends back when it saves: the file must not have changed since."""
    return f"{st.st_mtime_ns}-{st.st_size}"


def kind_of(path: str | Path) -> str:
    ext = Path(path).suffix.lower()
    if ext == ".pdf":
        return "pdf"
    if ext in RAW_TYPES and ext != ".svg":      # an SVG is text, with a picture as preview
        return "image"
    return "text"


def read_file(root: str, rel: str) -> dict:
    p = confine(root, rel)
    if not p.is_file():
        raise ValueError(f"File not found: {rel}")
    st = p.stat()
    out = {"path": rel, "abs": str(p), "size": st.st_size, "version": version_of(st),
           "kind": kind_of(p), "binary": False, "truncated": False, "editable": False}
    if out["kind"] != "text":       # shown from /api/raw
        out["binary"] = True
        return out
    with open(p, "rb") as f:
        raw = f.read(MAX_PREVIEW + 1)
    out["truncated"] = truncated = len(raw) > MAX_PREVIEW
    if b"\0" in raw[:8192]:
        out["binary"] = True
        out["kind"] = "binary"
        return out
    chunk = raw[:MAX_PREVIEW]
    try:
        text, utf8 = chunk.decode("utf-8"), True
    except UnicodeDecodeError as e:
        if truncated and e.start >= len(chunk) - 3:     # cut inside the last character
            text, utf8 = chunk[:e.start].decode("utf-8", errors="replace"), True
        else:
            text, utf8 = chunk.decode("utf-8", errors="replace"), False
    out["content"] = text
    out["lines"] = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
    out["eol"] = "crlf" if "\r\n" in text else "lf"
    out["utf8"] = utf8
    out["editable"] = utf8 and not truncated
    return out


def file_meta(root: str, rel: str) -> dict:
    """Whether a file exists and its version: the editor asks this to notice changes."""
    p = confine(root, rel)
    try:
        st = p.stat()
    except OSError:
        return {"path": rel, "exists": False}
    if not stat.S_ISREG(st.st_mode):
        return {"path": rel, "exists": False}
    return {"path": rel, "exists": True, "version": version_of(st), "size": st.st_size, "kind": kind_of(p)}


def write_file(root: str, rel: str, content: str, version: str | None = None,
               eol: str = "lf", force: bool = False) -> dict:
    """Save the editor's text. With a version (from read_file) the file must not have
    changed on disk since; force writes anyway. Written to a new file that then takes
    the old one's place, so a crash never leaves half a file."""
    rel = (rel or "").strip().rstrip("/")
    if os.path.isabs(rel) or rel.startswith("~"):
        raise ValueError("Path is outside the project")
    parts = rel.split("/") if rel else []
    if not parts or any(x in ("", ".", "..") for x in parts):
        raise ValueError("Give the path of the file")
    if any(x.lower() == ".git" for x in parts):
        raise ValueError("Kopernikus does not write inside .git")
    if not isinstance(content, str):
        raise ValueError("content must be text")
    p = confine(root, rel)
    if inside_git(root, p):
        raise ValueError("Kopernikus does not write inside .git")
    if p.exists() and not p.is_file():
        raise ValueError(f"Not a file: {rel}")
    if not force:
        if p.exists():
            now = version_of(p.stat())
            if version and now != version:
                raise Conflict(f"{p.name} changed on disk since you opened it", now)
        elif version:
            raise Conflict(f"{p.name} was deleted on disk", None)
    if eol == "crlf":
        content = content.replace("\r\n", "\n").replace("\n", "\r\n")
    data = content.encode("utf-8")
    if len(data) > MAX_SAVE:
        raise ValueError("The file is larger than 5 MB; save it in another editor")
    mode = stat.S_IMODE(p.stat().st_mode) if p.exists() else 0o644
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd, tmp = tempfile.mkstemp(prefix="." + p.name + ".", suffix=".kop-save", dir=p.parent)
    except OSError:     # a folder we may not add files to: write the file in place
        with open(p, "wb") as f:
            f.write(data)
    else:
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, p)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    forget(root)
    st = p.stat()
    return {"path": rel, "version": version_of(st), "size": st.st_size}


def raw_file(root: str, rel: str) -> tuple:
    """(path, content type) of a PDF or picture in the project, for the viewer."""
    p = confine(root, rel)
    if not p.is_file():
        raise ValueError(f"File not found: {rel}")
    ctype = RAW_TYPES.get(p.suffix.lower())
    if ctype is None:
        raise ValueError("Only PDFs and pictures are shown this way")
    return p, ctype
