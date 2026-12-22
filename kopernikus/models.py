"""The model catalog and model downloads.

The catalog lists models that work well with Kopernikus: Qwen models, whose tool-call
format Kopernikus reads. Any other MLX model on Hugging Face can be downloaded by name.

Each download runs in a child process (python -m kopernikus.models <repo>), so it can be
stopped at any time. Hugging Face keeps what was already fetched, and the next download
of the same model continues from there.
"""
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

PATTERNS = ["*.json", "*.safetensors", "*.jinja", "*.txt", "*.model", "*.tiktoken"]
REPO_RE = re.compile(r"^[A-Za-z0-9][\w.-]*/[\w.-]+$")

# size_gb: download size in GB (10^9 bytes), as Hugging Face lists it.
CATALOG = [
    {"id": "mlx-community/Qwen3.5-2B-4bit", "name": "Qwen3.5 2B", "bits": 4, "size_gb": 1.8,
     "vision": True, "thinking": True, "text": "The smallest. For computers with 8 GB of memory."},
    {"id": "mlx-community/Qwen3.5-4B-4bit", "name": "Qwen3.5 4B", "bits": 4, "size_gb": 3.1,
     "vision": True, "thinking": True, "text": "Small and quick, for simple tasks."},
    {"id": "mlx-community/Qwen3.5-9B-4bit", "name": "Qwen3.5 9B", "bits": 4, "size_gb": 6.0,
     "vision": True, "thinking": True, "text": "Fast and reliable with tools. The default.", "default": True},
    {"id": "mlx-community/Qwen3.5-35B-A3B-4bit", "name": "Qwen3.5 35B-A3B", "bits": 4, "size_gb": 20.4,
     "vision": True, "thinking": True,
     "text": "Smarter and still quick: 3B of its 35B parameters work on each word."},
    {"id": "mlx-community/Qwen3-Coder-30B-A3B-Instruct-4bit", "name": "Qwen3 Coder 30B-A3B", "bits": 4,
     "size_gb": 17.2, "vision": False, "thinking": False, "text": "Trained for code. Answers without thinking."},
    {"id": "mlx-community/Qwen4-35B-A3B-3bit", "name": "Qwen4 35B-A3B", "bits": 3, "size_gb": 25.2,
     "vision": True, "thinking": True, "text": "The newest Qwen, in 3 bit to fit 48 GB.", "new": True},
    {"id": "mlx-community/Qwen4-35B-A3B-4bit", "name": "Qwen4 35B-A3B", "bits": 4, "size_gb": 32.2,
     "vision": True, "thinking": True, "text": "The newest Qwen in 4 bit, for 64 GB and more.", "new": True},
]


# ---------------------------------------------------------------- this computer

def memory_gb() -> float:
    """Installed memory in GB as computers are sold (2^30 bytes): 48.0 on a 48 GB Mac."""
    try:
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30, 1)
    except (ValueError, OSError, AttributeError):
        return 0.0


def hub_cache() -> Path:
    from huggingface_hub import constants
    return Path(constants.HF_HUB_CACHE)


def free_disk_gb() -> float:
    p = hub_cache()
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return round(shutil.disk_usage(p).free / 1e9, 1)
    except OSError:
        return 0.0


def need_gb(size_gb: float) -> int:
    """Memory a model needs to run: its weights, its cache and some room to work."""
    return math.ceil(size_gb * 1e9 / 2 ** 30 * 1.15 + 2.5)


def fit(size_gb: float, mem_gb: float) -> str:
    """fits | tight (runs, but the computer may slow down) | too_big | unknown.
    The GPU may use about three quarters of the memory."""
    if not mem_gb or not size_gb:
        return "unknown"
    need = size_gb * 1e9 / 2 ** 30 * 1.15 + 2.5
    if need <= mem_gb * 0.75:
        return "fits"
    if need <= mem_gb * 0.9:
        return "tight"
    return "too_big"


