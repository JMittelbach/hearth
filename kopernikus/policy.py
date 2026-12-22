"""Which tool calls Kopernikus may run on its own, and which need the user's OK.

Three layers, checked in this order:
  1. Guards: kinds of commands that always need approval, in every mode (deleting files,
     discarding git changes, pushing, sudo, writing outside the project, ...). The user
     picks which guards are on. While any guard is on, a command whose effect the analysis
     cannot see (code piped into a shell, a program name built from a variable, inline code
     that starts other programs, ...) needs approval as well.
  2. Allowed: read-only commands (ls, cat, git status, ...) and command prefixes the user
     allowed, in the settings or with "Always allow" in a chat.
  3. Mode: ask (edits and commands need approval) | edits (only commands) | all.

The analysis parses shell commands conservatively and treats what it does not understand
as "needs approval". It is a safety net, not a wall: commands that run without the user's
OK also run inside the OS sandbox (sandbox.py) where one is available.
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
UNCHECKED = "Runs code Kopernikus cannot check"

READ_TOOLS = {"list_dir", "find_files", "read_file", "grep"}
EDIT_TOOLS = {"edit_file", "write_file"}

_OPS = ("&>>", "<<<", ";;", "&&", "||", "|&", ">>", ">|", ">&", "&>", "<<", "<>", "<&",
        ";", "&", "|", "(", ")", ">", "<")
_OUT = {">", ">>", ">|", "&>", "&>>", ">&", "<>"}
_IN = {"<", "<<", "<<<", "<&"}
_SUB = "__KOPSUB{}__"
_DOC = "__KOPDOC{}__"
_DEV_OK = {"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "/dev/zero"}
_TEMP_DIRS = tuple({form.rstrip("/") + "/"
                    for p in ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders",
                              tempfile.gettempdir())
                    for form in (os.path.normpath(p), os.path.realpath(p))})
_SYSTEM_BIN = ("/bin/", "/usr/bin/", "/sbin/", "/usr/sbin/")

# shell words that only structure a command: "{ rm x; }", "if ...; then rm x; fi", "! rm x"
_RESERVED = {"{", "}", "!", "if", "then", "else", "elif", "fi", "while", "until", "do", "done",
             "coproc", "-"}
_NEUTRAL = {"for", "select", "case", "esac", "in"}       # loop and case headers run nothing
# Wrappers run the rest of their words as a command: name -> options that take a value
_WRAPPERS = {
    "env": {"-u", "--unset", "-C", "--chdir", "-P"}, "nohup": set(), "builtin": set(),
    "command": set(), "exec": {"-a"}, "noglob": set(), "nocorrect": set(), "time": {"-f", "-o"},
    "nice": {"-n", "--adjustment"}, "caffeinate": {"-t", "-w"}, "setsid": set(),
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "gtimeout": {"-s", "--signal", "-k", "--kill-after"}, "stdbuf": {"-i", "-o", "-e"},
    "ionice": {"-c", "-n", "-p"}, "unbuffer": set(), "xcrun": {"--sdk", "--toolchain"},
    "arch": {"-arch"}, "repeat": set(),
}
_COUNTED = {"timeout": 1, "gtimeout": 1, "repeat": 1}   # positional words before the command
_SUDO = {"sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U", "-T", "--user",
                  "--group", "--chdir", "--host", "--prompt", "--role", "--type", "--other-user"},
         "doas": {"-u", "-C"}, "pkexec": {"--user"}, "run0": {"-u", "--user", "-D", "--chdir"}}
_SHELLS = {"sh", "bash", "zsh", "dash", "fish", "ksh", "mksh", "csh", "tcsh", "ash", "busybox"}
_INTERPRETERS = {"python", "python2", "python3", "pypy", "pypy3", "node", "nodejs", "deno", "bun",
                 "perl", "ruby", "php", "lua", "luajit", "Rscript", "R", "julia", "swift",
                 "tclsh", "wish", "pwsh", "powershell", "groovy", "elixir", "irb", "ts-node",
                 "tsx", "jshell"}
# options after which an interpreter takes code instead of a script file
_CODE_FLAGS = {
    "python": {"-c"}, "node": {"-e", "--eval", "-p", "--print"},
    "nodejs": {"-e", "--eval", "-p", "--print"}, "bun": {"-e", "--eval", "-p", "--print"},
    "ts-node": {"-e", "--eval", "-p", "--print"}, "tsx": {"-e", "--eval", "-p", "--print"},
    "deno": {"eval"}, "php": {"-r"}, "julia": {"-e", "--eval", "-E", "--print"},
    "pwsh": {"-c", "-Command", "-command", "-EncodedCommand"},
    "powershell": {"-c", "-Command", "-command", "-EncodedCommand"},
    "elixir": {"-e", "--eval"},
}
_DEFAULT_CODE_FLAGS = {"-c", "-e", "--eval"}
# Programs that start other programs in ways the analysis cannot follow
_LAUNCHERS = {"open", "xdg-open", "gio", "osascript", "launchctl", "at", "batch",
              "systemd-run", "systemctl", "security", "parallel", "script", "expect",
              "tmux", "screen"}
_EXEC_VARS = {"PATH", "IFS", "ENV", "BASH_ENV", "ZDOTDIR", "PROMPT_COMMAND", "PAGER", "MANPAGER",
              "GIT_PAGER", "EDITOR", "VISUAL", "GIT_EDITOR", "GIT_SEQUENCE_EDITOR", "GIT_SSH",
              "GIT_SSH_COMMAND", "GIT_EXTERNAL_DIFF", "GIT_ASKPASS", "SSH_ASKPASS", "SUDO_ASKPASS",
              "GIT_EXEC_PATH", "GIT_TEMPLATE_DIR", "GIT_DIR", "GIT_WORK_TREE", "GIT_CONFIG",
              "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
              "GIT_PROXY_COMMAND", "NODE_OPTIONS", "PERL5OPT", "RUBYOPT", "PYTHONSTARTUP",
              "PYTHONHOME", "BROWSER", "SHELL", "LESSOPEN", "LESSCLOSE", "FCEDIT", "HOME",
              "XDG_CONFIG_HOME", "TERMINFO", "INPUTRC"}
_EXEC_VAR_PREFIXES = ("DYLD_", "LD_", "GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_", "BASH_FUNC_")

# Programs that only read. Some need extra argument checks, see _readonly_segment.
_READONLY = {
    "ls", "cat", "head", "tail", "wc", "pwd", "echo", "printf", "which", "type", "whereis",
    "file", "stat", "du", "df", "tree", "grep", "egrep", "fgrep", "rg", "ag", "ack", "sort",
    "uniq", "cut", "tr", "nl", "column", "diff", "cmp", "comm", "basename", "dirname",
    "realpath", "readlink", "date", "cal", "uname", "whoami", "id", "hostname", "sw_vers",
    "uptime", "true", "false", "test", "[", "[[", "jq", "md5", "shasum", "sha1sum", "sha256sum",
    "md5sum", "cksum", "hexdump", "od", "strings", "printenv", "locale", "ps", "pgrep", "cd",
    "find", "fd", "git", "env", "otool", "nm", "sysctl",
}
_GIT_READONLY = {"status", "diff", "log", "show", "blame", "rev-parse", "ls-files", "ls-tree",
                 "describe", "shortlog", "cat-file", "grep", "whatchanged", "count-objects",
                 "check-ignore", "name-rev", "merge-base", "for-each-ref", "version", "help",
                 "show-ref", "rev-list", "annotate", "range-diff", "diff-tree", "diff-files",
                 "diff-index"}
_GIT_SAFE_GLOBAL = {"-C", "--no-pager", "-P", "--no-optional-locks", "--literal-pathspecs",
                    "--glob-pathspecs", "--noglob-pathspecs", "--icase-pathspecs",
                    "--no-replace-objects", "--no-advice"}
_GIT_VALUE_GLOBAL = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env",
                     "--exec-path", "--super-prefix", "--list-cmds", "--attr-source"}
# git config keys that cannot make git run a program
_GIT_SAFE_KEYS = ("user.", "color.", "advice.", "core.quotepath", "core.autocrlf",
                  "core.safecrlf", "core.filemode", "core.ignorecase", "init.defaultbranch",
                  "commit.gpgsign", "tag.gpgsign", "pull.rebase", "pull.ff", "merge.ff",
                  "push.default", "push.autosetupremote", "log.", "format.pretty",
                  "diff.noprefix", "diff.renames", "diff.algorithm", "status.", "i18n.",
                  "safe.directory", "column.", "branch.sort", "fetch.prune", "rebase.autosquash",
                  "rerere.enabled")
_DELETE_PROGRAMS = {"rm", "rmdir", "unlink", "shred", "srm", "trash", "rimraf"}
_WRITE_ALL_ARGS = {"rm", "rmdir", "unlink", "shred", "srm", "trash", "mv", "touch", "mkdir",
                   "chmod", "chown", "chgrp", "tee", "truncate", "tar", "zip", "unzip",
                   "chflags", "xattr", "setfile"}
_WRITE_LAST_ARG = {"cp", "ln", "install", "rsync", "ditto", "scp"}
_VALUE_OPTS = {"cp": {"-t", "-S", "--target-directory", "--suffix"},
               "mv": {"-t", "-S", "--target-directory", "--suffix"},
               "ln": {"-t", "-S", "--target-directory", "--suffix"},
               "install": {"-t", "-m", "-o", "-g", "-S", "--target-directory", "--mode",
                           "--owner", "--group", "--suffix"},
               "rsync": {"-e", "--rsh", "--rsync-path", "--exclude", "--include", "-f",
                         "--filter", "--files-from", "--exclude-from", "--include-from"},
               "scp": {"-i", "-P", "-o", "-F", "-c", "-l", "-S", "-J"},
               "truncate": {"-s", "--size", "-r", "--reference"},
               "touch": {"-t", "-d", "-r", "--date", "--reference"},
               "tar": {"-f", "--file", "-C", "--directory", "-T", "--files-from", "-X",
                       "--exclude-from", "--exclude"},
               "zip": {"-b", "-n", "-t", "-tt", "-x", "-i"}, "unzip": {"-x"},
               "mkdir": {"-m", "--mode"}, "xattr": {"-w", "-d"}}
_INSTALL = {
    "pip": {"install", "download", "wheel"}, "pip3": {"install", "download", "wheel"},
    "uv": {"add", "sync", "pip", "tool"}, "poetry": {"add", "install", "update"},
    "pipx": {"install", "run", "upgrade"}, "npm": {"install", "i", "ci", "add", "update", "exec"},
    "pnpm": {"install", "i", "add", "update", "dlx"}, "yarn": {"install", "add", "upgrade", "dlx"},
    "bun": {"install", "add", "i", "x"}, "brew": {"install", "upgrade", "reinstall", "tap"},
    "gem": {"install", "update"}, "cargo": {"install", "add", "update"},
    "go": {"install", "get"}, "conda": {"install", "create", "update"},
    "mamba": {"install", "create", "update"}, "port": {"install"},
    "apt": {"install"}, "apt-get": {"install"}, "dnf": {"install"}, "yum": {"install"},
    "composer": {"install", "require", "update"}, "swift": {"package"}, "git": {"clone"},
}
_NETWORK = {"curl", "wget", "npx", "bunx", "pnpx", "ssh", "sftp", "ftp", "nc", "ncat", "telnet",
            "aria2c", "scp"}
_PUBLISH = {"npm": {"publish"}, "yarn": {"publish", "npm"}, "pnpm": {"publish"},
            "cargo": {"publish"}, "gem": {"push"}, "twine": {"upload"}, "docker": {"push"},
            "poetry": {"publish"}, "uv": {"publish"}, "flit": {"publish"}, "pod": {"trunk"},
            "gh": {"pr", "release", "repo", "gist", "issue", "api", "secret", "workflow"}}
_CODE_DELETE = re.compile(r"rmtree|os\.remove|os\.unlink|\.unlink\(|\.rmdir\(|unlinkSync|rmSync|"
                          r"fs\.rm\b|fs\.unlink|rimraf|File\.delete|FileUtils\.rm|\bremove_dir|"
                          r"os\.removedirs|send2trash")
# inline code that starts programs or evaluates strings: the analysis cannot follow it
_CODE_EXEC = re.compile(
    r"\bsubprocess\b|\bPopen\b|\bos\s*\.\s*(system|popen|exec\w*|spawn\w*|posix_spawn\w*|fork\w*)\b|"
    r"\bpty\b|(?<![.\w])(exec|eval|compile|__import__|getattr|globals|breakpoint|Function)\s*\(|"
    r"\bimportlib\b|\bbuiltins\b|\bctypes\b|\bcffi\b|\bdlopen\b|child_process|"
    r"(?<![.\w])(execSync|execFileSync|spawnSync|execFile|spawn|fork)\s*\(|\bvm\s*\.\s*run|"
    r"\bDeno\s*\.\s*(run|Command)\b|\bBun\s*\.\s*(spawn|\$)|(?<![.\w])system\s*\(|"
    r"\bIO\s*\.\s*popen|\bOpen3\b|\bKernel\s*\.\s*(exec|system|spawn)|%x[(\[{]|\bqx\b|"
    r"\b(shell_exec|passthru|proc_open|popen|pcntl_exec)\s*\(|"
    r"\bimport\b[^\n;]*\b(system|popen|Popen|check_output|getoutput|call|run)\b|"
    r"do\s+shell\s+script|\bdo\s+script\b|-EncodedCommand")
_CODE_WRITE = re.compile(
    r"\bopen\s*\([^)]*['\"][rwxabt+]*[wax+][rwxabt+]*['\"]|\bwrite_(text|bytes)\s*\(|"
    r"\b(writeFile|appendFile|writeFileSync|appendFileSync|createWriteStream|copyFile|"
    r"copyFileSync|cpSync|renameSync|mkdirSync|symlinkSync|linkSync)\b|"
    r"\bshutil\s*\.\s*(copy\w*|move)|\bos\s*\.\s*(rename|replace|makedirs|mkdir|symlink|link|"
    r"chmod|chown|truncate)\b|\.(rename|replace|mkdir|touch|symlink_to|hardlink_to|chmod)\s*\(|"
    r"\bFile\s*\.\s*(write|open|new)|\bIO\s*\.\s*write|\bfile_put_contents|"
    r"\bfopen\s*\([^)]*['\"][wax]|\btarfile\b|\bzipfile\b|\bFileUtils\b|"
    r"\bfs\s*\.\s*(write|append|rename|mkdir|symlink|link|chmod|copy|cp)\w*")
_CODE_HOME = re.compile(r"expanduser|Path\s*\.\s*home|homedir|os\.environ|getenv|\$HOME|"
                        r"ENV\s*\[|process\.env")
_CODE_NET = re.compile(r"\burllib\b|\brequests\b|\bhttp\.client\b|\bhttpx\b|\bsocket\b|"
                       r"\bfetch\s*\(|\baxios\b|\bhttps?\s*\.\s*(get|request)\b|\bLWP\b|"
                       r"Net::HTTP|open-uri|\bcurl_")
_MULTI = {"git", "npm", "pnpm", "yarn", "bun", "cargo", "go", "docker", "kubectl", "gh", "uv",
          "poetry", "pip", "pip3", "brew", "swift", "dotnet", "make", "just", "mvn", "gradle",
          "xcodebuild", "deno", "rake", "bundle", "mix", "flutter", "dart", "terraform", "hatch",
          "tox", "nox", "pnpx", "npx"}
_RUNNERS = {("npm", "run"), ("pnpm", "run"), ("yarn", "run"), ("bun", "run"), ("uv", "run"),
            ("poetry", "run"), ("bundle", "exec"), ("hatch", "run"), ("deno", "task")}
_NO_PREFIX = {"xargs", "parallel", "watch", "eval", "source", ".", "trap", "alias", "sudo",
              "doas", "su", "pkexec", "run0"}


@dataclass
class Assessment:
    readonly: bool = True
    guards: set = field(default_factory=set)
    prefixes: list = field(default_factory=list)   # one per segment that is not read-only
    opaque: bool = False       # runs code the analysis cannot see
    complex: bool = False      # substitutions or heredocs: prefix rules do not apply
    segments: list = field(default_factory=list)   # (words, readonly) per simple command

    def flag(self, guard):
        self.guards.add(guard)
        self.readonly = False

    def dark(self):
        self.opaque = True
        self.readonly = False

    def absorb(self, other: "Assessment"):
        """Take over what a nested command does (sh -c, xargs, find -exec, ...)."""
        self.guards |= other.guards
        self.opaque |= other.opaque
        self.readonly &= other.readonly


@dataclass
class Seg:
    words: list
    outs: list = field(default_factory=list)   # output redirect targets
    stdin: tuple = None                         # ("pipe"|"doc"|"str"|"file", text)


# ---------------------------------------------------------------------- parsing

def _match_paren(s: str, i: int) -> int:
    """Index of the ')' matching the '(' at s[i], or -1."""
    depth, quote, j = 0, None, i
    while j < len(s):
        c = s[j]
        if quote == "'":
            if c == "'":
                quote = None
        elif c == "\\":
            j += 1
        elif quote == '"':
            if c == '"':
                quote = None
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return -1


def _read_doc(s: str, i: int, word: str, strip_tabs: bool):
    """Body of a heredoc that starts at s[i]; returns (body, index after the end line)."""
    lines, j = [], i
    while j <= len(s):
        k = s.find("\n", j)
        line = s[j:] if k < 0 else s[j:k]
        if (line.lstrip("\t") if strip_tabs else line) == word:
            return "\n".join(lines), (len(s) if k < 0 else k + 1)
        lines.append(line)
        if k < 0:
            break
        j = k + 1
    return "\n".join(lines), len(s)      # no end line: the shell reads to the end


def _lex(command: str):
    """Prepare a command for shlex. Pulls out command substitutions ($(...), `...`, <(...),
    >(...)) and heredoc bodies, drops comments and turns unquoted newlines into ';'.
    Returns (text, substitutions, heredocs {placeholder: body}, broken)."""
    out, subs, docs, waiting = [], [], {}, []
    i, n, quote, broken = 0, len(command), None, False
    while i < n:
        c = command[i]
        if quote == "'":
            out.append(c)
            quote = None if c == "'" else quote
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            if command[i + 1] != "\n":           # backslash-newline continues the line
                out.append(command[i:i + 2])
            i += 2
            continue
        if command.startswith("$(", i) or (quote is None and command.startswith(("<(", ">("), i)):
            end = _match_paren(command, i + 1)
            if end < 0:
                return "".join(out) + command[i:], subs, docs, True
            subs.append(command[i + 2:end])
            out.append(_SUB.format(len(subs) - 1))
            i = end + 1
            continue
        if c == "`":
            end = command.find("`", i + 1)
            if end < 0:
                return "".join(out) + command[i:], subs, docs, True
            subs.append(command[i + 1:end])
            out.append(_SUB.format(len(subs) - 1))
            i = end + 1
            continue
        if quote == '"':
            out.append(c)
            quote = None if c == '"' else quote
            i += 1
            continue
        if c in "'\"":
            quote = c
        elif c == "#" and (i == 0 or command[i - 1] in " \t\n;&|()"):
            k = command.find("\n", i)
            i = n if k < 0 else k
            continue
        elif command.startswith("<<<", i):
            out.append("<<<")
            i += 3
            continue
        elif command.startswith("<<", i):
            m = re.match(r"<<(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|\\?([^\s;&|<>()]+))",
                         command[i:])
            if not m:
                broken = True
            else:
                word = next(g for g in m.groups()[1:] if g is not None)
                key = _DOC.format(len(docs) + len(waiting))
                waiting.append((key, word, bool(m.group(1))))
                out.append(f" << {key} ")
                i += m.end()
                continue
        elif c == "\n":
            out.append(" ; ")
            i += 1
            while waiting:
                key, word, strip = waiting.pop(0)
                docs[key], i = _read_doc(command, i, word, strip)
            continue
        out.append(c)
        i += 1
    for key, _, _ in waiting:            # heredoc on the last line: empty body
        docs[key] = ""
    return "".join(out), subs, docs, broken or quote is not None


def _split_op(tok: str) -> list:
    """'&&' stays one token; a run like ';>' becomes [';', '>']."""
    parts, i = [], 0
    while i < len(tok):
        op = next((o for o in _OPS if tok.startswith(o, i)), tok[i])
        parts.append(op)
        i += len(op)
    return parts


def _tokens(text: str) -> list:
    lx = shlex.shlex(text, posix=True, punctuation_chars=True)
    lx.whitespace_split = True
    lx.commenters = ""            # comments were removed by _lex, at word starts only
    out = []
    for t in lx:
        out.extend(_split_op(t) if _is_op(t) else [t])
    return out


def _is_op(tok: str) -> bool:
    return bool(tok) and all(ch in "();<>|&" for ch in tok)


def _segments(tokens, docs):
    """Split tokens into simple commands with their redirects and standard input."""
    segs, words, outs, stdin = [], [], [], None
    pending, background, piped = None, False, False
    for t in tokens:
        if pending:
            if pending in _OUT:
                outs.append(t)
            elif pending == "<<":
                stdin = ("doc", docs.get(t, ""))
            elif pending == "<<<":
                stdin = ("str", t)
            elif pending == "<":
                stdin = ("file", t)
            pending = None
            continue
        if _is_op(t):
            if t in _OUT or t in _IN:
                pending = t
                if words and words[-1].isdigit():   # "2>" arrives as "2", ">"
                    words.pop()
                continue
            if t == "&":
                background = True
            if words or outs or stdin:
                segs.append(Seg(words, outs, stdin or (("pipe", "") if piped else None)))
            piped = t in ("|", "|&")
            words, outs, stdin = [], [], None
            continue
        words.append(t)
    if words or outs or stdin:
        segs.append(Seg(words, outs, stdin or (("pipe", "") if piped else None)))
    return segs, background


def _assignment(word: str):
    m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)\+?=(.*)", word, re.S)
    return (m.group(1), m.group(2)) if m else None


def _exec_var(name: str) -> bool:
    return (name in _EXEC_VARS or name.startswith(_EXEC_VAR_PREFIXES)
            or name.endswith(("_COMMAND", "_CMD")))


def _dynamic(word: str) -> bool:
    """A program name the analysis cannot know: built from variables, substitutions or globs."""
    return ("$" in word or "__KOPSUB" in word or any(ch in word for ch in "*?[")
            or ("{" in word and "," in word))


def _code_flag(lang: str, word: str) -> bool:
    if lang in ("perl", "ruby"):
        return bool(re.fullmatch(r"-[a-zA-Z]*[eE]", word))
    return word in _CODE_FLAGS.get(lang, _DEFAULT_CODE_FLAGS)


# ---------------------------------------------------------------------- paths

def _real(p: str) -> str:
    """realpath of the existing part of p, with the rest appended."""
    head, tail = p, []
    while head and not os.path.lexists(head):
        parent = os.path.dirname(head)
        if parent == head:
            break
        tail.append(os.path.basename(head))
        head = parent
    try:
        real = os.path.realpath(head)
    except OSError:
        real = head
    return os.path.normpath(os.path.join(real, *reversed(tail)) if tail else real)


def _expand(path: str, cwd):
    """Expand ~ and the variables whose value is known; None when the path is unknowable."""
    if "__KOPSUB" in path:
        return None
    if path.startswith("~"):
        if path == "~" or path.startswith("~/"):
            path = str(Path.home()) + path[1:]
        else:
            return None                      # ~otheruser

    def var(m):
        name = m.group(1) or m.group(2)
        value = {"HOME": str(Path.home()), "PWD": cwd,
                 "TMPDIR": os.environ.get("TMPDIR") or "/tmp"}.get(name)
        if value is None:
            raise KeyError(name)
        return value
    try:
        return re.sub(r"\$\{(\w+)\}|\$(\w+)", var, path) if "$" in path else path
    except KeyError:
        return None


def _braces(word: str) -> list:
    """One level of brace expansion: 'src/{a,b}' -> ['src/a', 'src/b']."""
    m = re.search(r"\{([^{}]*,[^{}]*)\}", word)
    if not m:
        return [word]
    return [word[:m.start()] + alt + word[m.end():] for alt in m.group(1).split(",")]


def _resolve(path: str, cwd, root):
    p = _expand(path, cwd)
    if p is None or ("{" in p and "," in p) or "$" in p:
        return None
    if not os.path.isabs(p):
        if cwd is None:
            return None
        p = os.path.join(cwd, p)
    return _real(p)


def _within(p: str, root: str) -> bool:
    return p == root or p.startswith(root + "/") or (p + "/").startswith(_TEMP_DIRS)


def _inside(path: str, cwd, root) -> bool:
    """Whether writing `path` stays in the project (or a temp folder). git's own folder does
    not count: hooks and config written there make git run programs."""
    if path in ("-", "") or path in _DEV_OK or path.startswith("/dev/fd/"):
        return True
    for alt in _braces(path):
        p = _resolve(alt, cwd, root)
        if p is None or "/.git/" in p + "/" or not _within(p, root):
            return False
    return True


def _exists(path: str, cwd) -> bool:
    return cwd is not None and not path.startswith("-") and os.path.exists(os.path.join(cwd, path))


def _pathlike(arg: str) -> bool:
    return not arg.startswith("-") and ("/" in arg or arg.startswith("~") or arg.startswith(".."))


def _plain(prog: str, args: list) -> list:
    """Arguments that are not options or option values."""
    takes = _VALUE_OPTS.get(prog, set())
    out, skip = [], False
    for x in args:
        if skip:
            skip = False
            continue
        if x in takes:
            skip = True
            continue
        if not x.startswith("-") or x == "-":
            out.append(x)
    return out


def _option(args: list, names) -> list:
    """Values of the given options, in '-t DIR' and '--opt=DIR' forms."""
    vals = []
    for i, x in enumerate(args):
        if x in names and i + 1 < len(args):
            vals.append(args[i + 1])
        elif "=" in x and x.split("=", 1)[0] in names:
            vals.append(x.split("=", 1)[1])
    return vals


# ---------------------------------------------------------------------- analysis

def _root(workspace) -> str:
    return _real(os.path.normpath(os.path.expanduser(str(workspace))))


def assess(command: str, workspace) -> Assessment:
    root = _root(workspace)
    a = Assessment()
    _assess_into(a, command or "", root, root, 0)
    return a


def _assess_into(a: Assessment, command: str, root: str, cwd, depth: int):
    if depth > 6:
        a.dark()
        return
    text, subs, docs, broken = _lex(command)
    if broken:
        a.dark()
    if subs or docs:
        a.complex = True
    for sub in subs:
        inner = Assessment()
        _assess_into(inner, sub, root, cwd, depth + 1)
        a.absorb(inner)
        a.readonly = False
    try:
        tokens = _tokens(text)
    except ValueError:            # unbalanced quotes: judge the raw words
        tokens = text.split()
        a.dark()
    if _CODE_DELETE.search(command):
        a.flag("delete")
    if re.search(r"with administrator privileges", command):
        a.flag("sudo")
    segs, background = _segments(tokens, docs)
    if background:
        a.readonly = False
    if not segs and not subs:
        a.readonly = False
    for seg in segs:
        cwd = _segment(a, seg, root, cwd, depth)


def _nested(a: Assessment, words, root, cwd, depth, stdin=None):
    """Judge a command that another command runs (xargs, find -exec, sudo, ...)."""
    inner = Assessment()
    _segment(inner, Seg(list(words), [], stdin), root, cwd, depth + 1)
    a.absorb(inner)


def _nested_text(a: Assessment, text: str, root, cwd, depth):
    inner = Assessment()
    _assess_into(inner, text, root, cwd, depth + 1)
    a.absorb(inner)


def _unwrap(a: Assessment, words, root, cwd, depth):
    """Skip wrappers such as env, nohup, timeout 10 and return the effective command.
    Returns None when the wrapper's command was judged here (env -S '...')."""
    while words:
        prog = os.path.basename(words[0])
        if prog not in _WRAPPERS or len(words) == 1:
            return words
        if prog == "command" and words[1] in ("-v", "-V"):
            return words        # `command -v x` only looks something up
        takes, rest, count = _WRAPPERS[prog], words[1:], _COUNTED.get(prog, 0)
        while rest:
            w = rest[0]
            if prog == "env" and (w in ("-S", "--split-string") or w.startswith(("-S", "--split-string="))):
                if w in ("-S", "--split-string"):
                    text, after = (rest[1] if len(rest) > 1 else ""), rest[2:]
                else:
                    text, after = (w.split("=", 1)[1] if "=" in w else w[2:]), rest[1:]
                _nested_text(a, " ".join([text] + after), root, cwd, depth)
                a.readonly = False
                return None
            if w in takes:
                rest = rest[2:]
            elif w.startswith("-") and w != "-":
                rest = rest[1:]
            elif prog == "env" and _assignment(w):
                if _exec_var(_assignment(w)[0]):
                    a.dark()
                a.readonly = False
                rest = rest[1:]
            elif count:
                count -= 1
                rest = rest[1:]
            else:
                break
        if not rest:
            return words
        words = rest
    return words


