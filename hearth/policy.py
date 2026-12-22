"""Which tool calls Hearth may run on its own, and which need the user's OK.

Three layers, checked in this order:
  1. Guards: kinds of commands that always need approval, in every mode (deleting files,
     discarding git changes, pushing, sudo, writing outside the project, ...). The user
     picks which guards are on.
  2. Allowed: read-only commands (ls, cat, git status, ...) and command prefixes the user
     allowed, in the settings or with "Always allow" in a chat.
  3. Mode: ask (edits and commands need approval) | edits (only commands) | all.

Command analysis is a best-effort safety net, not a sandbox: it parses the shell command
conservatively and treats anything it does not understand as "needs approval".
"""
import os
import re
import shlex
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

GUARDS = {
    "delete": "Deletes files",
    "discard": "Discards changes or rewrites git history",
    "push": "Pushes or publishes to a remote",
    "install": "Installs packages or downloads from the internet",
    "sudo": "Runs with administrator rights",
    "outside": "Writes outside the project folder",
}
DEFAULT_GUARDS = ["delete", "discard", "push", "sudo", "outside"]

READ_TOOLS = {"list_dir", "find_files", "read_file", "grep"}
EDIT_TOOLS = {"edit_file", "write_file"}

_REDIRECTS = {">", ">>", ">|", "&>", "&>>", ">&", "<", "<<", "<<<", "<>", "<&"}
_WRAPPERS = {"env", "nohup", "time", "nice", "command", "exec", "caffeinate", "timeout", "builtin"}
_SHELLS = {"sh", "bash", "zsh", "dash", "fish"}
_SCRIPT_LANGS = {"python", "python3", "node", "perl", "ruby", "php", "osascript", "deno", "bun"}
_TEMP_DIRS = tuple({form.rstrip("/") + "/"
                    for p in ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders",
                              tempfile.gettempdir())
                    for form in (os.path.normpath(p), os.path.realpath(p))})

# Programs that only read. Some need extra argument checks, see _readonly_segment.
_READONLY = {
    "ls", "cat", "head", "tail", "wc", "pwd", "echo", "printf", "which", "type", "whereis",
    "file", "stat", "du", "df", "tree", "grep", "egrep", "fgrep", "rg", "ag", "ack", "sort",
    "uniq", "cut", "tr", "nl", "column", "diff", "cmp", "comm", "basename", "dirname",
    "realpath", "readlink", "date", "cal", "uname", "whoami", "id", "hostname", "sw_vers",
    "uptime", "true", "false", "test", "[", "jq", "md5", "shasum", "sha1sum", "sha256sum",
    "md5sum", "cksum", "xxd", "hexdump", "od", "strings", "printenv", "locale", "ps",
    "pgrep", "cd", "find", "fd", "git", "env", "man", "otool", "nm", "lipo", "sysctl",
}
_GIT_READONLY = {"status", "diff", "log", "show", "blame", "rev-parse", "ls-files", "ls-tree",
                 "describe", "shortlog", "cat-file", "grep", "whatchanged", "count-objects",
                 "check-ignore", "name-rev", "merge-base", "for-each-ref", "version", "help",
                 "show-ref", "rev-list", "annotate", "range-diff", "diff-tree", "diff-files",
                 "diff-index"}
_DELETE_PROGRAMS = {"rm", "rmdir", "unlink", "shred", "srm", "trash", "rimraf"}
_WRITE_ALL_ARGS = {"rm", "rmdir", "unlink", "shred", "srm", "trash", "mv", "touch", "mkdir",
                   "chmod", "chown", "chgrp", "tee", "truncate", "tar", "zip", "unzip",
                   "chflags", "xattr", "setfile"}