def recommended(mem_gb: float) -> str:
    """The default model if it fits, otherwise the largest catalog model that does."""
    default = next(m for m in CATALOG if m.get("default"))
    if not mem_gb or fit(default["size_gb"], mem_gb) == "fits":
        return default["id"]
    ok = [m for m in CATALOG if fit(m["size_gb"], mem_gb) == "fits"]
    return max(ok, key=lambda m: m["size_gb"])["id"] if ok else CATALOG[0]["id"]


def _key(s: str) -> str:
    return re.sub(r"[\s_.-]", "", s.lower())


def resolve(name: str, mem_gb: float | None = None) -> str:
    """A Hugging Face name, or a catalog model by a short name such as "qwen4" or "9b".
    Several matches: the default model, else the largest one that fits this computer."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Give a model name, such as qwen4 or mlx-community/Qwen3.5-9B-4bit.")
    if REPO_RE.match(name) or (name.startswith(("/", ".", "~")) and Path(name).expanduser().is_dir()):
        return name
    words = [_key(w) for w in re.split(r"[\s_-]+", name) if _key(w)]

    def match(text):
        return [m for m in CATALOG if words and all(w in _key(text(m)) for w in words)]

    # The display names first: "4b" is Qwen3.5 4B, not every name that ends in 4bit.
    hits = match(lambda m: m["name"]) or match(lambda m: m["name"] + m["id"].split("/")[-1])
    if not hits:
        names = ", ".join(sorted({m["name"].split()[0].lower() for m in CATALOG}))
        raise ValueError(f"Unknown model {name!r}. Give a Hugging Face name such as "
                         f"mlx-community/Qwen3.5-9B-4bit, or a short name ({names}, 9b, ...).")
    for m in hits:
        if m.get("default"):
            return m["id"]
    mem = memory_gb() if mem_gb is None else mem_gb
    ok = [m for m in hits if fit(m["size_gb"], mem) in ("fits", "unknown")]
    return max(ok, key=lambda m: m["size_gb"])["id"] if ok else hits[0]["id"]


def entry(repo: str) -> dict | None:
    return next((m for m in CATALOG if m["id"] == repo), None)


def label(repo: str) -> str:
    """A short name for a model: the catalog name, or the repo name without its suffixes."""
    m = entry(repo)
    if m:
        return m["name"]
    name = (repo or "").rstrip("/").split("/")[-1]
    while True:
        short = re.sub(r"(?i)[-_](\d+bit|bf16|fp16|f16|mlx|dwq|instruct|it|chat)$", "", name)
        if short == name:
            break
        name = short
    return name.replace("_", " ").replace("-", " ").strip() or repo


# ---------------------------------------------------------------- words for people

def gb(n_bytes: float) -> str:
    g = (n_bytes or 0) / 1e9
    return f"{g:.0f} GB" if g >= 10 else f"{g:.1f} GB"


def _eta(s) -> str:
    if s is None or s <= 0:
        return ""
    if s < 60:
        return "less than a minute left"
    if s < 3600:
        return f"{round(s / 60)} min left"
    return f"{s / 3600:.1f} h left"


def download_line(d: dict | None) -> str:
    """45 % · 2.7 GB of 6.0 GB · 12 MB/s · 2 min left (the same words as the web app)."""
    if not d:
        return ""
    if not d.get("total"):
        return "Starting the download…"
    if (d.get("done") or 0) >= d["total"]:
        return f"100 % · {gb(d['total'])}"
    speed = d.get("speed") or 0
    parts = [f"{int(d.get('pct') or 0)} %", f"{gb(d.get('done'))} of {gb(d['total'])}",
             (f"{speed / 1e6:.0f} MB/s" if speed >= 1e8 else f"{speed / 1e6:.1f} MB/s") if speed else "",
             _eta(d.get("eta_s"))]
    return " · ".join(x for x in parts if x)


def fit_text(m: dict) -> str:
    """What a catalog entry (from catalog_view) means for this computer."""
    f, need = m.get("fit"), m.get("need_gb")
    return {"fits": "fits this computer", "tight": f"needs about {need} GB, may be slow here",
            "too_big": f"needs about {need} GB of memory"}.get(f, "")


def display_name(m: dict) -> str:
    """The catalog name, with the bits when two entries share it (Qwen4 35B-A3B 3-bit)."""
    twins = [x for x in CATALOG if x["name"] == m["name"]]
    return f"{m['name']} {m['bits']}-bit" if len(twins) > 1 else m["name"]


# ---------------------------------------------------------------- downloaded models

def _repo_dir(repo: str) -> Path:
    return hub_cache() / ("models--" + repo.replace("/", "--"))


def complete(path: Path) -> bool:
    """A model folder holds the config and every weight file its index lists."""
    if not (path / "config.json").is_file():
        return False
    index = path / "model.safetensors.index.json"
    if index.is_file():
        try:
            files = set(json.loads(index.read_text())["weight_map"].values())
        except (OSError, ValueError, KeyError, TypeError):
            return False
        return bool(files) and all((path / f).is_file() for f in files)
    return any(path.glob("*.safetensors"))


def local_path(repo: str) -> Path | None:
    """The folder of a fully downloaded model (or a local model folder), else None."""
    p = Path(repo).expanduser()
    if p.is_dir():
        return p if complete(p) else None
    if not REPO_RE.match(repo or ""):
        return None
    try:
        from huggingface_hub import snapshot_download
        path = Path(snapshot_download(repo, local_files_only=True, allow_patterns=["config.json"]))
    except Exception:  # noqa: BLE001 - not in the cache
        return None
    return path if complete(path) else None


def partial(repo: str) -> bool:
    """Part of the model was downloaded: a stopped download that can continue."""
    return REPO_RE.match(repo or "") is not None and _repo_dir(repo).is_dir() and local_path(repo) is None


def delete(repo: str) -> float:
    """Remove a model from the Hugging Face cache. Returns the GB freed.
    Hugging Face's own cleanup also removes large files kept in its shared blob store."""
    if not REPO_RE.match(repo or ""):
        raise ValueError("not a Hugging Face model name")
    folder = _repo_dir(repo)
    if not folder.is_dir():
        raise ValueError("This model is not downloaded")
    freed = 0
    from huggingface_hub import scan_cache_dir
    info = scan_cache_dir()
    for r in info.repos:
        if r.repo_type == "model" and r.repo_id == repo and r.revisions:
            plan = info.delete_revisions(*[rev.commit_hash for rev in r.revisions])
            freed = plan.expected_freed_size
            plan.execute()
    if folder.is_dir():   # a stopped download without a finished file
        freed += sum(f.stat().st_size for f in folder.rglob("*") if f.is_file() and not f.is_symlink())
        shutil.rmtree(folder, ignore_errors=True)
    return round(freed / 1e9, 1)