def _segment(a: Assessment, seg: Seg, root, cwd, depth):
    """Judge one simple command; returns the working folder after it (None if unknown)."""
    for target in seg.outs:
        if target.isdigit() or target in _DEV_OK or target == "-":
            continue
        a.readonly = False
        if not _inside(target, cwd, root):
            a.flag("outside")
    words = list(seg.words)
    envs = []
    while words and _assignment(words[0]):
        envs.append(_assignment(words.pop(0)))
    if envs:
        a.readonly = False
        if any(_exec_var(name) for name, _ in envs):
            a.dark()
    while words and (words[0] in _RESERVED or words[0] == "function"):
        words = words[2:] if words[0] == "function" else words[1:]
    if not words or words[0] in _NEUTRAL:
        return cwd
    words = _unwrap(a, words, root, cwd, depth)
    if not words:
        return cwd
    if _dynamic(words[0]):
        a.dark()
        a.prefixes.append(None)
        a.segments.append((words, False))
        return cwd
    prog = os.path.basename(words[0])
    qualified = "/" in words[0]
    args = words[1:]
    stdin = seg.stdin or (None, "")
    opaque_before = a.opaque

    if prog in _SUDO or prog == "su":
        a.flag("sudo")
        if prog == "su":
            for code in _option(args, {"-c", "--command"}):
                _nested_text(a, code, root, cwd, depth)
        else:
            rest, takes = list(args), _SUDO[prog]
            while rest and rest[0].startswith("-"):
                rest = rest[2:] if rest[0] in takes else rest[1:]
            if rest:
                _nested(a, rest, root, cwd, depth, seg.stdin)
    elif prog in _SHELLS:
        _shell(a, args, stdin, root, cwd, depth)
    elif prog in _INTERPRETERS or re.fullmatch(r"python\d(\.\d+)?|pypy\d(\.\d+)?", prog):
        _interpreter(a, prog, args, stdin, root, cwd, depth)
    elif prog == "eval":
        code = " ".join(args)
        if "$" in code or "__KOPSUB" in code:
            a.dark()
        else:
            _nested_text(a, code, root, cwd, depth)
    elif prog in ("source", "."):
        if any(_dynamic(x) for x in args[:1]):
            a.dark()
    elif prog == "alias":
        for x in args:
            if "=" in x:
                _nested_text(a, x.split("=", 1)[1], root, cwd, depth)
    elif prog == "trap" and args:
        _nested_text(a, args[0], root, cwd, depth)
    elif prog == "xargs":
        _xargs(a, args, root, cwd, depth)
    elif prog == "watch":
        rest = list(args)
        while rest and rest[0].startswith("-"):
            rest = rest[2:] if rest[0] in ("-n", "--interval") else rest[1:]
        if rest:
            _nested_text(a, " ".join(rest), root, cwd, depth)
    elif prog in _LAUNCHERS or (prog == "crontab" and args != ["-l"]):
        a.dark()

    if prog == "find":
        _find(a, args, root, cwd, depth)
    if prog == "fd":
        for i, w in enumerate(args):
            if w in ("-x", "--exec", "-X", "--exec-batch") and i + 1 < len(args):
                cmd = []
                for x in args[i + 1:]:
                    if x == ";":
                        break
                    cmd.append(x)
                _nested(a, cmd, root, cwd, depth)
                break
    if prog in _DELETE_PROGRAMS:
        a.flag("delete")
    if prog in ("mkfs", "newfs") or prog.startswith("mkfs.") or \
            (prog == "diskutil" and args[:1] and re.match(r"(erase|zero|reformat|partition|secureErase)",
                                                          args[0], re.I)):
        a.flag("delete")
    if prog == "git":
        _git(a, words, root, cwd, depth)
    _flag_tables(a, prog, args)
    if prog == "defaults" and args[:1] and args[0] in ("write", "delete", "import", "rename"):
        a.flag("outside")
    _write_paths(a, prog, args, root, cwd)

    readonly = a.opaque == opaque_before and not envs and _readonly_segment(prog, words, qualified)
    if readonly:
        a.segments.append((words, True))
    else:
        a.readonly = False
        a.prefixes.append(_prefix(words))
        a.segments.append((words, False))
    if prog in ("cd", "pushd"):
        target = next((x for x in args if not x.startswith("-") or x == "-"), "~")
        return None if target == "-" else _resolve(target, cwd, root)
    if prog == "popd":
        return None
    return cwd


