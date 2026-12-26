"""The model catalog and model downloads.

The catalog lists models whose chat format Kopernikus reads (dialects.py), from several
families. For each one it works out what this computer can do with it (hardware.py):
whether it fits into the memory a model may use, and about how fast it writes. Any other
MLX model on Hugging Face can be downloaded by name.

Each download runs in a child process (python -m kopernikus.models <repo>), so it can be
stopped at any time. Hugging Face keeps what was already fetched, and the next download
of the same model continues from there.
"""
import importlib.util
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

from . import hardware

PATTERNS = ["*.json", "*.safetensors", "*.jinja", "*.txt", "*.model", "*.tiktoken"]
REPO_RE = re.compile(r"^[A-Za-z0-9][\w.-]*/[\w.-]+$")

# The families in the catalog, in the order they are shown: key -> (name, maker).
FAMILIES = {
    "qwen": ("Qwen", "Alibaba"),
    "mistral": ("Mistral", "Mistral AI"),
    "deepseek": ("DeepSeek", "DeepSeek"),
    "inkling": ("Inkling", "Thinking Machines"),
    "gemma": ("Gemma", "Google"),
    "gpt-oss": ("gpt-oss", "OpenAI"),
    "glm": ("GLM", "Z.ai"),
    "nemotron": ("Nemotron", "NVIDIA"),
    "granite": ("Granite", "IBM"),
    "llama": ("Llama", "Meta"),
}

# What a model may need besides mlx-lm, and the module that must be there for it.
RUNTIMES = {"vlm": "mlx_vlm", "audio": "mlx_audio"}


def _model(repo, name, family, size_gb, params_b, active_b=None, *, bits=4, moe=None, thinking=False,
           vision=False, tools="good", needs=(), text="", **flags) -> dict:
    """A catalog entry.
    size_gb: the download in GB (10^9 bytes), as Hugging Face lists it.
    params_b: billions of parameters. active_b: those that work on each word, when that
      is fewer: a mixture of experts (moe) reads only them, so it is fast for its size.
    tools: good, or basic for models that manage simple tool calls but lose track in
      long tasks.
    needs: software besides mlx-lm (vlm: mlx-vlm, audio: mlx-audio).
    vision: Kopernikus can show it images (so far only Qwen models).
    uncensored: its refusals were removed (abliterated). Shown with a warning and never
      picked by itself: no recommendation, no short name unless the words ask for it."""
    return {"id": repo, "name": name, "family": family, "maker": FAMILIES[family][1], "bits": bits,
            "size_gb": size_gb, "params_b": params_b, "active_b": active_b or params_b,
            "moe": bool(active_b) if moe is None else moe, "thinking": thinking, "vision": vision,
            "tools": tools, "needs": list(needs), "text": text, **flags}


