"""The agent's tools. Every path is confined to the session's workspace folder."""
import difflib
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import platform_util, sandbox as sandboxing

IGNORE_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache",
               ".pytest_cache", ".ruff_cache", ".tox", "dist", "build", ".next", ".idea",
               "target", ".gradle", ".cache"}
MAX_MODEL_OUTPUT = 24_000   # characters of tool output the model sees
MAX_READ_LINES = 1500
MAX_READ_CHARS = 40_000     # one read_file call shows at most this much
MAX_HITS = 2000             # search results collected before a search stops early
MAX_SEARCH_FILE = 20 << 20  # larger files (data dumps, logs) are not searched
SEARCH_SECONDS = 30
RG = shutil.which("rg")


def _n(count: int, word: str) -> str:
    """'1 file', '3 files', '1 match', '2 matches'."""
    if count == 1:
        return f"1 {word}"
    if word.endswith("y") and word[-2:-1] not in "aeiou":
        return f"{count} {word[:-1]}ies"
    return f"{count} {word}es" if word.endswith(("ch", "sh", "s", "x")) else f"{count} {word}s"


def _fn(name, desc, props, required):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": required}}}


TOOLS = [
    _fn("list_dir", "List files and folders as a tree. Use it to get an overview of the project.",
        {"path": {"type": "string", "description": "Folder relative to the workspace, default '.'"},
         "depth": {"type": "integer", "description": "How many levels deep, default 2"}}, []),
    _fn("find_files", "Find files whose path matches a glob pattern, e.g. '**/*.py' or 'src/**/test_*.ts'.",
        {"pattern": {"type": "string"}}, ["pattern"]),
    _fn("read_file", "Read a text file. Each output line starts with its line number and a tab "
        "character; that prefix is not part of the file. For large files, read a line range.",
        {"path": {"type": "string"},
         "start_line": {"type": "integer", "description": "First line, 1-based"},
         "end_line": {"type": "integer", "description": "Last line, inclusive"}}, ["path"]),
    _fn("grep", "Search file contents with a regular expression. Returns matching lines with file "
        "and line number.",
        {"pattern": {"type": "string"},
         "path": {"type": "string", "description": "File or folder to search, default '.'"},
         "glob": {"type": "string", "description": "Only search files matching this glob, e.g. '*.py'"}},
        ["pattern"]),
    _fn("edit_file", "Replace an exact snippet in a file. old_text must match the file exactly, "
        "including indentation, and occur exactly once: include enough surrounding lines to make "
        "it unique. Read the file first.",
        {"path": {"type": "string"}, "old_text": {"type": "string"},
         "new_text": {"type": "string"}}, ["path", "old_text", "new_text"]),
    _fn("write_file", "Create a new file, or overwrite an existing file completely.",
        {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    _fn("run_command", "Run a shell command in the workspace and return its output, e.g. "
        "tests, builds or git status. Do not start servers or other commands that never finish.",
        {"command": {"type": "string"},
         "timeout": {"type": "integer", "description": "Seconds, default 120"}}, ["command"]),
]
TOOL_NAMES = {t["function"]["name"] for t in TOOLS}
READ_ONLY = {"list_dir", "find_files", "read_file", "grep"}
EDITS = {"edit_file", "write_file"}
_INT_ARGS = {"depth", "start_line", "end_line", "timeout"}


class ToolError(Exception):
    pass


@dataclass
class ToolResult:
    content: str                                 # what the model sees
    ok: bool = True
    display: dict = field(default_factory=dict)  # what the UI shows


class Workspace:
    def __init__(self, root: str):
        self.root = Path(root).expanduser().resolve()

    def path(self, p: str | None) -> Path:
        p = (p or ".").strip()
        q = Path(p).expanduser()
        q = (q if q.is_absolute() else self.root / q).resolve()
        if q != self.root and self.root not in q.parents:
            raise ToolError(f"Path is outside the workspace: {p}")
        return q

    def rel(self, q: Path) -> str:
        return str(q.relative_to(self.root)) if q != self.root else "."

    def writable(self, p: str | None) -> Path:
        """A path the edit tools may write: inside the workspace, not in git's own folder
        (hooks and config there make git run programs) and not a hard link to a file that
        may live outside."""
        q = self.path(p)
        if q != self.root and ".git" in q.relative_to(self.root).parts:
            raise ToolError(f"Kopernikus does not edit files inside .git: {p}")
        if q.is_file() and q.stat().st_nlink > 1:
            raise ToolError(f"{p} is a hard link to another file; Kopernikus does not edit it.")
        return q


def run_tool(ws: Workspace, name: str, args: dict, should_stop=lambda: False,
             sandbox: str | None = None) -> ToolResult:
    """sandbox: "read" | "write" | None, how run_command runs (see sandbox.py)."""
    if name not in TOOL_NAMES:
        return ToolResult(f"Error: unknown tool '{name}'. Available: {', '.join(sorted(TOOL_NAMES))}",
                          ok=False, display={"detail": "Unknown tool"})
    args = dict(args or {})
    for k in _INT_ARGS & args.keys():
        try:
            args[k] = int(str(args[k]).strip())
        except ValueError:
            return ToolResult(f"Error: '{k}' must be an integer", ok=False,
                              display={"detail": f"Invalid value for {k}"})
    try:
        fn = globals()["_" + name]
        if name == "run_command":
            return fn(ws, should_stop=should_stop, sandbox=sandbox, **args)
        return fn(ws, should_stop=should_stop, **args)
    except ToolError as e:
        return ToolResult(f"Error: {e}", ok=False, display={"detail": "Error", "output": str(e)})
    except TypeError as e:
        return ToolResult(f"Error: wrong arguments for {name}: {e}", ok=False,
                          display={"detail": "Wrong arguments"})
    except OSError as e:
        return ToolResult(f"Error: {e}", ok=False, display={"detail": "Error", "output": str(e)})


# ---------------------------------------------------------------------- read-only

def _list_dir(ws, path=".", depth=2, should_stop=None):
    root = ws.path(path)
    if not root.is_dir():
        raise ToolError(f"Not a folder: {path}")
    lines, count, limit = [], 0, 400

    def walk(d: Path, level: int, prefix: str):
        nonlocal count
        try:
            entries = sorted(d.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return
        for e in entries:
            if e.name == ".DS_Store":
                continue
            if count >= limit:
                return
            count += 1
            if e.name in IGNORE_DIRS and e.is_dir():
                lines.append(f"{prefix}{e.name}/ (contents not listed)")
            elif e.is_dir():
                lines.append(f"{prefix}{e.name}/")
                if level < depth:
                    walk(e, level + 1, prefix + "  ")
            else:
                lines.append(f"{prefix}{e.name}")

    walk(root, 1, "")
    if count >= limit:
        lines.append(f"... (cut at {limit} entries)")
    body = "\n".join(lines) or "(empty)"
    return ToolResult(f"{ws.rel(root)}/\n{body}",
                      display={"detail": _n(count, "entry"), "output": body, "path": str(root)})


def _lines_of(cmd, cwd, should_stop=None, limit=MAX_HITS, timeout=SEARCH_SECONDS):
    """Output lines of a search command, read as they come: it stops early after `limit`
    lines, after `timeout` seconds or when the user stops the run. Returns (lines, code,
    stderr, cut)."""
    import tempfile
    errfile = tempfile.TemporaryFile()  # a pipe could fill up and block the search
    proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=errfile, text=True, errors="replace")
    lines, cut = [], False
    deadline = time.monotonic() + timeout
    stop = should_stop or (lambda: False)
    done = threading.Event()

    def watch():                         # a search that hangs or that the user stops
        while not done.wait(0.2):
            if stop() or time.monotonic() > deadline:
                proc.kill()
                return
    threading.Thread(target=watch, daemon=True).start()
    try:
        for line in proc.stdout:
            lines.append(line.rstrip("\n"))
            if len(lines) >= limit:
                cut = True
                proc.kill()
                break
        code = proc.wait()
        errfile.seek(0)
        err = errfile.read(20_000).decode("utf-8", "replace")
    finally:
        done.set()
        proc.stdout.close()
        errfile.close()
    if stop():
        raise ToolError("Stopped by the user")
    if time.monotonic() > deadline and not cut:
        cut = True
    return lines, code, err, cut


def _named(*wanted) -> set:
    """Ignored folder names that a search asks for itself, as in path="node_modules/x"
    or pattern="**/.venv/**/*.py": those folders are searched after all."""
    parts = {part for w in wanted if w for part in re.split(r"[\\/]", str(w))}
    return IGNORE_DIRS & parts


def _rg_skips(named=()) -> list:
    """ripgrep options that leave out the folders in IGNORE_DIRS, as the built-in walk does
    (ripgrep itself only skips what .gitignore lists). The trailing slash keeps files
    with such a name, a build script called build for example."""
    out = []
    for name in sorted(IGNORE_DIRS - set(named)):
        out += ["--glob", f"!{name}/"]
    return out


def _glob_matcher(pattern: str):
    """A glob as ripgrep reads it, for the built-in search: * and ? stay inside one folder,
    **/ is any number of folders, {a,b} is either; a glob without a slash matches the
    file name in any folder, one that starts with / only at the top."""
    anchored = pattern.startswith("/")
    pattern = pattern.lstrip("/")
    rx, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            rx, i = rx + "(?:.*/)?", i + 3
            continue
        if pattern.startswith("**", i):
            rx, i = rx + ".*", i + 2
            continue
        c = pattern[i]
        if c == "*":
            rx += "[^/]*"
        elif c == "?":
            rx += "[^/]"
        elif c == "{" and "}" in pattern[i:]:
            j = pattern.index("}", i)
            rx += "(?:" + "|".join(re.escape(a) for a in pattern[i + 1:j].split(",")) + ")"
            i = j
        else:
            rx += re.escape(c)
        i += 1
    full = re.compile(rx + r"\Z")
    anywhere = not anchored and "/" not in pattern.rstrip("/")
    return lambda rel: bool(full.match(rel) or (anywhere and full.match(rel.rsplit("/", 1)[-1])))


def _clean_glob(glob):
    """A glob as models write it: ripgrep finds nothing for ./src/*.py, so ./ goes."""
    return re.sub(r"^(?:\./)+", "", (glob or "").strip()) or None


def _walk_files(ws, target: Path, should_stop=None, named=()):
    """Files under `target` without ignored folders (when ripgrep is not installed)."""
    stop = should_stop or (lambda: False)
    if target.is_file():
        yield target
        return
    skip = IGNORE_DIRS - set(named)
    for dirpath, dirnames, filenames in os.walk(target):
        if stop():
            raise ToolError("Stopped by the user")
        dirnames[:] = sorted(d for d in dirnames if d not in skip)
        for name in sorted(filenames):
            yield Path(dirpath) / name


def _find_files(ws, pattern, should_stop=None):
    cut = False
    pattern = _clean_glob(pattern) or "*"
    named = _named(pattern)
    if RG:
        files, _, _, cut = _lines_of([RG, "--files", "--hidden", "--glob", pattern, *_rg_skips(named)],
                                     ws.root, should_stop, limit=20_000)
        files.sort()
    else:
        matches = _glob_matcher(pattern)
        files, t0 = [], time.monotonic()
        for f in _walk_files(ws, ws.root, should_stop, named):
            rel = ws.rel(f)
            if matches(rel):
                files.append(rel)
            if len(files) >= 20_000 or time.monotonic() - t0 > SEARCH_SECONDS:
                cut = True
                break
    shown = files[:300]
    more = len(files) - len(shown)
    body = "\n".join(shown) + (f"\n... and {more}{'+' if cut else ''} more" if more > 0 else "")
    return ToolResult(body or "No files found.",
                      display={"detail": _n(len(files), "file") + ("+" if cut else ""), "output": body})


def _count_lines(p: Path, cap: int = 512 << 20) -> tuple:
    """(lines, exact) of a text file; files over `cap` bytes are estimated."""
    size = p.stat().st_size
    n, seen, last = 0, 0, b"\n"
    with open(p, "rb") as f:
        while seen < min(size, cap):
            chunk = f.read(4 << 20)
            if not chunk:
                break
            n += chunk.count(b"\n")
            seen += len(chunk)
            last = chunk[-1:]
    if seen >= size:
        return n + (1 if size and last != b"\n" else 0), True
    return int(n * size / max(1, seen)), False


def _read_file(ws, path, start_line=None, end_line=None, should_stop=None):
    """The lines asked for, read line by line: a log or data file of gigabytes is never
    loaded as a whole."""
    p = ws.path(path)
    if not p.is_file():
        raise ToolError(f"File not found: {path}")
    with open(p, "rb") as f:
        if b"\0" in f.read(8192):
            raise ToolError(f"{path} is a binary file")
    total, exact = _count_lines(p)
    start = max(1, start_line or 1)
    if total and start > total and exact:
        raise ToolError(f"{path} has only {total} lines")
    end = min(total, end_line or (start + MAX_READ_LINES - 1)) if exact else \
        (end_line or (start + MAX_READ_LINES - 1))
    if end - start + 1 > MAX_READ_LINES:
        end = start + MAX_READ_LINES - 1
    out, size, last = [], 0, start - 1
    with open(p, "rb") as f:
        for i, raw in enumerate(f, 1):
            if i < start:
                continue
            if i > end:
                break
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if len(line) > 1000:
                line = line[:1000] + " ...(line cut)"
            size += len(line) + 7
            if size > MAX_READ_CHARS and out:
                break                   # stop here: the model can read on from this line
            out.append(f"{i:>5}\t{line}")
            last = i
    end = last if out else end
    body = "\n".join(out)
    about = "" if exact else "about "
    note = ""
    if start > 1 or end < total:
        note = f"\n[{ws.rel(p)}: lines {start}-{end} of {about}{total}. Use start_line/end_line for more.]"
    detail = (f"lines {start}–{end} of {about}{total}" if (start > 1 or end < total)
              else _n(total, "line"))
    return ToolResult((body or "(empty file)") + note,
                      display={"detail": detail, "output": body, "path": str(p), "line": start})


def _grep(ws, pattern, path=".", glob=None, should_stop=None):
    target = ws.path(path)
    cut = False
    glob = _clean_glob(glob)
    named = _named(ws.rel(target), glob)
    if RG:
        cmd = [RG, "-n", "--no-heading", "--color=never", "-S", "--max-columns=300",
               "--max-columns-preview", "--hidden", *_rg_skips(named),
               "--max-filesize", str(MAX_SEARCH_FILE)]
        if glob:
            cmd += ["--glob", glob]
        cmd += ["-e", pattern, "--", ws.rel(target)]
        hits, code, err, cut = _lines_of(cmd, ws.root, should_stop)
        if code == 2 and not hits and not cut:
            raise ToolError(err.strip() or "invalid pattern")
        hits = [h[2:] if h.startswith("./") else h for h in hits]   # rg writes ./ for path "."
    else:
        try:
            rx = re.compile(pattern)
        except re.error as e:
            raise ToolError(f"invalid pattern: {e}") from e
        only = _glob_matcher(glob) if glob else None
        hits, t0 = [], time.monotonic()
        for f in _walk_files(ws, target, should_stop, named):
            if only and not only(ws.rel(f)):
                continue
            try:
                if f.stat().st_size > MAX_SEARCH_FILE:
                    continue
                with open(f, "rb") as fh:
                    if b"\0" in fh.read(4096):
                        continue        # binary
                    fh.seek(0)
                    for n, raw in enumerate(fh, 1):
                        line = raw.decode("utf-8", errors="ignore").rstrip("\r\n")
                        if rx.search(line):
                            hits.append(f"{ws.rel(f)}:{n}:{line[:300]}")
            except OSError:
                continue
            if len(hits) >= MAX_HITS or time.monotonic() - t0 > SEARCH_SECONDS:
                cut = True
                break
    shown = hits[:200]
    more = len(hits) - len(shown)
    body = "\n".join(shown) + (f"\n... and {more}{'+' if cut else ''} more matches" if more > 0 else "")
    if cut and more <= 0:
        body += "\n[The search stopped early. Narrow it with a path or a glob.]"
    return ToolResult(body or "No matches.",
                      display={"detail": _n(len(hits), "match") + ("+" if cut else ""), "output": body})


# ---------------------------------------------------------------------- edits

def _diff(rel, old, new):
    d = list(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                  fromfile=f"a/{rel}", tofile=f"b/{rel}", n=3))
    text = "".join(line if line.endswith("\n") else line + "\n" for line in d)
    added = sum(1 for line in d if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in d if line.startswith("-") and not line.startswith("---"))
    return text, added, removed


_LINE_NO = re.compile(r"^\s*\d+\t")


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip())]