def _flag_tables(a: Assessment, prog: str, args: list):
    plain_args = [x for x in args if not x.startswith("-")]
    if prog == "pacman":
        if args and re.match(r"-S|--sync", args[0]):
            a.flag("install")
    elif prog in _INSTALL and plain_args and plain_args[0] in _INSTALL[prog]:
        a.flag("install")
    if prog in _NETWORK:
        a.flag("install")
    if prog in _PUBLISH:
        sub = plain_args[:1]
        if sub and sub[0] in _PUBLISH[prog]:
            if prog != "gh" or (len(args) > 1 and args[1] in ("create", "merge", "delete", "edit",
                                                               "upload", "close", "comment", "set")):
                a.flag("push")
            elif prog == "gh" and sub[0] == "api" and set(args) & {"-X", "--method", "-f", "-F"}:
                a.flag("push")
    if prog in ("rsync", "scp"):
        if any(re.match(r"^[\w.@-]+:", x) for x in _plain(prog, args)):
            a.flag("push")


def _shell(a: Assessment, args, stdin, root, cwd, depth):
    """sh -c CODE, sh script.sh, or code arriving on standard input."""
    i, want_code, reads_stdin = 0, False, False
    while i < len(args):
        w = args[i]
        if w == "--":
            i += 1
            break
        if w in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            i += 2
            continue
        if w == "--command":
            want_code = True
        elif w.startswith("-") and not w.startswith("--") and len(w) > 1:
            want_code |= "c" in w[1:]
            reads_stdin |= "s" in w[1:]
        elif not w.startswith(("+", "--")):
            break
        i += 1
    rest = args[i:]
    if want_code:
        if rest:
            _nested_text(a, rest[0], root, cwd, depth)
        return
    if rest and rest[0] != "-" and not reads_stdin:
        return                          # runs a script file
    kind, text = stdin
    if kind in ("doc", "str"):
        _nested_text(a, text, root, cwd, depth)
    elif kind == "pipe":
        a.dark()


