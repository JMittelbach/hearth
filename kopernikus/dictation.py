"""Dictation for the chat's microphone button: speech to text on this Mac.

macOS only. A small helper app (dictation.swift) is built on first use with the Swift
compiler of Apple's Command Line Tools and started through `open`, so macOS asks for
the microphone and speech recognition in the helper's own name ("Kopernikus Dictation")
rather than in the name of the server's Python. The words stay on the Mac whenever the
language can be recognized on the device.

The helper writes JSON lines to a file in ~/.kopernikus/dictation; state() reads them.
One dictation runs at a time. Its file is deleted as soon as the text has been read."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import plistlib
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

from . import config

log = logging.getLogger("kopernikus.dictation")

APP_NAME = "Kopernikus Dictation"
BUNDLE_ID = "local.kopernikus.dictation"
EXE = "dictate"
SOURCE = Path(__file__).with_name("dictation.swift")
START_SECONDS = 20          # time for the helper to say anything (it may ask for permission)
ASK_SECONDS = 120           # ... once it waits for the user to allow the microphone


def app_path() -> Path:
    return config.HOME / "bin" / f"{APP_NAME}.app"


def _exe() -> Path:
    return app_path() / "Contents" / "MacOS" / EXE


def _stamp() -> Path:
    return app_path() / "Contents" / "Resources" / "source.sha256"


def _source_hash() -> str:
    return hashlib.sha256(SOURCE.read_bytes()).hexdigest()


def built() -> bool:
    """The helper exists and was built from this version's source. (Rebuilding changes
    its signature, and macOS then asks for the permissions again: only when needed.)"""
    try:
        return _exe().is_file() and _stamp().read_text().strip() == _source_hash()
    except OSError:
        return False


def status() -> dict:
    if sys.platform != "darwin":
        return {"available": False, "reason": "Dictation needs macOS."}
    if built():
        return {"available": True, "ready": True}
    if shutil.which("swiftc"):
        return {"available": True, "ready": False}
    return {"available": False,
            "reason": "Dictation needs Apple's Command Line Tools. Install them with: xcode-select --install"}


def build():
    """Compile the helper into an app bundle (a few seconds), signed for this Mac only."""
    swiftc = shutil.which("swiftc")
    if not swiftc:
        raise RuntimeError(status()["reason"])
    app = app_path()
    app.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".build-", dir=app.parent))
    try:
        bundle = tmp / app.name
        (bundle / "Contents" / "MacOS").mkdir(parents=True)
        (bundle / "Contents" / "Resources").mkdir()
        r = subprocess.run([swiftc, "-O", "-swift-version", "5", "-o",
                            str(bundle / "Contents" / "MacOS" / EXE), str(SOURCE),
                            "-framework", "Speech", "-framework", "AVFoundation"],
                           capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            log.warning("could not build the dictation helper:\n%s", r.stderr[-4000:])
            raise RuntimeError("Could not build the dictation helper: "
                               + (r.stderr.strip().splitlines() or ["swiftc failed"])[-1])
        info = {
            "CFBundleIdentifier": BUNDLE_ID, "CFBundleName": APP_NAME,
            "CFBundleDisplayName": APP_NAME, "CFBundleExecutable": EXE,
            "CFBundlePackageType": "APPL", "CFBundleVersion": "1",
            "CFBundleShortVersionString": "1.0", "LSMinimumSystemVersion": "13.0",
            "LSUIElement": True,           # no Dock icon, no menu bar
            "NSMicrophoneUsageDescription":
                "Kopernikus listens while you dictate a message, and only then.",
            "NSSpeechRecognitionUsageDescription":
                "Kopernikus turns what you dictate into text, on this Mac whenever the language allows.",
        }
        with open(bundle / "Contents" / "Info.plist", "wb") as f:
            plistlib.dump(info, f)
        (bundle / "Contents" / "Resources" / "source.sha256").write_text(_source_hash())
        if shutil.which("codesign"):
            subprocess.run(["codesign", "--force", "--sign", "-", "--identifier", BUNDLE_ID,
                            str(bundle)], capture_output=True, timeout=120)
        old = None
        if app.exists():
            old = app.with_name(f".old-{uuid.uuid4().hex[:6]}.app")
            app.rename(old)
        bundle.rename(app)
        if old is not None:
            shutil.rmtree(old, ignore_errors=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    log.info("built %s", app)


def _folder() -> Path:
    d = config.HOME / "dictation"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _read(path: Path) -> list:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for line in raw.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass                        # a line still being written
    return out


def _is_helper(pid: int) -> bool:
    """Only ever signal our own helper, never a process that took over its number."""
    if pid <= 1 or pid == os.getpid():
        return False
    try:
        r = subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True,
                           text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.stdout.strip().endswith(f"{APP_NAME}.app/Contents/MacOS/{EXE}")


class Dictation:
    """The one dictation that may run at a time."""

    def __init__(self, launcher=None):
        self._lock = threading.Lock()
        self._cur: dict | None = None
        self._launch = launcher or self._open

    @staticmethod
    def _open(out: Path, lang: str):
        argv = ["open", "-n", "-g", "-j", "-a", str(app_path()), "--args", "--out", str(out)]
        if lang:
            argv += ["--lang", lang]
        subprocess.run(argv, check=True, capture_output=True, timeout=30)

    def start(self, lang: str = "") -> dict:
        lang = "".join(c for c in (lang or "") if c.isalnum() or c in "-_")[:20]
        with self._lock:
            if self._cur and not self._cur.get("done"):
                self._signal(self._cur)
            for f in _folder().glob("*.jsonl"):        # left by a crash
                try:
                    if time.time() - f.stat().st_mtime > 600:
                        f.unlink()
                except OSError:
                    pass
            if not built():
                build()
            did = uuid.uuid4().hex[:12]
            out = _folder() / f"{did}.jsonl"
            self._cur = {"id": did, "out": out, "t0": time.time(), "pid": None,
                         "stop_asked": False}
            try:
                self._launch(out, lang)
            except (OSError, subprocess.SubprocessError) as e:
                self._cur = None
                raise RuntimeError(f"Could not start dictation: {e}") from e
            return {"id": did}

    def _get(self, did: str) -> dict:
        cur = self._cur
        if not cur or cur["id"] != did:
            raise KeyError(did)
        return cur

    def state(self, did: str) -> dict:
        with self._lock:
            cur = self._get(did)
            if cur.get("done"):
                return cur["result"]
            lines = _read(cur["out"])
            res = {"state": "starting", "text": "", "final": False}
            for ln in lines:
                if "pid" in ln:
                    cur["pid"] = int(ln["pid"])
                if ln.get("state") == "listening":
                    res["state"] = "listening"
                    res["on_device"] = bool(ln.get("on_device"))
                    cur["listening"] = True
                if "partial" in ln:
                    res["text"] = str(ln["partial"])
                if "final" in ln:
                    res["text"], res["final"] = str(ln["final"]), True
                if "error" in ln:
                    res["state"], res["error"] = "error", str(ln["error"])
                    res["code"] = ln.get("code") or ""
                if ln.get("state") == "done":
                    cur["done"] = True
            if cur["stop_asked"] and cur["pid"] and not cur.get("signaled") and not cur.get("done"):
                self._signal(cur)               # Stop came before the helper was up
            waited = time.time() - cur["t0"]
            # silent for too long: it never started (or waits for an answer nobody gives)
            limit = START_SECONDS if cur["pid"] is None else ASK_SECONDS
            if not cur.get("done") and not cur.get("listening") and waited > limit:
                if cur["pid"]:
                    self._signal(cur)
                res.update(state="error", code="timeout",
                           error="Dictation did not start. If macOS asked for the microphone, allow it and try again.")
                cur["done"] = True
            if cur.get("done"):
                if res["state"] != "error":
                    res["state"] = "done"
                cur["result"] = res
                try:
                    cur["out"].unlink()     # what was said stays nowhere on disk
                except OSError:
                    pass
            return res

    def _signal(self, cur: dict):
        pid = cur.get("pid")
        if pid is None:
            for ln in _read(cur["out"]):
                if "pid" in ln:
                    pid = cur["pid"] = int(ln["pid"])
        if pid and _is_helper(pid):
            cur["signaled"] = True
            try:
                os.kill(pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass

    def stop(self, did: str) -> dict:
        """Stop listening; the final text follows in state()."""
        with self._lock:
            cur = self._get(did)
            if not cur.get("done"):
                cur["stop_asked"] = True
                self._signal(cur)
        return {"ok": True}
