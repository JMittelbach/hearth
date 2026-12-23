"""This computer, as the model catalog needs it: the chip, the memory, how much of it a
model may use, and roughly how fast memory can be read (which sets how many tokens per
second a model writes).

Measured once per process: the hardware does not change while Kopernikus runs.

macOS: sysctl and ioreg for the chip and its GPU cores; Metal (through MLX) for the
memory the GPU may keep in use, about three quarters of the memory.
Linux: /proc for the processor and the memory; nvidia-smi for an NVIDIA GPU, whose
own memory then holds the model.
"""
import os
import platform
import re
import subprocess
import sys
import threading

_GIB = 2 ** 30
_lock = threading.Lock()
_cache = {}

# Memory bandwidth in GB/s as Apple lists it. Two numbers: the smaller chip of a kind
# (fewer GPU cores) and the larger one.
APPLE_BANDWIDTH = {
    "M1": 68, "M1 Pro": 200, "M1 Max": 400, "M1 Ultra": 800,
    "M2": 100, "M2 Pro": 200, "M2 Max": 400, "M2 Ultra": 800,
    "M3": 100, "M3 Pro": 150, "M3 Max": (300, 400), "M3 Ultra": 819,
    "M4": 120, "M4 Pro": 273, "M4 Max": (410, 546), "M4 Ultra": 1092,
    "M5": 153, "M5 Pro": 307, "M5 Max": (460, 614), "M5 Ultra": 1228,
}
# The larger Max chips: 40 GPU cores (M3 Max, M4 Max, M5 Max).
_BIG_MAX_CORES = 40

# NVIDIA cards by the words nvidia-smi uses for them (longest match first).
NVIDIA_BANDWIDTH = {
    "RTX 5090": 1792, "RTX 5080": 960, "RTX 5070 Ti": 896, "RTX 5070": 672, "RTX 5060 Ti": 448,
    "RTX 5060": 448, "RTX 4090": 1008, "RTX 4080 SUPER": 736, "RTX 4080": 717,
    "RTX 4070 Ti SUPER": 672, "RTX 4070 Ti": 504, "RTX 4070 SUPER": 504, "RTX 4070": 504,
    "RTX 4060 Ti": 288, "RTX 4060": 272, "RTX 3090 Ti": 1008, "RTX 3090": 936,
    "RTX 3080 Ti": 912, "RTX 3080": 760, "RTX 3070": 448, "RTX 3060 Ti": 448, "RTX 3060": 360,
    "RTX PRO 6000": 1792, "RTX 6000 Ada": 960, "RTX A6000": 768, "L40S": 864, "L40": 864,
    "L4": 300, "A10": 600, "A100": 1555, "H100": 3350, "H200": 4800, "B200": 8000,
    "GB10": 273, "T4": 320, "V100": 900,
}


def info(refresh: bool = False) -> dict:
    """{"system", "os", "arch", "chip", "gpu", "backend", "memory_gb", "model_gb",
    "bandwidth_gbs", "unified", "supported", "note", "summary"}. memory_gb and model_gb
    are in GB as computers are sold (2^30 bytes); model_gb is what a model may use."""
    with _lock:
        if refresh or not _cache:
            try:
                found = _mac() if sys.platform == "darwin" else _linux() if sys.platform.startswith("linux") else _other()
            except Exception:  # noqa: BLE001 - a guess is better than no catalog
                found = _other()
            _cache.clear()
            _cache.update(_finish(found))
        return dict(_cache)


def memory_gb() -> float:
    return info().get("memory_gb") or 0.0


def model_gb() -> float:
    """Memory a model may use on this computer, in GB."""
    return info().get("model_gb") or 0.0


# ---------------------------------------------------------------- macOS