CATALOG = [
    # Qwen: the family Kopernikus is tested with most.
    _model("mlx-community/Qwen3.5-2B-4bit", "Qwen3.5 2B", "qwen", 1.8, 2, thinking=True, vision=True,
           tools="basic", text="The smallest. For computers with 8 GB of memory."),
    _model("mlx-community/Qwen3.5-4B-4bit", "Qwen3.5 4B", "qwen", 3.1, 4, thinking=True, vision=True,
           text="Small and quick, for simple tasks."),
    _model("mlx-community/Qwen3.5-9B-4bit", "Qwen3.5 9B", "qwen", 6.0, 9, thinking=True, vision=True,
           text="Fast and reliable with tools. The default.", default=True),
    _model("mlx-community/Qwen3.6-27B-4bit", "Qwen3.6 27B", "qwen", 16.1, 27, thinking=True, vision=True,
           text="Smart and careful, but slower: all 27B parameters work on each word."),
    _model("mlx-community/Qwen3.6-35B-A3B-4bit", "Qwen3.6 35B-A3B", "qwen", 20.4, 35, 3, thinking=True,
           vision=True, text="Smarter and still quick: 3B of its 35B parameters work on each word."),
    _model("mlx-community/Qwen3-Coder-30B-A3B-Instruct-4bit", "Qwen3 Coder 30B-A3B", "qwen", 17.2, 30, 3,
           text="Trained for code. Answers without thinking."),
    _model("mlx-community/Qwen4-35B-A3B-3bit", "Qwen4 35B-A3B", "qwen", 25.2, 35, 3, bits=3, thinking=True,
           vision=True, needs=("vlm",), text="The newest Qwen, in 3 bit to fit 48 GB.", new=True),
    _model("mlx-community/Qwen4-35B-A3B-4bit", "Qwen4 35B-A3B", "qwen", 32.2, 35, 3, thinking=True,
           vision=True, needs=("vlm",), text="The newest Qwen in 4 bit, for 64 GB and more.", new=True),
    # Uncensored Qwen: community builds with the refusals removed ("abliterated"). Each one
    # was checked against the installed MLX without downloading it (names, shapes and
    # chat format of every weight), not run with real weights yet.
    _model("vanch007/Huihui-Qwen3.5-9B-abliterated-mlx-4bit", "Qwen3.5 9B Uncensored", "qwen", 6.0, 9,
           thinking=True, vision=True, uncensored=True,
           text="huihui-ai's abliterated Qwen3.5 9B: the default model without its refusals."),
    _model("mlx-community/Josiefied-Qwen3-8B-abliterated-v1-4bit", "Qwen3 8B Josiefied Uncensored", "qwen", 4.6, 8,
           thinking=True, uncensored=True,
           text="Gökdeniz Gülmez's Josiefied Qwen3 8B, abliterated and tuned to answer everything."),
    _model("vanch007/Huihui-Qwen3.6-35B-A3B-abliterated-mlx-4bit", "Qwen3.6 35B-A3B Uncensored", "qwen", 20.4, 35, 3,
           thinking=True, vision=True, uncensored=True,
           text="huihui-ai's abliterated Qwen3.6 35B-A3B: smart and quick, without refusals."),
    _model("mlx-community/Huihui-Qwen4-35B-A3B-abliterated-oQ3e-mtp", "Qwen4 35B-A3B Uncensored", "qwen", 30.9, 35, 3,
           bits=3, thinking=True, vision=True, needs=("vlm",), uncensored=True, new=True,
           text="huihui-ai's abliterated Qwen4, the best-known uncensored Qwen4. Mixed 3 to 8 bit."),
    _model("mlx-community/Qwen3.5-122B-A10B-4bit", "Qwen3.5 122B-A10B", "qwen", 69.6, 122, 10, thinking=True,
           vision=True, text="Large and capable: 10B of its 122B parameters work on each word."),
    # Mistral
    _model("mlx-community/Ministral-3-3B-Instruct-2512-4bit", "Ministral 3 3B", "mistral", 2.8, 3,
           tools="basic", text="Mistral's smallest, quick on small computers."),
    _model("mlx-community/Ministral-3-8B-Instruct-2512-4bit", "Ministral 3 8B", "mistral", 5.6, 8,
           text="A small and quick Mistral model."),
    _model("mlx-community/Ministral-3-14B-Instruct-2512-4bit", "Ministral 3 14B", "mistral", 8.5, 14,
           text="Mistral's middle size: a good balance of speed and skill."),
    _model("mlx-community/Ministral-3-14B-Reasoning-2512-4bit", "Ministral 3 14B Reasoning", "mistral", 8.5, 14,
           thinking=True, text="Thinks before it answers: better at hard problems, slower to reply."),
    _model("mlx-community/Devstral-Small-2-24B-Instruct-2512-4bit", "Devstral Small 2 24B", "mistral", 15.1, 24,
           text="Mistral's model for coding agents. Careful, a bit slower."),
    _model("mlx-community/Mistral-Small-4-119B-2603-4bit", "Mistral Small 4 119B", "mistral", 67.8, 119, 6.5,
           thinking=True, text="Mistral's large model: 6.5B of its 119B parameters work on each word."),
    # DeepSeek
    _model("mlx-community/DeepSeek-R1-0528-Qwen3-8B-4bit", "DeepSeek R1 8B", "deepseek", 4.6, 8, thinking=True,
           text="DeepSeek R1's reasoning, taught to an 8B Qwen3 model. Thinks long before it answers."),
    # Inkling
    _model("lmstudio-community/Inkling-2-Mini-MLX-4bit", "Inkling 2 Mini", "inkling", 17.3, 26, 2.5,
           thinking=True, needs=("vlm", "audio"), new=True,
           text="Thinking Machines' compact model: 2.5B of its 26B parameters work on each word."),
    # Gemma: E2B and E4B keep most of their parameters in tables that are read a little at a time.
    _model("mlx-community/gemma-4-e2b-it-4bit", "Gemma 4 E2B", "gemma", 3.6, 5, 2, moe=False, thinking=True,
           tools="basic", text="Google's smallest, for small computers."),
    _model("mlx-community/gemma-4-e4b-it-4bit", "Gemma 4 E4B", "gemma", 5.2, 8, 4, moe=False, thinking=True,
           text="Small and quick, from Google."),
    _model("mlx-community/gemma-4-12B-it-4bit", "Gemma 4 12B", "gemma", 6.8, 12, thinking=True,
           text="Google's middle size."),
    _model("mlx-community/gemma-4-26b-a4b-it-4bit", "Gemma 4 26B-A4B", "gemma", 15.4, 26, 4, thinking=True,
           text="Smart and quick: 4B of its 26B parameters work on each word."),
    _model("mlx-community/gemma-4-31b-it-4bit", "Gemma 4 31B", "gemma", 18.4, 31, thinking=True,
           text="Google's largest open model. Careful and slower."),
    # gpt-oss
    _model("mlx-community/gpt-oss-20b-MXFP4-Q8", "gpt-oss 20B", "gpt-oss", 12.1, 21, 3.6, thinking=True,
           text="OpenAI's open model. Quick, and it thinks as much as you ask."),
    _model("mlx-community/gpt-oss-120b-MXFP4-Q8", "gpt-oss 120B", "gpt-oss", 63.4, 117, 5.1, thinking=True,
           text="OpenAI's large open model: 5B of its 117B parameters work on each word."),
    # GLM
    _model("mlx-community/GLM-4.7-Flash-4bit", "GLM-4.7 Flash", "glm", 16.9, 30, 3, thinking=True,
           text="Z.ai's quick model, strong at code: 3B of its 30B parameters work on each word."),
    # Nemotron
    _model("mlx-community/NVIDIA-Nemotron-3-Nano-4B-4bit", "Nemotron 3 Nano 4B", "nemotron", 2.3, 4,
           thinking=True, tools="basic", text="NVIDIA's small model, quick on small computers."),
    _model("mlx-community/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-4bit", "Nemotron 3.5 Lightning 30B-A3B",
           "nemotron", 17.8, 30, 3, thinking=True,
           text="NVIDIA's quick model: 3B of its 30B parameters work on each word."),
    # Granite
    _model("mlx-community/granite-4.1-8b-4bit", "Granite 4.1 8B", "granite", 5.3, 8,
           text="IBM's compact model for everyday tasks."),
    _model("mlx-community/granite-4.1-30b-4bit", "Granite 4.1 30B", "granite", 18.1, 30,
           text="IBM's larger model. Careful and slower."),
    # Llama
    _model("mlx-community/Meta-Llama-3.1-8B-Instruct-4bit", "Llama 3.1 8B", "llama", 4.5, 8, tools="basic",
           text="Meta's well-known small model. Calls one tool at a time."),
    _model("mlx-community/Llama-3.3-70B-Instruct-4bit", "Llama 3.3 70B", "llama", 39.7, 70,
           text="Meta's large model. Slow: all 70B parameters work on each word."),
]