def _interpreter(a: Assessment, prog, args, stdin, root, cwd, depth):
    lang = "python" if prog.startswith(("python", "pypy")) else prog
    in_place = lang in ("perl", "ruby") and any(re.fullmatch(r"-[a-zA-Z]*i\S*", x) for x in args)
    codes, script, module, i = [], None, None, 0
    while i < len(args):
        w = args[i]
        if _code_flag(lang, w):
            codes.append(args[i + 1] if i + 1 < len(args) else "")
            i += 2
            continue
        if codes:
            i += 1
            continue
        if lang == "python" and w == "-m":
            module = args[i + 1:]
            break
        if w in ("-W", "-X", "-r", "--require", "-I", "--import", "--loader", "-M"):
            i += 2
            continue
        if w == "-" or not w.startswith("-"):
            script = w
            break
        i += 1
    for code in codes:
        _scan_code(a, code, lang, root, cwd)
    if codes:
        pass
    elif module:
        mod = module[0]
        if mod in ("pip", "pip3", "twine", "uv", "poetry", "pipx"):
            _flag_tables(a, mod, module[1:])
        elif mod == "ensurepip":
            a.flag("install")
    elif script is None or script == "-":
        kind, text = stdin
        if kind in ("doc", "str"):
            _scan_code(a, text, lang, root, cwd)
        elif kind == "pipe":
            a.dark()
    if in_place:
        for p in args:
            if _pathlike(p) and not _inside(p, cwd, root):
                a.flag("outside")