def _mac() -> dict:
    chip = _sysctl("machdep.cpu.brand_string") or platform.processor() or "Mac"
    total = int(_sysctl("hw.memsize") or 0)
    arch = platform.machine()
    translated = _sysctl("sysctl.proc_translated") == "1"
    out = {"system": "macOS", "os": " ".join(x for x in ("macOS", platform.mac_ver()[0]) if x),
           "arch": arch, "chip": chip, "memory_bytes": total, "unified": True}
    if not chip.startswith("Apple"):
        out.update(backend=None, supported=False,
                   note="Kopernikus needs a Mac with Apple silicon (M1 or newer). This Mac has an Intel processor.")
        return out
    if translated or arch != "arm64":
        out.update(note="This Python runs through Rosetta, so MLX cannot use the GPU. "
                        "Install Kopernikus again with an arm64 Python.", supported=False)
    cores = _gpu_cores()
    out["gpu_cores"] = cores
    out["gpu"] = f"{cores}-core GPU" if cores else "GPU"
    out["backend"] = "metal"
    out["budget_bytes"] = _metal_budget()
    out["bandwidth_gbs"] = apple_bandwidth(chip, cores)
    return out


def apple_bandwidth(chip: str, gpu_cores: int | None = None) -> int | None:
    """GB/s for an Apple chip name such as "Apple M5 Pro"; a guess for newer kinds."""
    m = re.search(r"\b(M\d+)(?:\s+(Pro|Max|Ultra))?\b", chip or "")
    if not m:
        return None
    name = m.group(1) + (" " + m.group(2) if m.group(2) else "")
    value = APPLE_BANDWIDTH.get(name)
    if value is None:       # a chip newer than this table: as fast as the newest of its kind
        kind = m.group(2) or ""
        newest = [v for k, v in APPLE_BANDWIDTH.items() if (k.split(" ", 1)[1:] or [""])[0] == kind]
        value = newest[-1] if newest else None
    if isinstance(value, tuple):
        return value[1] if (gpu_cores or 0) >= _BIG_MAX_CORES else value[0]
    return value


def _gpu_cores() -> int | None:
    out = _run(["ioreg", "-rd1", "-c", "AGXAccelerator"])
    m = re.search(r'"gpu-core-count"\s*=\s*(\d+)', out or "")
    return int(m.group(1)) if m else None


def _metal_budget() -> int | None:
    """What Metal recommends as the GPU's working set, in bytes."""
    try:
        import mlx.core as mx
        get = getattr(mx, "device_info", None) or getattr(mx.metal, "device_info")
        return int(get().get("max_recommended_working_set_size") or 0) or None
    except Exception:  # noqa: BLE001 - MLX missing or no GPU: estimated below
        return None


def _sysctl(name: str) -> str:
    return (_run(["sysctl", "-n", name]) or "").strip()


# ---------------------------------------------------------------- Linux

def _linux() -> dict:
    meminfo = _read("/proc/meminfo")
    m = re.search(r"^MemTotal:\s+(\d+)\s*kB", meminfo or "", re.M)
    total = int(m.group(1)) * 1024 if m else 0
    out = {"system": "Linux", "os": _os_release() or "Linux", "arch": platform.machine(),
           "chip": _cpu_name(), "memory_bytes": total, "unified": False}
    gpu = _nvidia()
    backend = _mlx_backend()
    if gpu and backend != "cpu":
        out.update(gpu=gpu["name"], backend="cuda", bandwidth_gbs=nvidia_bandwidth(gpu["name"]))
        if gpu.get("memory_bytes"):
            out["budget_bytes"] = int(gpu["memory_bytes"] * 0.92)
        else:                    # one memory for processor and GPU (DGX Spark, Jetson)
            out["unified"] = True
            out["budget_bytes"] = int(total * 0.8)
    else:
        out.update(gpu=gpu["name"] if gpu else None, backend="cpu", budget_bytes=int(total * 0.6),
                   bandwidth_gbs=60)
        if gpu:
            out["note"] = ("Kopernikus uses MLX's CPU build here, not the GPU. "
                           "Install it again with KOPERNIKUS_MLX=cuda12 (or cuda13) to use the GPU.")
        else:
            out["note"] = "There is no NVIDIA GPU, so models run on the processor: only small ones are quick."
    return out