def apply_edit(text: str, old_text: str, new_text: str, path: str) -> tuple:
    """Return (new_text_of_file, first_changed_line, note). Tries an exact match first,
    then the same text without copied line-number prefixes, then a line-by-line match
    that ignores indentation (small models often get indentation slightly wrong)."""
    if not old_text:
        raise ToolError("old_text is empty")
    n = text.count(old_text)
    if n == 1:
        return text.replace(old_text, new_text, 1), text[:text.index(old_text)].count("\n") + 1, ""
    if n > 1:
        raise ToolError(f"old_text occurs {n} times in {path}; include more surrounding lines.")
    olines = old_text.strip("\n").split("\n")
    nlines = new_text.strip("\n").split("\n") if new_text.strip("\n") else []
    if all(_LINE_NO.match(l) for l in olines if l.strip()):
        olines = [_LINE_NO.sub("", l, count=1) for l in olines]
        nlines = [_LINE_NO.sub("", l, count=1) for l in nlines]
    key = [l.strip() for l in olines]
    if not any(key):
        raise ToolError(f"old_text not found in {path}")
    flines = text.split("\n")
    hits = [i for i in range(len(flines) - len(key) + 1)
            if all(flines[i + j].strip() == key[j] for j in range(len(key)))]
    if not hits:
        raise ToolError(f"old_text not found in {path}. Read the file again and copy the lines exactly.")
    if len(hits) > 1:
        raise ToolError(f"old_text matches {len(hits)} places in {path}; include more surrounding lines.")
    i = hits[0]
    j0 = next(j for j, k in enumerate(key) if k)
    have, want = _indent(flines[i + j0]), _indent(olines[j0])

    def reindent(line):
        if not line.strip():
            return ""
        if line.startswith(want):
            return have + line[len(want):]
        cut = len(want) - len(_indent(line))   # line is less indented than the anchor
        return have[:max(0, len(have) - cut)] + line.lstrip()

    out = flines[:i] + [reindent(l) for l in nlines] + flines[i + len(key):]
    return "\n".join(out), i + 1, " (matched ignoring indentation)"