def _scan_code(a: Assessment, code: str, lang: str, root, cwd):
    if _CODE_DELETE.search(code):
        a.flag("delete")
    if _CODE_EXEC.search(code) or (lang in ("perl", "ruby", "php") and "`" in code):
        a.dark()
    if _CODE_NET.search(code):
        a.flag("install")
    if _CODE_WRITE.search(code):
        a.readonly = False
        literals = re.findall(r"""['"]((?:/|~)[^'"\n]*)['"]""", code)
        if _CODE_HOME.search(code) or any(not _inside(p, cwd, root) for p in literals):
            a.flag("outside")


def _xargs(a: Assessment, args, root, cwd, depth):
    takes = {"-I", "-L", "-n", "-P", "-s", "-d", "-E", "-a", "-J", "-R", "-S", "--arg-file",
             "--delimiter", "--max-args", "--max-procs", "--max-lines", "--replace", "--eof",
             "--max-chars", "--process-slot-var"}
    rest, repl = list(args), "{}"
    while rest and rest[0].startswith("-"):
        if rest[0] in takes:
            if rest[0] in ("-I", "--replace", "-J") and len(rest) > 1:
                repl = rest[1]
            rest = rest[2:]
        else:
            rest = rest[1:]
    if not rest:
        return                              # runs echo
    _nested(a, rest, root, cwd, depth)
    prog = os.path.basename(rest[0])
    plain = [x for x in rest[1:] if not x.startswith("-")]
    inline = any(x.startswith("-") and "c" in x[1:] for x in rest[1:])
    # the arguments come from the input: a script name or a subcommand from there is unknown
    if rest[0] == repl or prog in _WRAPPERS or prog in _SUDO or \
            (prog in _SHELLS and not inline) or \
            ((prog in _INTERPRETERS or prog.startswith("python")) and not inline and
             not any(_code_flag(prog, x) for x in rest[1:])) or \
            (prog in _MULTI and (not plain or plain[0] == repl)):
        a.dark()


