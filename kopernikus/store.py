"""Chat files: one small compressed file per chat, never half written.

A chat is saved after every step. Its file is xz-compressed JSON Lines: the first line
holds what the chat list shows (title, project, times), the second line the whole chat.
Chats compress very well, because tool output is kept twice (once for the screen, once
for the model): files are typically 10 to 20 times smaller than plain JSON. The chat
list reads only the first line of each file, so a long history of chats costs neither
time nor memory until a chat is opened.

Every write goes to a temporary file that is synced to disk and then renamed over the
old file, so a crash or power cut leaves either the old or the new version, never a
broken one. Older Kopernikus versions wrote plain `<id>.json`; those still load and are
converted the next time they are saved.
"""
import json
import lzma
import os
import threading
import time
from pathlib import Path

SUFFIX = ".jsonl.xz"
LEGACY = ".json"
ERRORS = (OSError, ValueError, lzma.LZMAError, EOFError, UnicodeDecodeError)


def dump(meta: dict, data: dict) -> bytes:
    body = json.dumps(data, ensure_ascii=False).encode()
    head = json.dumps({**meta, "raw_bytes": len(body)}, ensure_ascii=False).encode()
    return head + b"\n" + body


def compress(raw: bytes) -> bytes:
    # the dictionary spans the whole chat (up to 16 MB), so output that appears twice is
    # stored once
    size = min(16 << 20, max(1 << 20, 1 << max(0, len(raw) - 1).bit_length()))
    return lzma.compress(raw, format=lzma.FORMAT_XZ,
                         filters=[{"id": lzma.FILTER_LZMA2, "preset": 1, "dict_size": size}])


def write(path: Path, raw: bytes):
    """Replace `path` with the compressed `raw`, atomically."""
    data = compress(raw)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def read(path: Path) -> dict:
    """The whole chat (either format)."""
    if path.name.endswith(SUFFIX):
        text = lzma.decompress(path.read_bytes()).decode()
        head, sep, body = text.partition("\n")
        return json.loads(body if sep else head)
    return json.loads(path.read_text())


def read_meta(path: Path) -> dict:
    """The chat list's line of a compressed chat file (decompresses only that much)."""
    with lzma.open(path, "rb") as f:
        meta = json.loads(f.readline())
    if not isinstance(meta, dict) or "id" not in meta:
        raise ValueError("no chat summary")
    return meta


def chat_files(folder: Path) -> dict:
    """{chat id: file} for all chats in `folder`; a converted file wins over its old one."""
    out = {}
    try:
        entries = list(folder.iterdir())
    except OSError:
        return out
    for p in entries:
        name = p.name
        if name.endswith(SUFFIX):
            sid = name[:-len(SUFFIX)]
        elif name.endswith(LEGACY):
            sid = name[:-len(LEGACY)]
            if sid in out:
                continue
        elif name.startswith(".") and name.endswith(".tmp"):
            _remove_stale(p)
            continue
        else:
            continue
        if sid.isalnum():
            out[sid] = p
    return out


def _remove_stale(p: Path):
    """A temporary file left behind by a crash."""
    try:
        if time.time() - p.stat().st_mtime > 3600:
            p.unlink()
    except OSError:
        pass