def preview_edit(ws, name, args) -> dict:
    """Diff of an edit before it is applied, for the approval card."""
    try:
        p = ws.path(args.get("path"))
        old = p.read_text() if p.is_file() else ""
        if name == "edit_file":
            try:
                new, _, _ = apply_edit(old, args.get("old_text", ""), args.get("new_text", ""), "file")
            except ToolError:
                return {"path": str(p)}
        else:
            new = args.get("content", "")
        diff, a, r = _diff(ws.rel(p), old, new)
        return {"diff": diff, "detail": f"+{a} −{r}", "path": str(p)}
    except (ToolError, OSError):
        return {}


def _edit_file(ws, path, old_text, new_text, should_stop=None):
    p = ws.writable(path)
    if not p.is_file():
        raise ToolError(f"File not found: {path}. Use write_file to create it.")
    old = p.read_text()
    new, line, note = apply_edit(old, old_text, new_text, path)
    p.write_text(new)
    rel = ws.rel(p)
    diff, a, r = _diff(rel, old, new)
    return ToolResult(f"Edited {rel} (+{a} -{r} lines){note}.\n{diff[:3000]}",
                      display={"detail": f"+{a} −{r}", "diff": diff, "path": str(p), "line": line})


def _write_file(ws, path, content, should_stop=None):
    p = ws.writable(path)
    if p.is_dir():
        raise ToolError(f"{path} is a folder")
    existed = p.exists()
    old = p.read_text(errors="replace") if existed else ""
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    rel = ws.rel(p)
    diff, a, r = _diff(rel, old, content)
    verb = "Overwrote" if existed else "Created"
    return ToolResult(f"{verb} {rel} ({content.count(chr(10)) + 1} lines).",
                      display={"detail": f"+{a} −{r}" if existed else f"new, {_n(a, 'line')}",
                               "diff": diff, "path": str(p), "created": not existed})