def catalog_view(installed: set, mem_gb: float) -> list:
    out = []
    for m in CATALOG:
        out.append({**m, "installed": m["id"] in installed, "partial": m["id"] not in installed and partial(m["id"]),
                    "fit": fit(m["size_gb"], mem_gb), "need_gb": need_gb(m["size_gb"])})
    return out


# ---------------------------------------------------------------- downloads

class Downloads:
    """Model downloads, each in its own child process."""

    def __init__(self, command=None):
        self._jobs = {}
        self._lock = threading.Lock()
        self.on_finish = None      # called as on_finish(job) once a download ends
        self._command = command or (lambda repo: [sys.executable, "-m", "kopernikus.models", repo])

    def start(self, repo: str, use: bool = False) -> dict:
        if not REPO_RE.match(repo or ""):
            raise ValueError("Give a Hugging Face model name such as mlx-community/Qwen3.5-9B-4bit")
        with self._lock:
            j = self._jobs.get(repo)
            if j and j["state"] == "downloading":
                j["use"] = j["use"] or use
                return self._public(j)
            env = dict(os.environ, PYTHONUNBUFFERED="1")
            proc = subprocess.Popen(self._command(repo),
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, env=env,
                                    start_new_session=True)
            j = {"repo": repo, "state": "downloading", "done": 0, "total": 0, "error": None,
                 "use": use, "proc": proc, "started": time.time(), "samples": deque(maxlen=40)}
            self._jobs[repo] = j
        threading.Thread(target=self._watch, args=(j,), name="download", daemon=True).start()
        return self._public(j)

    def _watch(self, j):
        proc = j["proc"]
        for line in proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            with self._lock:
                if "total" in msg:
                    j["total"] = int(msg["total"])
                if "done" in msg:
                    j["done"] = min(int(msg["done"]), j["total"] or int(msg["done"]))
                    j["samples"].append((time.time(), j["done"]))
                if msg.get("error"):
                    j["error"] = msg["error"]
        err = proc.stderr.read() if proc.stderr else ""
        code = proc.wait()
        for pipe in (proc.stdout, proc.stderr):
            if pipe:
                pipe.close()
        with self._lock:
            if j["state"] == "downloading":
                if code == 0 and not j["error"]:
                    j["state"], j["done"] = "done", j["total"]
                else:
                    j["state"] = "error"
                    j["error"] = j["error"] or _last_line(err) or f"The download stopped (exit {code})"
            j["ended"] = time.time()
        if self.on_finish:
            try:
                self.on_finish(self._public(j))
            except Exception:  # noqa: BLE001 - a callback must not kill the watcher
                pass

    def cancel(self, repo: str) -> bool:
        with self._lock:
            j = self._jobs.get(repo)
            if not j or j["state"] != "downloading":
                return False
            j["state"] = "cancelled"
            proc = j["proc"]
        _stop(proc)
        return True

    def get(self, repo: str) -> dict | None:
        with self._lock:
            j = self._jobs.get(repo)
            return self._public(j) if j else None

    def status(self) -> dict:
        """Running downloads, and those that ended in the last minute."""
        now = time.time()
        with self._lock:
            return {r: self._public(j) for r, j in self._jobs.items()
                    if j["state"] == "downloading" or now - j.get("ended", now) < 60}

    def active(self) -> bool:
        with self._lock:
            return any(j["state"] == "downloading" for j in self._jobs.values())

    def wait(self, repo: str, should_stop=None) -> dict:
        """Block until the download ends; returns its final state."""
        while True:
            j = self.get(repo)
            if j is None or j["state"] != "downloading":
                return j or {"state": "error", "error": "No such download"}
            if should_stop and should_stop():
                self.cancel(repo)
            time.sleep(0.2)

    def stop_all(self):
        with self._lock:
            procs = [j["proc"] for j in self._jobs.values() if j["state"] == "downloading"]
            for j in self._jobs.values():
                if j["state"] == "downloading":
                    j["state"] = "cancelled"
        for p in procs:
            _stop(p)

    @staticmethod
    def _public(j) -> dict:
        samples = list(j["samples"])
        speed = 0.0
        if len(samples) >= 2:
            recent = [s for s in samples if s[0] >= samples[-1][0] - 4] or samples
            t0, d0 = recent[0]
            t1, d1 = samples[-1]
            if t1 > t0:
                speed = max(0.0, (d1 - d0) / (t1 - t0))
        total, done = j["total"], j["done"]
        eta = (total - done) / speed if speed > 0 and total else None
        return {"repo": j["repo"], "state": j["state"], "done": done, "total": total,
                "pct": round(100 * done / total, 1) if total else 0.0,
                "speed": round(speed), "eta_s": round(eta) if eta is not None else None,
                "error": j["error"], "use": j["use"]}


