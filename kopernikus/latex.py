"""Compile LaTeX for the web app's editor.

Uses what this computer has: latexmk (TeX Live, MacTeX), Tectonic, or pdflatex, xelatex
and lualatex on their own. Runs in the document's folder with the TeX defaults (no full
shell escape; latexmk ignores a project's latexmkrc, which is Perl), and stops after a
few minutes.

A file may name its engine and its main file the way TeXShop, TeXstudio and VS Code read
them:  % !TEX program = xelatex   and   % !TEX root = ../main.tex
"""
import glob
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from .explorer import confine

TIMEOUT = 240           # seconds; Tectonic fetches the packages a document needs on first use
PROGRAMS = ("pdflatex", "xelatex", "lualatex")
# Where TeX distributions and Homebrew put their programs, for a service started
# without them on its PATH.
EXTRA_PATH = ("/Library/TeX/texbin", "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin",
              "~/.local/bin", "~/bin")
MAGIC = re.compile(r"^\s*%\s*!\s*TEX\s+(?:TS-)?(program|root)\s*=\s*(.+?)\s*$", re.I | re.M)
# Packages that only work with XeLaTeX or LuaLaTeX.
UNICODE_ONLY = re.compile(r"\\usepackage(?:\[[^\]]*\])?\{[^}]*\b(fontspec|unicode-math|polyglossia)\b")
FILE_LINE = re.compile(r"^(?:error: )?((?:\.{0,2}/)?[^\s:][^:\n]*\.(?:tex|ltx|sty|cls|bib|bbl|dtx|ins)):(\d+): (.+)$", re.M)
BANG = re.compile(r"^! (.+)$", re.M)
LINE_NO = re.compile(r"^l\.(\d+)", re.M)
MAX_ERRORS = 20

_busy: set = set()
_busy_lock = threading.Lock()


def search_path() -> str:
    extra = [os.path.expanduser(p) for p in EXTRA_PATH]
    extra += sorted(glob.glob("/usr/local/texlive/*/bin/*"), reverse=True)
    return os.pathsep.join([os.environ.get("PATH", "")] + extra)


def which(name: str) -> str | None:
    return shutil.which(name, path=search_path())


def engines() -> dict:
    """{name: path} of the LaTeX programs on this computer."""
    out = {}
    for name in ("latexmk", "tectonic") + PROGRAMS:
        path = which(name)
        if path:
            out[name] = path
    return out


def install_hint() -> str:
    if sys.platform == "darwin":
        return ("Install a LaTeX distribution to compile: MacTeX from tug.org/mactex, "
                "or the small Tectonic with: brew install tectonic")
    return ("Install a LaTeX distribution to compile, for example: "
            "sudo apt install texlive-latex-extra latexmk (or Tectonic from tectonic-typesetting.github.io)")


def magic(text: str) -> dict:
    """The % !TEX program and root comments of a file (TeX reads them at the very top)."""
    head = "\n".join(text.splitlines()[:40])
    return {k.lower(): v for k, v in MAGIC.findall(head)}


def _main_file(base: Path, path: Path, text: str) -> Path:
    """The document to compile for `path`: itself, the root it names, or the main file
    in its folder (or above it) that includes it."""
    root = magic(text).get("root")
    if root:
        target = (path.parent / root).resolve()
        if target != base and base not in target.parents:
            raise ValueError("% !TEX root points outside the project")
        if not target.is_file():
            raise ValueError(f"% !TEX root: {root} does not exist")
        if target.suffix.lower() not in (".tex", ".ltx"):
            raise ValueError("% !TEX root must name a .tex file")
        return target
    if "\\documentclass" in text:
        return path
    stem = path.stem
    folder = path.parent
    for _ in range(3):
        for cand in sorted(folder.glob("*.tex")):
            if cand == path:
                continue
            try:
                body = cand.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if "\\documentclass" in body and re.search(
                    r"\\(?:input|include|subfile)\{[^}]*\b" + re.escape(stem) + r"(?:\.tex)?\}", body):
                return cand
        if folder == base or base not in folder.parents:
            break
        folder = folder.parent
    raise ValueError(f"{path.name} has no \\documentclass. Compile the main file, "
                     "or name it on the first line: % !TEX root = main.tex")


def _program(text: str) -> str:
    want = (magic(text).get("program") or "").lower()
    if want in PROGRAMS:
        return want
    return "xelatex" if UNICODE_ONLY.search(text) else "pdflatex"