# ---------------------------------------------------------------------- commands

def _clip(s: str, limit: int = MAX_MODEL_OUTPUT) -> str:
    if len(s) <= limit:
        return s
    half = limit // 2
    return s[:half] + f"\n\n... ({len(s) - limit:,} characters cut) ...\n\n" + s[-half:]


def _run_command(ws, command, timeout=120, should_stop=lambda: False, sandbox=None):
    timeout = max(1, min(int(timeout or 120), 1800))
    env = dict(os.environ, TERM="dumb", NO_COLOR="1", PAGER="cat", GIT_PAGER="cat",
               CLICOLOR="0")
    argv = [platform_util.shell(), "-c", command]
    boxed = bool(sandbox) and sandboxing.kind() is not None
    if boxed:
        argv = sandboxing.wrap(argv, str(ws.root), sandbox)
        if sandbox == "read":
            env["GIT_OPTIONAL_LOCKS"] = "0"
    proc = subprocess.Popen(argv, cwd=ws.root, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, start_new_session=True)
    chunks, size = [], 0

    def reader():
        nonlocal size
        for chunk in iter(lambda: proc.stdout.read1(65536), b""):
            if size < 4_000_000:
                chunks.append(chunk)
                size += len(chunk)

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    t0, reason = time.time(), None
    while proc.poll() is None:
        if should_stop():
            reason = "stopped"
        elif time.time() - t0 > timeout:
            reason = "timeout"
        if reason:
            _kill(proc)
            break
        time.sleep(0.05)
    proc.wait()
    t.join(2)
    proc.stdout.close()
    out = b"".join(chunks).decode("utf-8", errors="replace").rstrip()
    secs = time.time() - t0
    code = proc.returncode
    if reason == "timeout":
        head = f"Command timed out after {timeout}s and was stopped."
    elif reason == "stopped":
        head = "Command was stopped by the user."
    else:
        head = f"Exit code: {code}"
    detail = {"timeout": "Timed out", "stopped": "Stopped"}.get(reason, f"exit {code}")
    display = {"detail": f"{detail} · {secs:.1f} s", "output": _clip(out, 60_000),
               "exit_code": code}
    if boxed:
        display["sandbox"] = sandbox
        if reason is None and sandboxing.blocked(out, code, sandbox):
            display["sandbox_blocked"] = True
    return ToolResult(f"{head}\n{_clip(out) if out else '(no output)'}",
                      ok=reason is None,   # a non-zero exit is a result, not a tool failure
                      display=display)


def _kill(proc):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        try:
            proc.wait(timeout=2)
            return
        except subprocess.TimeoutExpired:
            continue