def _find(a: Assessment, args, root, cwd, depth):
    i = 0
    while i < len(args):
        w = args[i]
        if w in ("-exec", "-execdir", "-ok", "-okdir"):
            cmd = []
            j = i + 1
            while j < len(args) and args[j] not in (";", "+"):
                cmd.append(args[j])
                j += 1
            if cmd and "{}" in cmd[0]:
                a.dark()
            elif cmd:
                _nested(a, cmd, root, cwd, depth)
            a.readonly = False
            i = j + 1
            continue
        if w in ("-fprint", "-fprint0", "-fprintf", "-fls") and i + 1 < len(args):
            if not _inside(args[i + 1], cwd, root):
                a.flag("outside")
        i += 1
    if "-delete" in args:
        a.flag("delete")


def _write_paths(a: Assessment, prog, args, root, cwd):
    """Flag writes outside the project, and options that run other programs."""
    paths = []
    if prog in _WRITE_ALL_ARGS:
        paths = _plain(prog, args)
        if prog == "tar":
            paths += _option(args, {"-C", "--directory"})
    elif prog in _WRITE_LAST_ARG:
        plain = _plain(prog, args)
        target = _option(args, {"-t", "--target-directory"})
        paths = target or plain[-1:]
        if prog == "ln":                     # a link to a place outside opens it for writing
            paths += plain if target else plain[:-1]
    elif prog == "sed":
        script = " ".join(_option(args, {"-e", "--expression"}) or
                          [x for x in args if not x.startswith("-")][:1])
        if any(x.startswith("-i") or x == "--in-place" for x in args):
            paths = [x for x in args if _pathlike(x)]
        if re.search(r"(^|[;{}\n])\s*[\d$,]*e(\s|$|;)|s(.).*\3.*\3[gpIiMm0-9]*e", script):
            a.dark()
        paths += re.findall(r"(?:^|[;}\n]|/[gpIiMm0-9]*)\s*w\s+(\S+)", script)
    elif prog in ("awk", "gawk", "nawk", "mawk"):
        rest, program = list(args), ""
        while rest:
            if rest[0] in ("-F", "-v", "-f"):
                if rest[0] == "-f":
                    break
                rest = rest[2:]
            elif rest[0].startswith("-"):
                rest = rest[1:]
            else:
                program = rest[0]
                break
        if re.search(r"system\s*\(|(?<!\|)\|(?!\|)", program):
            a.dark()
        paths += re.findall(r""">>?\s*"([^"]+)\"""", program)
    elif prog == "dd":
        paths = [x[3:] for x in args if x.startswith("of=")]
    elif prog in ("curl", "wget"):
        paths = [p for p in _option(args, {"-o", "--output", "--output-document", "-O", "-P",
                                           "--directory-prefix"}) if p != "-"]
    if prog == "tar" and any(x.startswith(("--to-command", "--use-compress-program", "-I",
                                           "--checkpoint-action", "--info-script",
                                           "--new-volume-script", "-F")) for x in args):
        a.dark()
    if prog == "zip" and any(x in ("-TT", "--unzip-command") or x.startswith("--unzip-command")
                             for x in args):
        a.dark()
    if prog == "rsync" and _option(args, {"-e", "--rsh", "--rsync-path"}):
        a.dark()
    if prog == "scp" and _option(args, {"-S"}):
        a.dark()
    if prog == "sort" and any(x.startswith("--compress-program") for x in args):
        a.dark()
    for p in paths:
        if p and not _inside(p, cwd, root):
            a.flag("outside")


