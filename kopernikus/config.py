"""Paths and user settings. Settings live in ~/.kopernikus/config.json."""
import json
import os
import shutil
from pathlib import Path

HOME = Path(os.environ.get("KOPERNIKUS_HOME", Path.home() / ".kopernikus"))
SESSIONS_DIR = HOME / "sessions"
LOG_DIR = HOME / "logs"
ATTACH_DIR = HOME / "attachments"
CONFIG_FILE = HOME / "config.json"
AGENTS_FILE = HOME / "agents.json"

DEFAULTS = {
    "host": "127.0.0.1",
    "port": 7878,
    "model": "mlx-community/Qwen3.5-9B-4bit",
    "idle_unload_minutes": 20,     # free the model's memory after this long without use
    "max_context": 65536,          # tokens per chat
    "prefill_step": 512,           # fastest chunk size in bench/profile_prefill.py
    "max_tokens_per_step": 8192,
    "cached_sessions": 3,          # chats whose cache stays in memory
    "disk_cache_gb": 4,            # caches of recent chats on disk (0 = off), see kvstore.py
    "effort": "off",               # reasoning effort for new chats: off | low | medium | high
    "approval": "ask",             # default for new chats: ask | edits | all
    "max_steps": 60,               # tool steps per request before Kopernikus pauses
    "auto_compact": True,          # compact the context automatically when it gets full
    "auto_title": True,            # the model names each new chat after its first turn
    "compact_at": 0.8,             # ...at this share of max_context
    "always_ask": ["delete", "discard", "push", "sudo", "outside"],
    "auto_allow_readonly": True,   # read-only commands (ls, git status, ...) need no approval
    "sandbox": True,               # commands that run without approval run in the OS sandbox
    "allowed_commands": [],        # command prefixes that need no approval, e.g. "npm test"
    "notify": True,                # desktop notification when an agent finishes or needs you
    "theme": "dark",               # dark | light | system
    "accent": "violet",
    "show_memory": False,          # a small memory meter in the app, VS Code and the terminal
    "playful": True,               # Kopernikus waves his wand, says what he does in his own words, the odd dragon
    "dictation_language": "",      # the microphone button: "" = the Mac's language, or e.g. "de-DE"
    "terminal_shell": "",          # the web app's terminal: "" = the login shell
    "terminal_font_size": 13,
}

ACCENTS = ("violet", "blue", "teal", "green", "amber", "rose")
CONTEXT_SIZES = (16384, 32768, 65536, 131072)
EFFORTS = ("off", "low", "medium", "high")
DISK_CACHE_SIZES = (0, 2, 4, 8, 16, 32)
GUARD_NAMES = ("delete", "discard", "push", "install", "sudo", "outside")


def _bool(v):
    if not isinstance(v, bool):
        raise ValueError("expected true or false")
    return v


def _int(lo, hi):
    def check(v):
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise ValueError(f"expected a whole number from {lo} to {hi}")
        return v
    return check


def _choice(options):
    def check(v):
        if v not in options:
            raise ValueError(f"expected one of: {', '.join(map(str, options))}")
        return v
    return check


def _guards(v):
    if not isinstance(v, list) or any(g not in GUARD_NAMES for g in v):
        raise ValueError(f"expected a list of: {', '.join(GUARD_NAMES)}")
    return [g for g in GUARD_NAMES if g in v]


def _commands(v):
    if not isinstance(v, list) or any(not isinstance(c, str) for c in v):
        raise ValueError("expected a list of commands")
    out = []
    for c in v:
        c = " ".join(c.split())
        if c and c not in out:
            out.append(c[:200])
    return out[:100]


def _shell(v):
    if not isinstance(v, str) or len(v) > 200:
        raise ValueError("expected the path or name of a shell")
    v = v.strip()
    if v:
        path = os.path.expanduser(v)
        found = path if os.path.isabs(path) else shutil.which(v)
        if not found or not os.path.isfile(found) or not os.access(found, os.X_OK):
            raise ValueError(f"there is no program {v} on this computer")
    return v


def _language(v):
    if not isinstance(v, str) or len(v) > 20 or not all(c.isalnum() or c in "-_" for c in v):
        raise ValueError("expected a language code such as de-DE or en-US, or empty")
    return v


def _model(v):
    if not isinstance(v, str) or not v.strip() or len(v) > 200:
        raise ValueError("expected a model name")
    return v.strip()


# Settings the UI may change, with their checks.
EDITABLE = {
    "model": _model,
    "effort": _choice(EFFORTS),
    "approval": _choice(("ask", "edits", "all")),
    "idle_unload_minutes": _int(0, 24 * 60),
    "max_context": _choice(CONTEXT_SIZES),
    "max_steps": _int(5, 500),
    "auto_compact": _bool,
    "always_ask": _guards,
    "auto_allow_readonly": _bool,
    "sandbox": _bool,
    "allowed_commands": _commands,
    "notify": _bool,
    "theme": _choice(("dark", "light", "system")),
    "accent": _choice(ACCENTS),
    "show_memory": _bool,
    "playful": _bool,
    "disk_cache_gb": _choice(DISK_CACHE_SIZES),
    "dictation_language": _language,
    "terminal_shell": _shell,
    "terminal_font_size": _int(10, 24),
}


def validate(key: str, value):
    if key not in EDITABLE:
        raise ValueError(f"unknown setting: {key}")
    try:
        return EDITABLE[key](value)
    except ValueError as e:
        raise ValueError(f"{key}: {e}") from None


def public(cfg: dict) -> dict:
    return {k: cfg[k] for k in EDITABLE}


def load() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        try:
            cfg.update(json.loads(CONFIG_FILE.read_text()))
        except (OSError, ValueError):
            pass
    if "thinking" in cfg:          # older versions had an on/off switch
        if cfg.pop("thinking") and cfg.get("effort", "off") == "off":
            cfg["effort"] = "high"
    if cfg.get("effort") not in EFFORTS:
        cfg["effort"] = "off"
    return cfg


def effort_of(settings: dict) -> str:
    """Reasoning effort of a chat or agent; older ones stored a thinking switch."""
    e = (settings or {}).get("effort")
    if e in EFFORTS:
        return e
    return "high" if (settings or {}).get("thinking") else "off"


def save(cfg: dict) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    changed = {k: v for k, v in cfg.items() if DEFAULTS.get(k) != v}
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(changed, indent=2))
    os.replace(tmp, CONFIG_FILE)


def token() -> str:
    """Per-install secret that VS Code webviews must send (see server._allowed)."""
    path = HOME / "token"
    try:
        value = path.read_text().strip()
        if len(value) >= 32:
            return value
    except OSError:
        pass
    import secrets
    value = secrets.token_urlsafe(32)
    HOME.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(value + "\n")
    os.chmod(path, 0o600)
    return value