# ---------------------------------------------------------------- this computer

def memory_gb() -> float:
    """Installed memory in GB as computers are sold (2^30 bytes): 48.0 on a 48 GB Mac."""
    mem = hardware.memory_gb()
    if mem:
        return mem
    try:
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30, 1)
    except (ValueError, OSError, AttributeError):
        return 0.0


def budget_for(mem_gb: float | None = None) -> float:
    """GB a model may use: on this computer (None, or its own memory size) what Metal or
    the GPU allows; on a computer with mem_gb of memory, the usual share of it."""
    hw = hardware.info()
    if mem_gb is None or (hw.get("memory_gb") and abs(mem_gb - hw["memory_gb"]) < 0.5):
        return hw.get("model_gb") or 0.0
    if not mem_gb or mem_gb <= 0:
        return 0.0
    return round(mem_gb * (0.75 if mem_gb >= 36 else 2 / 3), 1)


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


def fit(size_gb: float, mem_gb: float | None = None, budget_gb: float | None = None) -> str:
    """fits | tight (runs, but the computer may slow down) | too_big | unknown.
    Measured against the memory a model may use (budget_gb, else budget_for(mem_gb)):
    about three quarters of the memory on a Mac, the GPU's own memory on an NVIDIA card."""
    budget = budget_for(mem_gb) if budget_gb is None else budget_gb
    if not budget or not size_gb:
        return "unknown"
    need = size_gb * 1e9 / 2 ** 30 * 1.15 + 2.5
    if need <= budget * 0.92:
        return "fits"
    if need <= budget * 1.1:
        return "tight"
    return "too_big"