def command(found: dict, program: str, name: str) -> tuple:
    """(engine, argv) for compiling `name` in its folder."""
    if name.startswith("-"):
        name = "./" + name          # a file name, not an option
    if "latexmk" in found:
        flag = {"pdflatex": "-pdf", "xelatex": "-pdfxe", "lualatex": "-pdflua"}[program]
        # latexmkrc files are Perl: one in a cloned project would run as code. Only the
        # user's own ~/.latexmkrc is read.
        rc = []
        for own in ("~/.latexmkrc", "~/.config/latexmk/latexmkrc"):
            if os.path.isfile(os.path.expanduser(own)):
                rc = ["-r", os.path.expanduser(own)]
                break
        return "latexmk", [found["latexmk"], "-norc", *rc, flag, "-interaction=nonstopmode",
                           "-file-line-error", "-halt-on-error", name]
    if program in found:
        return program, [found[program], "-interaction=nonstopmode", "-file-line-error",
                         "-halt-on-error", "-no-shell-escape", name]
    if "tectonic" in found:
        return "tectonic", [found["tectonic"], "--untrusted", "--keep-logs", name]
    for other in PROGRAMS:          # the document asked for another engine than this computer has
        if other in found:
            return other, [found[other], "-interaction=nonstopmode", "-file-line-error",
                           "-halt-on-error", "-no-shell-escape", name]
    raise LookupError


def parse_errors(output: str, log: str, main: str) -> list:
    """[{file, line, message}] from the program's output and the .log file."""
    out, seen = [], set()

    def add(file, line, message):
        key = (file, line, message)
        if key not in seen and len(out) < MAX_ERRORS:
            seen.add(key)
            out.append({"file": file, "line": line, "message": message.strip()})

    for text in (output, log):
        for m in FILE_LINE.finditer(text):
            file = m.group(1)
            file = file[2:] if file.startswith("./") else file
            add(file, int(m.group(2)), m.group(3))
    if not out:     # classic messages: "! Undefined control sequence." ... "l.12 ..."
        text = log or output
        for m in BANG.finditer(text):
            ln = LINE_NO.search(text, m.end())
            add(main, int(ln.group(1)) if ln else None, m.group(1))
    if not out:
        for m in re.finditer(r"^error: (.+)$", output, re.M):     # Tectonic's own errors
            msg = m.group(1)
            if not msg.startswith(("something bad happened", "the XeTeX engine")):
                add(main, None, msg)
    return out


def _rel(base: Path, p: Path) -> str:
    try:
        return str(p.relative_to(base))
    except ValueError:
        return str(p)


def compile(root: str, rel: str) -> dict:
    """Compile the document `rel` belongs to. Returns {ok, engine, seconds, pdf, main,
    errors, log}, or {ok: False, missing: True, hint} when this computer has no LaTeX."""
    base = Path(root).expanduser().resolve()
    path = confine(root, rel)
    if path.suffix.lower() not in (".tex", ".ltx"):
        raise ValueError("Only .tex files are compiled")
    if not path.is_file():
        raise ValueError(f"File not found: {rel}")
    text = path.read_text(encoding="utf-8", errors="replace")
    main = _main_file(base, path, text)
    main_text = text if main == path else main.read_text(encoding="utf-8", errors="replace")
    found = engines()
    try:
        engine, argv = command(found, _program(main_text), main.name)
    except LookupError:
        return {"ok": False, "missing": True, "hint": install_hint(), "main": _rel(base, main)}
    with _busy_lock:
        if main in _busy:
            raise ValueError(f"{main.name} is compiling already")
        _busy.add(main)
    pdf = main.with_suffix(".pdf")
    started = time.time()
    env = dict(os.environ, PATH=search_path())
    try:
        proc = subprocess.Popen(argv, cwd=main.parent, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                start_new_session=True)
        try:
            raw, _ = proc.communicate(timeout=TIMEOUT)
            timed_out = False
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            raw, _ = proc.communicate()
            timed_out = True
    finally:
        with _busy_lock:
            _busy.discard(main)
    output = raw.decode("utf-8", errors="replace")
    try:
        log = main.with_suffix(".log").read_text(encoding="utf-8", errors="replace") \
            if main.with_suffix(".log").stat().st_mtime >= started - 1 else ""
    except OSError:
        log = ""
    fresh = pdf.is_file() and pdf.stat().st_mtime >= started - 1
    ok = proc.returncode == 0 and fresh and not timed_out
    errors = [] if ok else parse_errors(output, log, _rel(main.parent, main))
    for e in errors:        # file names relative to the project, for jumping to the line
        if e["file"]:
            e["file"] = _rel(base, (main.parent / e["file"]).resolve())
    if timed_out:
        errors.insert(0, {"file": None, "line": None, "message": f"Stopped after {TIMEOUT} seconds"})
    elif not ok and not errors:
        errors.append({"file": None, "line": None, "message": f"{engine} stopped with code {proc.returncode}"})
    tail = "\n".join(output.rstrip().splitlines()[-60:])
    return {"ok": ok, "engine": engine, "seconds": round(time.time() - started, 2),
            "pdf": _rel(base, pdf) if pdf.is_file() else None, "fresh": fresh,
            "main": _rel(base, main), "errors": errors, "log": tail}