def _stop(proc):
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        return
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            pass


def _last_line(text: str) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1][:300] if lines else ""


def _friendly(e: Exception, repo: str) -> str:
    chain, seen = [], e
    while seen is not None and len(chain) < 6:   # the real reason may sit underneath
        chain.append(seen)
        seen = seen.__cause__ or seen.__context__
    names = {type(x).__name__ for x in chain}
    if "GatedRepoError" in names:
        return f"{repo} needs a Hugging Face login and accepted terms (run `hf auth login`)."
    if "RepositoryNotFoundError" in names:
        return f"There is no model named {repo} on Hugging Face."
    if any(isinstance(x, OSError) and getattr(x, "errno", None) == 28 for x in chain):
        return "The disk is full."
    if names & {"ConnectError", "ConnectionError", "ConnectTimeout", "ReadTimeout", "TimeoutException",
                "LocalEntryNotFoundError", "OfflineModeIsEnabled", "DryRunError"}:
        return "Could not reach Hugging Face. Check the internet connection."
    return f"{type(e).__name__}: {e}"


# ---------------------------------------------------------------- the download process

def download(repo: str, emit) -> str:
    """Download a model, reporting {"total"} once and then {"done"} as bytes arrive.
    Used by the child process and by `kop pull`. Returns the model folder."""
    import tqdm
    from huggingface_hub import snapshot_download
    from huggingface_hub.utils import logging as hf_logging

    hf_logging.set_verbosity_error()    # no hints about tokens in the middle of the progress line
    bars, last, live = {}, [0.0], [False]
    total = have = 0
    devnull = open(os.devnull, "w")  # noqa: SIM115 - closed below

    class Bar(tqdm.tqdm):
        # Not Hugging Face's own tqdm class, so it passes no disable or name arguments,
        # and its bars (also those of the dry run) print nothing.
        def __init__(self, *args, **kwargs):
            kwargs.pop("name", None)
            kwargs["file"] = devnull
            kwargs["disable"] = False
            super().__init__(*args, **kwargs)

        def update(self, n=1):
            r = super().update(n)
            if live[0] and self.unit == "B":
                # Bytes received and bytes written: whichever is further along.
                bars[id(self)] = self.n
                now = time.time()
                if now - last[0] >= 0.25:
                    last[0] = now
                    emit({"done": min(total, have + max(bars.values()))})
            return r

    try:
        plan = snapshot_download(repo, allow_patterns=PATTERNS, dry_run=True, tqdm_class=Bar)
        names = {f.filename for f in plan}
        if "config.json" not in names or not any(n.endswith(".safetensors") for n in names):
            raise ValueError(f"{repo} is not an MLX model (it has no config.json and .safetensors files).")
        total = sum(f.file_size or 0 for f in plan)
        have = sum(f.file_size or 0 for f in plan if not f.will_download)   # from an earlier try
        free = shutil.disk_usage(_existing(hub_cache())).free
        if total - have + 1e9 > free:
            raise ValueError(f"Not enough disk space: the model needs {(total - have) / 1e9:.1f} GB, "
                             f"{free / 1e9:.1f} GB are free.")
        emit({"total": total, "done": have})
        live[0] = True
        path = snapshot_download(repo, allow_patterns=PATTERNS, tqdm_class=Bar)
    finally:
        devnull.close()
    emit({"done": total})
    return path


def _existing(p: Path) -> Path:
    while not p.exists() and p != p.parent:
        p = p.parent
    return p


def _main(argv) -> int:
    repo = argv[1] if len(argv) > 1 else ""

    def emit(msg):
        print(json.dumps(msg), flush=True)

    try:
        download(repo, emit)
        return 0
    except Exception as e:  # noqa: BLE001 - reported to the service
        emit({"error": _friendly(e, repo) if not isinstance(e, ValueError) else str(e)})
        return 1


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