def nvidia_bandwidth(name: str) -> int | None:
    for key in sorted(NVIDIA_BANDWIDTH, key=len, reverse=True):
        if re.search(r"(?<![A-Za-z0-9])" + re.escape(key) + r"(?![A-Za-z0-9])", name or "", re.I):
            return NVIDIA_BANDWIDTH[key]
    return None


def _nvidia() -> dict | None:
    out = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    if not out:
        return None
    first = out.strip().splitlines()[0]
    name, _, mem = first.partition(",")
    try:
        mem_bytes = int(float(mem.strip()) * 2 ** 20)
    except ValueError:
        mem_bytes = 0            # "[N/A]": the GPU shares the computer's memory
    return {"name": name.strip(), "memory_bytes": mem_bytes}


def _mlx_backend() -> str | None:
    """cuda or cpu: which MLX build is installed (install.sh writes it into the venv)."""
    build = os.path.join(sys.prefix, "mlx-build")
    text = (_read(build) or "").strip()
    if text:
        return "cpu" if text == "cpu" else "cuda"
    try:
        import mlx.core as mx
        cuda = getattr(mx, "cuda", None)
        return "cuda" if cuda is not None and cuda.is_available() else "cpu"
    except Exception:  # noqa: BLE001
        return None


def _cpu_name() -> str:
    text = _read("/proc/cpuinfo") or ""
    for key in ("model name", "Model", "Hardware", "cpu model"):
        m = re.search(rf"^{key}\s*:\s*(.+)$", text, re.M)
        if m:
            return re.sub(r"\s+", " ", m.group(1)).strip()
    return platform.processor() or platform.machine() or "Processor"


def _os_release() -> str:
    m = re.search(r'^PRETTY_NAME="?([^"\n]+)"?', _read("/etc/os-release") or "", re.M)
    return m.group(1) if m else ""


def _other() -> dict:
    total = 0
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        pass
    return {"system": platform.system() or sys.platform, "os": platform.platform(terse=True),
            "arch": platform.machine(), "chip": platform.processor() or "", "memory_bytes": total,
            "backend": None, "supported": False, "unified": False,
            "note": "Kopernikus runs on macOS with Apple silicon and on Linux."}


# ---------------------------------------------------------------- shared

def _finish(d: dict) -> dict:
    total = d.pop("memory_bytes", 0) or 0
    budget = d.pop("budget_bytes", None)
    if not budget and total:
        budget = total * (0.75 if total >= 36 * _GIB else 0.66)
    mem = round(total / _GIB, 1)
    out = {"system": d.get("system"), "os": d.get("os"), "arch": d.get("arch"),
           "chip": d.get("chip") or "", "gpu": d.get("gpu"), "gpu_cores": d.get("gpu_cores"),
           "backend": d.get("backend"), "memory_gb": mem,
           "model_gb": round((budget or 0) / _GIB, 1), "bandwidth_gbs": d.get("bandwidth_gbs"),
           "unified": bool(d.get("unified")), "supported": d.get("supported", True),
           "note": d.get("note")}
    out["summary"] = summary(out)
    return out


def summary(hw: dict) -> str:
    """Apple M5 Pro · 20-core GPU · 48 GB memory, 37 GB of it for models.
    With an NVIDIA card: its name and memory, then the computer's memory."""
    parts = [hw.get("chip") or hw.get("system") or "This computer"]
    mem, budget = hw.get("memory_gb") or 0, hw.get("model_gb") or 0
    separate = hw.get("backend") == "cuda" and not hw.get("unified")
    if hw.get("gpu") and hw["gpu"] not in parts[0]:
        parts.append(f"{hw['gpu']} with {budget:.0f} GB for models" if separate and budget else hw["gpu"])
    if mem:
        words = f"{mem:g} GB memory"
        if budget and not separate:
            words += f", {budget:.0f} GB of it for models"
        parts.append(words)
    return " · ".join(parts)


def _run(cmd: list) -> str | None:
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return r.stdout if r.returncode == 0 else None


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None
