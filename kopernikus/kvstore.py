"""Chat caches on disk, so a long chat goes on at once after a pause or a restart.

Reading a chat into the model takes time: about 2,000 tokens a second for Qwen3.5 9B
on an M5 Pro, so half a minute for a long agent chat. The engine keeps the caches of
the last few chats in memory (see engine.py). This store keeps them on disk as well:
when the model was unloaded after idle minutes, Kopernikus restarted, or a chat's cache
had to make room for others, the next message loads the file (a fraction of a second)
instead of reading the whole chat again. Results are exactly the same either way.

One file per chat and model, in mlx-lm's prompt cache format, with the tokens it holds
in the file's header. A file is used only when it was made by the same model and its
tokens are exactly the start of the new prompt; a file that no longer fits is deleted.
The files stay within a size budget (setting disk_cache_gb); the least recently used
go first. All writes go to a temporary file first, so a crash never leaves half a file.
"""
import base64
import hashlib
import json
import logging
import os
import shutil
import struct
import time
from array import array
from pathlib import Path

from . import config

log = logging.getLogger("kopernikus.kvstore")

FORMAT = "1"            # part of every file's model key; bump when the layout changes
MIN_TOKENS = 3072       # shorter chats are read again in about a second
MAX_FILES = 48
SUFFIX = ".safetensors"
FREE_DISK = 2 * 2**30   # never fill the disk: keep this much free


def root() -> Path:
    return config.HOME / "cache" / "kv"


def base_name(tokens) -> str:
    """File name of a shared prefix (system prompt and tools): one per distinct prefix,
    because the reasoning effort and the tool list are part of it."""
    return "base-" + hashlib.sha1(array("i", tokens).tobytes()).hexdigest()[:16]


def _pack(tokens) -> str:
    return base64.b64encode(array("i", tokens).tobytes()).decode()


def _unpack(text: str) -> list:
    a = array("i")
    a.frombytes(base64.b64decode(text))
    return a.tolist()


def read_meta(path: Path) -> dict:
    """The metadata of a safetensors file, without reading its arrays."""
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        if n > 64 * 2**20:
            raise ValueError("header too large")
        head = json.loads(f.read(n))
    return head.get("__metadata__") or {}


def _cache_bytes(cache) -> int:
    import mlx.core as mx
    from mlx.utils import tree_flatten
    return sum(v.nbytes for _, v in tree_flatten([c.state for c in cache])
               if isinstance(v, mx.array))