# ---------------------------------------------------------------------- git

def _git_parse(words):
    """(subcommand, args, global options [(name, value)])."""
    i, opts = 1, []
    while i < len(words) and words[i].startswith("-"):
        w = words[i]
        if w in _GIT_VALUE_GLOBAL and i + 1 < len(words):
            opts.append((w, words[i + 1]))
            i += 2
            continue
        name, _, val = w.partition("=")
        opts.append((name, val or None))
        i += 1
    return (words[i] if i < len(words) else None), words[i + 1:], opts


def _safe_key(key: str) -> bool:
    return key.lower().startswith(_GIT_SAFE_KEYS)


def _git(a: Assessment, words, root, cwd, depth):
    sub, args, opts = _git_parse(words)
    git_cwd = cwd
    for name, val in opts:
        if name == "-c" and not _safe_key((val or "").split("=", 1)[0]):
            a.dark()
        if name in ("--config-env", "--exec-path") and val:
            a.dark()
        if name == "-C" and val:
            git_cwd = _resolve(val, git_cwd, root) if git_cwd or os.path.isabs(val) else None
    other_repo = any(n in ("--git-dir", "--work-tree") for n, _ in opts)
    if any(x.startswith(("--upload-pack", "--receive-pack")) for x in args) or \
            (sub in ("push", "archive") and any(x.startswith("--exec") for x in args)) or \
            (sub == "clone" and ("-u" in args or any(x.startswith("--template") for x in args))):
        a.dark()
    if sub == "clone":
        for val in _option(args, {"-c", "--config"}):
            if not _safe_key(val.split("=", 1)[0]):
                a.dark()
    if sub == "config":
        _git_config(a, args)
    if sub == "submodule" and args[:1] == ["foreach"]:
        _nested_text(a, " ".join(x for x in args[1:] if not x.startswith("--")), root, cwd, depth)
    if sub == "bisect" and args[:1] == ["run"]:
        _nested(a, args[1:], root, cwd, depth)
    if sub == "rebase":
        for code in _option(args, {"-x", "--exec"}):
            _nested_text(a, code, root, cwd, depth)
    if sub in ("difftool", "mergetool") and _option(args, {"-x", "--extcmd"}):
        a.dark()
    if sub == "grep" and any(x.startswith(("-O", "--open-files-in-pager")) for x in args):
        a.readonly = False
        if any((len(x) > 2 and x.startswith("-O")) or x.startswith("--open-files-in-pager=")
               for x in args):
            a.dark()
    if sub:
        _git_guards(a, sub, args, git_cwd)
        if (git_cwd != cwd or other_repo) and not _git_readonly(sub, args):
            if git_cwd is None or other_repo or not _inside(git_cwd, None, root):
                a.flag("outside")


def _git_config(a: Assessment, args):
    flags = set(x for x in args if x.startswith("-"))
    plain = [x for x in args if not x.startswith("-")]
    reading = flags & {"--get", "--get-all", "--get-regexp", "--list", "-l", "--show-origin",
                       "--name-only", "--get-urlmatch", "--get-color", "--get-colorbool"}
    if reading or not plain or plain[:1] in (["get"], ["list"]):
        return
    if plain[0] in ("set", "unset"):
        plain = plain[1:]
    if len(plain) >= 2 or flags & {"--add", "--replace-all", "--unset", "--unset-all",
                                   "--rename-section", "--remove-section", "-e", "--edit"}:
        if not plain or not _safe_key(plain[0]) or flags & {"-e", "--edit"}:
            a.dark()
        if flags & {"--global", "--system", "--file", "-f"}:
            a.flag("outside")