_WRITE_LAST_ARG = {"cp", "ln", "install", "rsync", "ditto", "scp"}
_INSTALL = {
    "pip": {"install", "download", "wheel"}, "pip3": {"install", "download", "wheel"},
    "uv": {"add", "sync", "pip", "tool"}, "poetry": {"add", "install", "update"},
    "pipx": {"install", "run", "upgrade"}, "npm": {"install", "i", "ci", "add", "update", "exec"},
    "pnpm": {"install", "i", "add", "update", "dlx"}, "yarn": {"install", "add", "upgrade", "dlx"},
    "bun": {"install", "add", "i", "x"}, "brew": {"install", "upgrade", "reinstall", "tap"},
    "gem": {"install", "update"}, "cargo": {"install", "add", "update"},
    "go": {"install", "get"}, "conda": {"install", "create", "update"},
    "mamba": {"install", "create", "update"}, "port": {"install"},
    "apt": {"install"}, "apt-get": {"install"}, "composer": {"install", "require", "update"},
    "swift": {"package"}, "git": {"clone"},
}
_NETWORK = {"curl", "wget", "npx", "bunx", "pnpx", "ssh", "sftp", "ftp", "nc", "telnet", "aria2c"}
_PUBLISH = {"npm": {"publish"}, "yarn": {"publish", "npm"}, "pnpm": {"publish"},
            "cargo": {"publish"}, "gem": {"push"}, "twine": {"upload"}, "docker": {"push"},
            "poetry": {"publish"}, "uv": {"publish"}, "flit": {"publish"}, "pod": {"trunk"},
            "gh": {"pr", "release", "repo", "gist", "issue", "api", "secret", "workflow"}}
_CODE_DELETE = re.compile(r"rmtree|os\.remove|os\.unlink|\.unlink\(|\.rmdir\(|unlinkSync|rmSync|"
                          r"fs\.rm\b|fs\.unlink|rimraf|File\.delete|FileUtils\.rm|\bremove_dir")
_MULTI = {"git", "npm", "pnpm", "yarn", "bun", "cargo", "go", "docker", "kubectl", "gh", "uv",
          "poetry", "pip", "pip3", "brew", "swift", "dotnet", "make", "just", "mvn", "gradle",
          "xcodebuild", "deno", "rake", "bundle", "mix", "flutter", "dart", "terraform", "hatch",
          "tox", "nox", "pnpx", "npx"}
_RUNNERS = {("npm", "run"), ("pnpm", "run"), ("yarn", "run"), ("bun", "run"), ("uv", "run"),
            ("poetry", "run"), ("bundle", "exec"), ("hatch", "run"), ("deno", "task")}


@dataclass
class Assessment:
    readonly: bool = True
    guards: set = field(default_factory=set)
    prefixes: list = field(default_factory=list)   # one per segment that is not read-only

    def flag(self, guard):
        self.guards.add(guard)
        self.readonly = False


# ---------------------------------------------------------------------- parsing

def _prepare(command: str):
    """Replace unquoted newlines with ';' and report constructs that make a command
    hard to judge (command substitution, backticks, process substitution, heredocs)."""
    out, quote, complex_ = [], None, False
    i = 0
    while i < len(command):
        c = command[i]
        if quote == "'":
            if c == "'":
                quote = None
        elif c == "\\" and i + 1 < len(command):
            out.append(command[i:i + 2])
            i += 2
            continue
        elif quote == '"':
            if c == '"':
                quote = None
            elif c == "`" or command.startswith("$(", i):
                complex_ = True
        elif c in "'\"":
            quote = c
        elif c == "\n":
            out.append(" ; ")
            i += 1
            continue
        elif c == "`" or command.startswith("$(", i) or command.startswith("<(", i) \
                or command.startswith(">(", i) or command.startswith("<<", i):
            complex_ = True
        out.append(c)
        i += 1
    return "".join(out).replace("`", " ; "), complex_


def _tokens(command: str):
    lx = shlex.shlex(command, posix=True, punctuation_chars=True)
    lx.whitespace_split = True
    return list(lx)


def _is_op(tok: str) -> bool:
    return bool(tok) and all(ch in "();<>|&" for ch in tok)