class KVStore:
    def __init__(self, cfg: dict):
        self.cfg = cfg

    def budget(self) -> int:
        return int(float(self.cfg.get("disk_cache_gb") or 0) * 2**30)

    def enabled(self) -> bool:
        return self.budget() > 0

    @staticmethod
    def model_key(model_id: str, model_path) -> str:
        import mlx_lm
        # the weights' sizes and times too: a model converted again into the same folder
        # must not get the old model's caches
        stamp = []
        folder = Path(model_path) if model_path else None
        if folder is not None:
            for f in sorted(folder.glob("*.safetensors*")) + [folder / "config.json"]:
                try:
                    st = f.stat()
                except OSError:
                    continue
                stamp.append(f"{f.name}:{st.st_size}:{st.st_mtime_ns}")
        text = (f"{FORMAT}\n{model_id}\n{model_path}\n{getattr(mlx_lm, '__version__', '')}\n"
                + "\n".join(stamp))
        return hashlib.sha1(text.encode()).hexdigest()[:16]

    def path(self, key: str, name: str) -> Path:
        return root() / key / f"{name}{SUFFIX}"

    # ------------------------------------------------------------------ engine thread

    def save(self, key: str, name: str, tokens, cache) -> bool:
        """Write a cache. Runs on the engine thread. True when the file was written."""
        import mlx.core as mx
        from mlx_lm.models import cache as mc
        if not self.enabled() or not tokens:
            return False
        if any(getattr(mc, type(c).__name__, None) is not type(c) for c in cache):
            return False                 # a cache type mlx-lm cannot load back
        size = _cache_bytes(cache)
        if size > self.budget():
            return False
        folder = root() / key
        folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(folder).free < size + FREE_DISK:
            log.warning("not saving the cache of %s: the disk is almost full", name)
            return False
        t0 = time.perf_counter()
        final = self.path(key, name)
        tmp = folder / f".{name}.{os.getpid()}.tmp{SUFFIX}"
        try:
            mx.eval([c.state for c in cache])
            from mlx_lm.models.cache import save_prompt_cache
            save_prompt_cache(str(tmp), cache, {"tokens": _pack(tokens), "format": FORMAT})
            os.replace(tmp, final)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        log.info("saved the cache of %s: %d tokens, %.0f MB in %.2fs", name, len(tokens),
                 final.stat().st_size / 2**20, time.perf_counter() - t0)
        self.trim(keep=final)
        return True

    def load(self, key: str, name: str, tokens, exact=False, longer_than=0, delete_stale=True):
        """(cache, n) when the file holds exactly tokens[:n] (all of `tokens` if exact,
        otherwise fewer, and more than `longer_than`), else None. A file that cannot be
        read, or that holds a different start, is deleted (unless delete_stale=False)."""
        path = self.path(key, name)
        if not self.enabled() or not path.exists():
            return None
        try:
            meta = read_meta(path)
            saved = _unpack(meta.get("0.tokens", ""))
        except (OSError, ValueError, struct.error) as e:
            log.warning("unreadable cache file %s (%s); deleted", path.name, e)
            path.unlink(missing_ok=True)
            return None
        n = len(saved)
        fits = n > 0 and (n == len(tokens) if exact else n < len(tokens)) and tokens[:n] == saved
        if not fits:
            if delete_stale:
                path.unlink(missing_ok=True)
            return None
        if n <= longer_than:
            return None
        import mlx.core as mx
        from mlx_lm.models.cache import load_prompt_cache
        t0 = time.perf_counter()
        try:
            cache = load_prompt_cache(str(path))
            mx.eval([c.state for c in cache])
        except Exception as e:  # noqa: BLE001 - a damaged file is just a cache miss
            log.warning("could not load cache file %s (%s); deleted", path.name, e)
            path.unlink(missing_ok=True)
            return None
        try:
            os.utime(path)               # recently used: trimmed last
        except OSError:
            pass
        log.info("loaded the cache of %s from disk: %d tokens in %.2fs", name, n,
                 time.perf_counter() - t0)
        return cache, n

    # ------------------------------------------------------------------ any thread

    def files(self) -> list:
        """[(mtime, size, path)] of all cache files, newest first."""
        out = []
        for p in root().glob(f"*/*{SUFFIX}"):
            try:
                st = p.stat()
            except OSError:
                continue
            if p.name.startswith("."):    # a write in progress, or left by a crash
                if time.time() - st.st_mtime > 3600:
                    p.unlink(missing_ok=True)
                continue
            out.append((st.st_mtime, st.st_size, p))
        out.sort(key=lambda f: f[0], reverse=True)
        return out

    def trim(self, keep: Path | None = None):
        """Delete the least recently used files beyond the budget."""
        budget, total, count = self.budget(), 0, 0
        for _, size, p in self.files():
            if p != keep and (total + size > budget or count >= MAX_FILES):
                p.unlink(missing_ok=True)
                continue
            total += size
            count += 1
        self._remove_empty_folders()

    def forget(self, name: str):
        """Delete the files of a chat (all models)."""
        for p in root().glob(f"*/{name}{SUFFIX}"):
            p.unlink(missing_ok=True)

    def usage(self) -> dict:
        files = self.files()
        return {"bytes": sum(f[1] for f in files), "files": len(files)}

    def clear(self) -> int:
        """Delete all cache files; returns the bytes freed."""
        freed = 0
        for _, size, p in self.files():
            p.unlink(missing_ok=True)
            freed += size
        self._remove_empty_folders()
        return freed

    def _remove_empty_folders(self):
        base = root()
        if not base.is_dir():
            return
        for d in base.iterdir():
            if d.is_dir():
                try:
                    d.rmdir()            # only succeeds when empty
                except OSError:
                    pass