def _git_guards(a: Assessment, sub, args, cwd):
    flags = set(args)
    plain = [x for x in args if not x.startswith("-")]
    if sub == "rm" and "--cached" not in flags:
        a.flag("delete")
    if sub == "clean":
        a.flag("delete")
        a.flag("discard")
    if sub == "reset":
        if flags & {"--hard", "--merge", "--keep"}:
            a.flag("discard")
        elif len(plain) == 1 and "--" not in flags and not _exists(plain[0], cwd) and \
                re.fullmatch(r"(HEAD|@|ORIG_HEAD)([~^]\d*)+|[0-9a-f]{7,40}|.*@\{.*\}", plain[0]):
            a.flag("discard")           # moves the branch back: commits drop out of history
    if sub == "checkout":
        paths, skip = [], False
        for x in args:
            if skip:
                skip = False
                continue
            if x in ("-b", "-B", "--orphan"):
                skip = True
                continue
            if not x.startswith("-"):
                paths.append(x)
        creating = bool(flags & {"-b", "--orphan"})
        if flags & {"-f", "--force", ".", "--", "-p", "--patch", "-B", "--overwrite-ignore",
                    "--pathspec-from-file"} or len(paths) >= 2 or \
                (len(paths) == 1 and not creating and _exists(paths[0], cwd)):
            a.flag("discard")
    if sub == "restore":
        staged_only = bool(flags & {"--staged", "-S"}) and not flags & {"--worktree", "-W"}
        if not staged_only:
            a.flag("discard")
    if sub == "switch" and flags & {"-f", "--force", "--discard-changes", "-C", "--force-create"}:
        a.flag("discard")
    if sub == "stash" and args[:1] and args[0] in ("drop", "clear"):
        a.flag("discard")
    if sub == "branch" and flags & {"-d", "-D", "--delete", "-f", "--force", "-M", "-C"}:
        a.flag("discard")
    if sub == "tag" and flags & {"-d", "--delete", "-f", "--force"}:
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
        return bool(set(args) & {"--get", "--get-all", "--list", "-l", "--get-regexp"}) or \
            plain[:1] in (["get"], ["list"])
    if sub == "worktree":
        return plain[:1] == ["list"]
    return False


# ---------------------------------------------------------------------- read-only

def _readonly_segment(prog, words, qualified=False) -> bool:
    if qualified and not words[0].startswith(_SYSTEM_BIN):
        return False                      # ./ls or scripts/cat can be anything
    args = words[1:]
    if len(args) == 1 and args[0] in ("--version", "-V", "-v", "version", "--help", "-h"):
        return True
    if prog == "command" and args[:1] in (["-v"], ["-V"]):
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
        return not any(x == "-o" or x.startswith(("--output", "--compress-program")) for x in args)
    if prog == "uniq":
        return len(plain) <= 1
    if prog == "rg":
        return not any(x.startswith("--pre") for x in args)
    if prog in ("ag", "ack"):
        return not any(x.startswith("--pager") for x in args)
    if prog == "file":
        return "-C" not in flags
    if prog == "hostname":
        return not plain
    if prog == "env":
        return not plain and not any(x.startswith(("-S", "--split-string")) for x in args)
    if prog == "date":
        return "-s" not in flags and not any(x.startswith("--set") for x in args)
    if prog == "sysctl":
        return "-w" not in flags and not any("=" in x for x in plain)
    if prog == "git":
        sub, gargs, opts = _git_parse(words)
        if any(name not in _GIT_SAFE_GLOBAL for name, _ in opts):
            return False
        return sub is not None and _git_readonly(sub, gargs)
    return True


def _prefix(words) -> str | None:
    """The part of a command that "Always allow" remembers, e.g. 'npm test'.
    None when allowing it would allow anything: inline code (python -c, bash -c), code on
    standard input, xargs, eval, ..."""
    prog = words[0]
    base = os.path.basename(prog)
    args = words[1:]
    if base in _NO_PREFIX or _dynamic(prog):
        return None
    if base in _SHELLS:
        for w in args:
            if w == "-" or w == "--command" or (w.startswith("-") and not w.startswith("--")
                                                 and re.search("[cs]", w[1:])):
                return None
            if not w.startswith(("-", "+")):
                return f"{prog} {w}"
        return None                       # reads its code from standard input
    if base in _INTERPRETERS or base.startswith(("python", "pypy")):
        lang = "python" if base.startswith(("python", "pypy")) else base
        for i, w in enumerate(args):
            if w == "-" or _code_flag(lang, w):
                return None
            if lang == "python" and w == "-m" and i + 1 < len(args):
                return f"{prog} -m {args[i + 1]}"
            if not w.startswith("-"):
                return f"{prog} {w}"
        return None
    if base in ("find", "fd") and set(args) & {"-exec", "-execdir", "-ok", "-okdir", "-x",
                                                "--exec", "-X", "--exec-batch", "-delete"}:
        return None
    if base == "git" and args[:1] and args[0].startswith("-"):
        return None
    rest = [x for x in args if not x.startswith("-")]
    if base in _MULTI and rest:
        if (base, rest[0]) in _RUNNERS and len(rest) > 1:
            return f"{prog} {rest[0]} {rest[1]}"
        return f"{prog} {rest[0]}"
    return prog


# ---------------------------------------------------------------------- decisions

def _matches(prefix_rule: str, words) -> bool:
    rule = prefix_rule.split()
    return bool(rule) and words[:len(rule)] == rule


def decide(tool: str, args: dict, mode: str, cfg: dict, allowed, workspace) -> dict:
    """Returns {"decision": "allow"|"ask", "reasons": [guard labels], "allow_key": str|None,
    "allow_label": str|None, "sandbox": "read"|"write"|None}. allow_key is what "Always
    allow" stores for this chat; sandbox is how a command runs when it is allowed here."""
    allowed = set(allowed or [])
    none = {"reasons": [], "allow_key": None, "allow_label": None, "sandbox": None}
    if tool in READ_TOOLS:
        return {**none, "decision": "allow"}
    if tool in EDIT_TOOLS:
        ok = mode in ("edits", "all") or "edits" in allowed or tool in allowed
        return {**none, "decision": "allow" if ok else "ask", "allow_key": "edits",
                "allow_label": "Allow all edits in this chat"}
    if tool != "run_command":
        return {**none, "decision": "ask"}

    command = (args or {}).get("command") or ""
    a = assess(command, workspace)
    active = set(cfg.get("always_ask") or [])
    reasons = [GUARDS[g] for g in GUARDS if g in a.guards and g in active]
    if a.opaque and active:
        reasons.append(UNCHECKED)
    prefixes = list(dict.fromkeys(a.prefixes))
    key = f"cmd:{prefixes[0]}" if len(prefixes) == 1 and prefixes[0] else None
    label = f"Always allow `{prefixes[0]}`" if key else None
    if reasons:
        return {**none, "decision": "ask", "reasons": reasons}
    auto_ro = cfg.get("auto_allow_readonly", True)
    if a.readonly and auto_ro:
        return {**none, "decision": "allow", "sandbox": "read"}
    allow = {"decision": "allow", "reasons": [], "allow_key": key, "allow_label": label,
             "sandbox": "write"}
    if mode == "all" or "run_command" in allowed:
        return allow
    rules = [r for r in list(cfg.get("allowed_commands") or []) +
             [x[4:] for x in allowed if x.startswith("cmd:")] if r]
    if rules and a.segments and not a.complex and not a.opaque and all(
            any(_matches(r, w) for r in rules) or (auto_ro and ro) for w, ro in a.segments):
        return allow
    return {**none, "decision": "ask", "allow_key": key, "allow_label": label}