def _segments(tokens):
    """Split tokens into simple commands; collect redirect targets per segment."""
    segs, words, redirects = [], [], []
    expect_target = False
    background = False
    for t in tokens:
        if expect_target:
            redirects.append(t)
            expect_target = False
            continue
        if _is_op(t):
            if t in _REDIRECTS:
                expect_target = True
                if words and words[-1].isdigit():   # "2>" arrives as "2", ">"
                    words.pop()
                continue
            if t == "&":
                background = True
            if words or redirects:
                segs.append((words, redirects))
            words, redirects = [], []
            continue
        words.append(t)
    if words or redirects:
        segs.append((words, redirects))
    return segs, background


def _strip_env(words):
    i = 0
    while i < len(words) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[i]):
        i += 1
    return words[i:]


def _unwrap(words):
    """Skip wrappers such as env, nohup, timeout 10 and return the effective command."""
    words = _strip_env(words)
    while words:
        prog = os.path.basename(words[0])
        if prog in _WRAPPERS and len(words) > 1:
            if prog == "command" and words[1] in ("-v", "-V"):
                return words        # `command -v x` only looks something up
            rest = words[1:]
            while rest and (rest[0].startswith("-") or (prog == "timeout" and rest[0][:1].isdigit())
                            or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", rest[0])):
                rest = rest[1:]
            if not rest:
                return words
            words = rest
            continue
        return words
    return words


# ---------------------------------------------------------------------- analysis

def _inside(path: str, cwd: str, root: str) -> bool:
    if path in ("-", "") or path.startswith("/dev/"):
        return True
    p = os.path.expanduser(path)
    p = os.path.normpath(p if os.path.isabs(p) else os.path.join(cwd, p))
    if p == root or p.startswith(root + "/"):
        return True
    return (p + "/").startswith(_TEMP_DIRS)


def _pathlike(arg: str) -> bool:
    return not arg.startswith("-") and ("/" in arg or arg.startswith("~") or arg.startswith(".."))


def _git_sub(words):
    """(subcommand, args, -C path) of a git command line."""
    i, cpath = 1, None
    while i < len(words) and words[i].startswith("-"):
        if words[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") and i + 1 < len(words):
            if words[i] == "-C":
                cpath = words[i + 1]
            i += 2
            continue
        i += 1
    if i >= len(words):
        return None, [], cpath
    return words[i], words[i + 1:], cpath


def _git(a: Assessment, args_all, sub, args):
    flags = set(args)
    if sub in ("rm",) and "--cached" not in flags:
        a.flag("delete")
    if sub == "clean":
        a.flag("delete")
        a.flag("discard")
    if sub == "reset" and flags & {"--hard", "--merge", "--keep"}:
        a.flag("discard")
    if sub == "checkout" and (flags & {"-f", "--force", ".", "--", "-p", "--patch"}):
        a.flag("discard")
    if sub == "restore":
        staged_only = bool(flags & {"--staged", "-S"}) and not flags & {"--worktree", "-W"}
        if not staged_only:
            a.flag("discard")
    if sub == "switch" and flags & {"-f", "--force", "--discard-changes"}:
        a.flag("discard")
    if sub == "stash" and args[:1] and args[0] in ("drop", "clear"):
        a.flag("discard")
    if sub == "branch" and flags & {"-d", "-D", "--delete"}:
        a.flag("discard")
    if sub == "tag" and flags & {"-d", "--delete"}:
        a.flag("discard")
    if sub in ("rebase", "filter-branch", "filter-repo", "replace", "update-ref"):
        a.flag("discard")
    if sub == "commit" and "--amend" in flags:
        a.flag("discard")
    if sub in ("merge", "cherry-pick", "revert", "am") and "--abort" in flags:
        a.flag("discard")
    if sub == "reflog" and args[:1] and args[0] in ("expire", "delete"):
        a.flag("discard")
    if sub == "gc" and any(x.startswith("--prune") for x in args):
        a.flag("discard")
    if sub == "worktree" and args[:1] == ["remove"] and flags & {"-f", "--force"}:
        a.flag("discard")
    if sub == "push":
        a.flag("push")
        if flags & {"-f", "--force", "--force-with-lease", "--mirror", "--delete", "-d"} or \
                any(x.startswith("+") or x.startswith("--force") or x.startswith(":") for x in args):
            a.flag("discard")
    if sub == "clone":
        a.flag("install")


def _git_readonly(sub, args) -> bool:
    if any(x.startswith("--output") or x in ("--ext-diff", "--textconv") for x in args):
        return False
    if sub in _GIT_READONLY:
        return True
    plain = [x for x in args if not x.startswith("-")]
    if sub == "branch":
        mutating = {"-d", "-D", "--delete", "-m", "-M", "--move", "-c", "-C", "--copy", "-u",
                    "--unset-upstream", "-f", "--force", "--edit-description", "-t", "--track"}
        listing = {"--list", "-l", "-a", "--all", "-r", "--remotes", "--contains", "--no-contains",
                   "--merged", "--no-merged", "--points-at", "--show-current"}
        if set(args) & mutating or any(x.startswith("--set-upstream") for x in args):
            return False
        return not plain or bool(set(args) & listing)
    if sub == "tag":
        mutating = {"-d", "--delete", "-a", "--annotate", "-s", "--sign", "-u", "-f", "--force",
                    "-m", "-F"}
        if set(args) & mutating:
            return False
        return not plain or bool(set(args) & {"-l", "--list", "--contains", "--points-at"})
    if sub == "remote":
        return not plain or plain[0] in ("show", "get-url") or args == ["-v"]
    if sub == "stash":
        return bool(plain) and plain[0] in ("list", "show")
    if sub == "reflog":
        return not plain or plain[0] == "show"
    if sub == "config":
        return bool(set(args) & {"--get", "--get-all", "--list", "-l", "--get-regexp"})
    if sub == "worktree":
        return plain[:1] == ["list"]
    return False


def _readonly_segment(prog, words) -> bool:
    args = words[1:]
    if len(args) == 1 and args[0] in ("--version", "-V", "-v", "version", "--help", "-h"):
        return True
    if prog not in _READONLY:
        return False
    flags = [x for x in args if x.startswith("-")]
    plain = [x for x in args if not x.startswith("-")]
    if prog == "find":
        return not set(args) & {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint",
                                "-fprint0", "-fprintf", "-fls"}
    if prog == "fd":
        return not set(args) & {"-x", "--exec", "-X", "--exec-batch"}
    if prog in ("sort", "tree"):
        return not any(x == "-o" or x.startswith("--output") for x in args)
    if prog == "uniq":
        return len(plain) <= 1
    if prog == "rg":
        return not any(x.startswith("--pre") for x in args)
    if prog == "env":
        return not plain
    if prog == "date":
        return "-s" not in flags
    if prog == "sysctl":
        return "-w" not in flags and not any("=" in x for x in plain)
    if prog == "git":
        sub, gargs, _ = _git_sub(words)
        return sub is not None and _git_readonly(sub, gargs)
    return True


_INLINE_CODE = {"-c", "-e", "--eval", "-E", "--command", "-p", "--print", "-r"}


def _prefix(words) -> str | None:
    """The part of a command that "Always allow" remembers, e.g. 'npm test'.
    None for inline code (python -c, node -e, bash -c): allowing it would allow anything."""
    prog = words[0]
    base = os.path.basename(prog)
    if (base in _SCRIPT_LANGS or base in _SHELLS or base.startswith("python")) and \
            set(words[1:]) & _INLINE_CODE:
        return None
    rest = [x for x in words[1:] if not x.startswith("-")]
    if base.startswith("python") and len(words) > 2 and words[1] == "-m":
        return f"{prog} -m {words[2]}"
    if base.startswith("python") and rest:
        return f"{prog} {rest[0]}"
    if base in _MULTI and rest:
        if (base, rest[0]) in _RUNNERS and len(rest) > 1:
            return f"{prog} {rest[0]} {rest[1]}"
        return f"{prog} {rest[0]}"
    return prog


def assess(command: str, workspace) -> Assessment:
    root = os.path.normpath(str(Path(workspace).expanduser()))
    a = Assessment()
    prepared, complex_ = _prepare(command or "")
    if complex_:
        a.readonly = False
    try:
        tokens = _tokens(prepared)
    except ValueError:            # unbalanced quotes: judge the raw words
        tokens = prepared.split()
        a.readonly = False
    if _CODE_DELETE.search(command or ""):
        a.flag("delete")
    if re.search(r"with administrator privileges", command or ""):
        a.flag("sudo")
    segs, background = _segments(tokens)
    if background:
        a.readonly = False
    cwd = root
    for words, redirects in segs:
        _segment(a, words, redirects, root, cwd)
        w = _unwrap(words)
        if w and os.path.basename(w[0]) == "cd":
            target = w[1] if len(w) > 1 else "~"
            target = os.path.expanduser(target)
            cwd = os.path.normpath(target if os.path.isabs(target) else os.path.join(cwd, target))
    if not segs:
        a.readonly = False
    return a


def _segment(a: Assessment, words, redirects, root, cwd):
    for target in redirects:
        if target.isdigit() or target in ("-", "/dev/null", "/dev/stdout", "/dev/stderr"):
            continue
        a.readonly = False
        if not _inside(target, cwd, root):
            a.flag("outside")
    words = _unwrap(words)
    if not words:
        return
    prog = os.path.basename(words[0])
    args = words[1:]
    if prog in ("sudo", "doas", "su", "pkexec"):
        a.flag("sudo")
        rest = [x for x in args if not x.startswith("-")]
        if rest:
            _segment(a, rest, [], root, cwd)
        return
    if prog in _SHELLS and "-c" in args:
        i = args.index("-c")
        if i + 1 < len(args):
            inner = assess(args[i + 1], root)
            a.guards |= inner.guards
        a.readonly = False
        a.prefixes.append(_prefix(words))
        return
    if prog == "eval":
        inner = assess(" ".join(args), root)
        a.guards |= inner.guards
        a.readonly = False
        a.prefixes.append("eval")
        return
    if prog == "xargs" or (prog == "find" and set(args) & {"-exec", "-execdir", "-ok", "-okdir"}):
        # the rest of the line runs as a command: judge every word that could be a program
        for i, w in enumerate(args):
            if os.path.basename(w) in _DELETE_PROGRAMS:
                a.flag("delete")
            if w in ("-exec", "-execdir", "-ok", "-okdir") and i + 1 < len(args):
                _segment(a, args[i + 1:], [], root, cwd)
    if prog == "find" and "-delete" in args:
        a.flag("delete")

    if prog in _DELETE_PROGRAMS:
        a.flag("delete")
    if prog in ("mkfs", "newfs") or prog.startswith("mkfs.") or \
            (prog == "diskutil" and args[:1] and re.match(r"(erase|zero|reformat|partition|secureErase)",
                                                          args[0], re.I)):
        a.flag("delete")
    if prog == "git":
        sub, gargs, cpath = _git_sub(words)
        if sub:
            _git(a, args, sub, gargs)
            if cpath and not _inside(cpath, cwd, root) and not _git_readonly(sub, gargs):
                a.flag("outside")
    plain_args = [x for x in args if not x.startswith("-")]
    if prog in _INSTALL and plain_args and plain_args[0] in _INSTALL[prog]:
        a.flag("install")
    if prog in _NETWORK:
        a.flag("install")
    if prog in _PUBLISH:
        sub = [x for x in args if not x.startswith("-")][:1]
        if sub and sub[0] in _PUBLISH[prog]:
            if prog != "gh" or (len(args) > 1 and args[1] in ("create", "merge", "delete", "edit",
                                                               "upload", "close", "comment", "set")):
                a.flag("push")
            elif prog == "gh" and sub[0] == "api" and set(args) & {"-X", "--method", "-f", "-F"}:
                a.flag("push")
    if prog in _SCRIPT_LANGS:
        code = " ".join(args)
        if _CODE_DELETE.search(code):
            a.flag("delete")

    # writes outside the project?
    paths = []
    if prog in _WRITE_ALL_ARGS:
        paths = [x for x in args if not x.startswith("-")]
    elif prog in _WRITE_LAST_ARG:
        plain = [x for x in args if not x.startswith("-")]
        paths = plain[-1:]
    elif prog == "sed" and any(x.startswith("-i") for x in args):
        paths = [x for x in args if _pathlike(x)]
    elif prog == "dd":
        paths = [x[3:] for x in args if x.startswith("of=")]
    elif prog in ("curl", "wget"):
        for i, x in enumerate(args):
            if x in ("-o", "-O", "--output", "--output-document") and i + 1 < len(args):
                paths.append(args[i + 1])
    for p in paths:
        if p and not _inside(p, cwd, root):
            a.flag("outside")

    if _readonly_segment(prog, words):
        return
    a.readonly = False
    a.prefixes.append(_prefix(words))


# ---------------------------------------------------------------------- decisions

def _matches(prefix_rule: str, words) -> bool:
    rule = prefix_rule.split()
    return bool(rule) and words[:len(rule)] == rule


def _segments_words(command: str):
    prepared, _ = _prepare(command or "")
    try:
        tokens = _tokens(prepared)
    except ValueError:
        return None
    segs, _ = _segments(tokens)
    return [_unwrap(w) for w, _ in segs if _unwrap(w)]


def decide(tool: str, args: dict, mode: str, cfg: dict, allowed, workspace) -> dict:
    """Returns {"decision": "allow"|"ask", "reasons": [guard labels], "allow_key": str|None,
    "allow_label": str|None}. allow_key is what "Always allow" stores for this chat."""
    allowed = set(allowed or [])
    if tool in READ_TOOLS:
        return {"decision": "allow", "reasons": [], "allow_key": None, "allow_label": None}
    if tool in EDIT_TOOLS:
        ok = mode in ("edits", "all") or "edits" in allowed or tool in allowed
        return {"decision": "allow" if ok else "ask", "reasons": [], "allow_key": "edits",
                "allow_label": "Allow all edits in this chat"}
    if tool != "run_command":
        return {"decision": "ask", "reasons": [], "allow_key": None, "allow_label": None}

    command = (args or {}).get("command") or ""
    a = assess(command, workspace)
    guards = [g for g in GUARDS if g in a.guards and g in set(cfg.get("always_ask") or [])]
    reasons = [GUARDS[g] for g in guards]
    prefixes = list(dict.fromkeys(a.prefixes))
    key = f"cmd:{prefixes[0]}" if len(prefixes) == 1 and prefixes[0] else None
    label = f"Always allow `{prefixes[0]}`" if key else None
    if guards:
        return {"decision": "ask", "reasons": reasons, "allow_key": None, "allow_label": None}
    if a.readonly and cfg.get("auto_allow_readonly", True):
        return {"decision": "allow", "reasons": [], "allow_key": None, "allow_label": None}
    if mode == "all" or "run_command" in allowed:
        return {"decision": "allow", "reasons": [], "allow_key": key, "allow_label": label}
    rules = [r for r in list(cfg.get("allowed_commands") or []) + [x[4:] for x in allowed if x.startswith("cmd:")] if r]
    segs = _segments_words(command)
    if segs and rules and all(
            any(_matches(r, w) for r in rules) or
            (cfg.get("auto_allow_readonly", True) and _readonly_segment(os.path.basename(w[0]), w))
            for w in segs) and not _prepare(command)[1]:
        return {"decision": "allow", "reasons": [], "allow_key": key, "allow_label": label}
    return {"decision": "ask", "reasons": [], "allow_key": key, "allow_label": label}