def speed(m: dict, hw: dict | None = None) -> int | None:
    """About how many tokens per second a model writes here. Writing a token reads every
    weight that works on it once, so memory bandwidth sets the pace; a mixture of experts
    reads only its active part, with some overhead for choosing the experts."""
    hw = hardware.info() if hw is None else hw
    bandwidth, size = hw.get("bandwidth_gbs"), m.get("size_gb")
    if not bandwidth or not size:
        return None
    params = m.get("params_b") or 1
    read = size * min(1.0, (m.get("active_b") or params) / params)
    return round((0.4 if m.get("moe") else 0.65) * bandwidth / max(read, 0.3))


SPEEDS = {"fast": "Fast", "ok": "Medium speed", "slow": "Slow"}


def speed_word(tps: int | None) -> str | None:
    """fast (25 tokens/s and more), ok (12 and more), slow, or None when unknown."""
    if not tps:
        return None
    return "fast" if tps >= 25 else "ok" if tps >= 12 else "slow"


def missing(m: dict) -> list:
    """What the installed Kopernikus lacks to run this model (kop update installs it)."""
    return [n for n in m.get("needs") or () if importlib.util.find_spec(RUNTIMES.get(n, n)) is None]


def recommended(mem_gb: float | None = None) -> str:
    """The default model if it fits, otherwise the largest model that fits, Qwen first."""
    budget = budget_for(mem_gb)
    default = next(m for m in CATALOG if m.get("default"))
    if not budget or fit(default["size_gb"], budget_gb=budget) == "fits":
        return default["id"]
    ok = [m for m in CATALOG if not missing(m) and not m.get("uncensored")
          and fit(m["size_gb"], budget_gb=budget) == "fits"]
    pool = [m for m in ok if m["family"] == "qwen"] or ok
    if pool:
        return max(pool, key=lambda m: m["size_gb"])["id"]
    return min(CATALOG, key=lambda m: m["size_gb"])["id"]


def smarter(view: list, rec: str | None = None) -> str | None:
    """The smartest model that still runs well here (it fits, is quick enough and good
    with tools), when that is a bigger one than the recommended model."""
    ok = [m for m in view if m.get("fit") == "fits" and not m.get("update") and m.get("tools") == "good"
          and m.get("speed") in ("fast", "ok") and not m.get("uncensored")]
    if not ok:
        return None
    best = max(ok, key=lambda m: (m["params_b"], bool(m.get("new")), m["size_gb"]))
    base = next((m for m in view if m["id"] == rec), None)
    if base is not None and best["params_b"] <= base.get("params_b", 0):
        return None
    return best["id"]


def _key(s: str) -> str:
    return re.sub(r"[\s_.-]", "", s.lower())


def _words(text: str) -> list:
    return [k for k in (_key(w) for w in re.split(r"[\s_/-]+", text or "")) if k]


def _choose(hits: list, budget: float, hw: dict) -> dict:
    """Of several catalog models: one that fits, is not slow and is the largest, the
    earlier family first; else one that is tight; else the smallest."""
    def rank(m):
        return (not missing(m), (speed(m, hw) or 99) >= 12, -list(FAMILIES).index(m["family"]),
                m["params_b"], m["size_gb"])
    for want in (("fits", "unknown"), ("tight",)):
        ok = [m for m in hits if fit(m["size_gb"], budget_gb=budget) in want]
        if ok:
            return max(ok, key=rank)
    return min(hits, key=lambda m: m["size_gb"])


UNCENSORED_WORDS = ("uncensor", "ablit", "huihui", "josie")


def resolve(name: str, mem_gb: float | None = None) -> str:
    """A Hugging Face name, or a catalog model by a short name such as "qwen4", "9b",
    "mistral" or "gemma". Several matches: the default model, else the best one for this
    computer (see _choose)."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Give a model name, such as qwen4 or mlx-community/Qwen3.5-9B-4bit.")
    if REPO_RE.match(name) or (name.startswith(("/", ".", "~")) and Path(name).expanduser().is_dir()):
        return name
    words = _words(name)

    def family(m):
        # "mistral", "gemma", "google", "gpt-oss": every model of the family
        return _key(name) in {_key(m["family"]), _key(FAMILIES[m["family"]][0]), _key(m["maker"])}

    def by_words(m, wide=False):
        # Each word starts a word of the name (also of the family and maker, when wide):
        # "4b" is Qwen3.5 4B, not Gemma 4 E4B.
        mine = _words(" ".join((m["name"], FAMILIES[m["family"]][0], m["maker"]) if wide else (m["name"],)))
        return all(any(t.startswith(w) for t in mine) for w in words)

    def by_text(m):
        text = _key(m["name"] + m["id"].split("/")[-1] + FAMILIES[m["family"]][0] + m["maker"])
        return all(w in text for w in words)

    # an uncensored model only when the words ask for one ("uncensored", "abliterated")
    asked = any(w.startswith(UNCENSORED_WORDS) for w in words)
    pool = [m for m in CATALOG if asked or not m.get("uncensored")]
    hits = []
    for test in (family, by_words, lambda m: by_words(m, wide=True), by_text):
        hits = [m for m in pool if words and test(m)]
        if hits:
            break
    if asked:                           # "qwen4 uncensored": the uncensored one, not every Qwen4
        hits = [m for m in hits if m.get("uncensored")] or hits
    if not hits:
        names = ", ".join(v[0].lower() for v in FAMILIES.values())
        raise ValueError(f"Unknown model {name!r}. Give a Hugging Face name such as "
                         f"mlx-community/Qwen3.5-9B-4bit, or a short name ({names}, 9b, ...).")
    for m in hits:
        if m.get("default"):
            return m["id"]
    return _choose(hits, budget_for(mem_gb), hardware.info())["id"]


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


def catalog_view(installed: set, mem_gb: float | None = None, hw: dict | None = None) -> list:
    """The catalog for this computer: what fits, how fast it writes, what is downloaded."""
    hw = hardware.info() if hw is None else hw
    budget = budget_for(mem_gb)
    runs = hw.get("supported", True)
    out = []
    for m in CATALOG:
        tps = speed(m, hw) if runs else None
        out.append({**m, "family_name": FAMILIES[m["family"]][0], "installed": m["id"] in installed,
                    "partial": m["id"] not in installed and partial(m["id"]),
                    "fit": fit(m["size_gb"], budget_gb=budget) if runs else "unknown",
                    "need_gb": need_gb(m["size_gb"]), "tps": tps, "speed": speed_word(tps),
                    "update": bool(missing(m))})
    return out


def overview(installed: set, mem_gb: float | None = None) -> dict:
    """What /api/models adds about the catalog: this computer, the catalog for it, the
    families and the picks (where to start, and a smarter model that still runs well)."""
    hw = hardware.info()
    view = catalog_view(installed, mem_gb, hw)
    rec = recommended(mem_gb)
    return {"hardware": hw, "catalog": view, "recommended": rec, "smarter": smarter(view, rec),
            "families": [{"id": k, "name": v[0], "maker": v[1]} for k, v in FAMILIES.items()]}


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
