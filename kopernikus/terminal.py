"""Shells for the web app's terminal panel.

Each terminal is the user's login shell (or the one set in Settings) in a pseudo-terminal,
started in the project folder. These are the user's own shells: what runs in them is
typed by the user, so they are not sandboxed like the agent's commands.

Output is kept per terminal (the last megabyte), so a page that reloads picks up where it
was. One event stream carries the output of all terminals, so a page holds a single
connection however many terminals are open (browsers allow only six per server).
"""
import base64
import errno
import fcntl
import os
import pwd
import select
import shutil
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
import uuid

from . import __version__

MAX_TERMINALS = 8
KEEP = 1 << 20          # bytes of output kept per terminal
CHUNK = 256 << 10       # at most this much output per event
GONE_AFTER = 120        # seconds an ended terminal stays listed, for its last output
# The child runs this before the shell: it makes the pseudo-terminal its controlling
# terminal (macOS needs that done explicitly) without forking this threaded process.
WRAP = ("import fcntl, os, sys, termios\n"
        "fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
        "os.execv(sys.argv[1], sys.argv[2:])\n")

changed = threading.Condition()     # notified on output, exits, new and closed terminals
_terms: dict = {}
_serial = [0]


def default_shell() -> str:
    for cand in (os.environ.get("SHELL"), _passwd_shell(), "/bin/zsh", "/bin/bash", "/bin/sh"):
        if cand and os.path.isabs(cand) and os.access(cand, os.X_OK):
            return cand
    return "/bin/sh"


def _passwd_shell():
    try:
        return pwd.getpwuid(os.getuid()).pw_shell
    except (KeyError, OSError):
        return None


def resolve_shell(name: str | None) -> str:
    """The shell to start: a path or a program name from Settings, or the login shell."""
    name = (name or "").strip()
    if not name:
        return default_shell()
    path = os.path.expanduser(name) if os.path.isabs(os.path.expanduser(name)) else shutil.which(name)
    if not path or not os.path.isfile(path) or not os.access(path, os.X_OK):
        raise ValueError(f"No such shell: {name}")
    return path


def _env() -> dict:
    env = dict(os.environ)
    env.update(TERM="xterm-256color", COLORTERM="truecolor", TERM_PROGRAM="Kopernikus",
               TERM_PROGRAM_VERSION=__version__)
    if not (env.get("LANG") or env.get("LC_ALL") or env.get("LC_CTYPE")):
        env["LANG"] = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"
    for k in ("COLUMNS", "LINES"):
        env.pop(k, None)
    return env


def _winsize(fd: int, cols: int, rows: int):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _clamp(cols, rows) -> tuple:
    try:
        cols, rows = int(cols), int(rows)
    except (TypeError, ValueError):
        cols, rows = 80, 24
    return max(10, min(cols, 500)), max(3, min(rows, 300))


class Terminal:
    def __init__(self, cwd: str, shell: str, cols: int = 80, rows: int = 24):
        self.id = uuid.uuid4().hex[:12]
        _serial[0] += 1
        self.number = _serial[0]
        self.cwd, self.shell = cwd, shell
        self.name = os.path.basename(shell)
        self.cols, self.rows = _clamp(cols, rows)
        self.buf = bytearray()
        self.start = 0          # offset of buf[0] in everything the shell wrote
        self.code = None        # exit code once the shell has ended
        self.ended = None
        self.closing = 0.0      # when close() was called
        self.created = time.time()
        self._write_lock = threading.Lock()
        master, slave = os.openpty()
        try:
            _winsize(slave, self.cols, self.rows)
            self.proc = subprocess.Popen(
                [sys.executable, "-I", "-S", "-c", WRAP, shell, "-" + self.name],
                stdin=slave, stdout=slave, stderr=slave, cwd=cwd, env=_env(),
                start_new_session=True, close_fds=True)
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        os.set_blocking(master, False)
        self.fd = master
        threading.Thread(target=self._pump, name=f"terminal-{self.number}", daemon=True).start()

    @property
    def end(self) -> int:
        return self.start + len(self.buf)

    @property
    def alive(self) -> bool:
        return self.code is None

    def info(self) -> dict:
        return {"id": self.id, "number": self.number, "name": self.name, "cwd": self.cwd,
                "shell": self.shell, "alive": self.alive, "code": self.code,
                "cols": self.cols, "rows": self.rows, "created": self.created}

    def _pump(self):
        fd = self.fd
        quiet_since = None
        while True:
            try:
                ready, _, _ = select.select([fd], [], [], 0.25)
            except (OSError, ValueError):
                break
            if self.closing and (not ready or time.time() - self.closing > 3):
                break
            if not ready:
                # The shell ended but something it started still holds the terminal:
                # end it after a moment without output, as other terminals do.
                if self.proc.poll() is not None:
                    quiet_since = quiet_since or time.time()
                    if time.time() - quiet_since > 1.0:
                        break
                continue
            try:
                data = os.read(fd, 65536)
            except BlockingIOError:
                continue
            except OSError:         # EIO: every process on the terminal has ended
                break
            if not data:
                break
            with changed:
                self.buf += data
                if len(self.buf) > KEEP:
                    cut = len(self.buf) - KEEP
                    del self.buf[:cut]
                    self.start += cut
                changed.notify_all()
        try:
            code = self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self._signal(signal.SIGKILL)
            code = self.proc.wait()
        with self._write_lock:          # no write or resize is using the descriptor now
            with changed:
                self.code = code if code >= 0 else 128 - code      # killed by a signal: 128 + n
                self.ended = time.time()
                changed.notify_all()
            os.close(fd)

    def write(self, data: bytes):
        view = memoryview(data)
        deadline = time.time() + 5
        with self._write_lock:
            if not self.alive:
                raise ValueError("This terminal has ended")
            while view:
                try:
                    n = os.write(self.fd, view)
                    view = view[n:]
                except BlockingIOError:
                    if time.time() > deadline:
                        raise ValueError("The terminal does not take more input right now") from None
                    select.select([], [self.fd], [], 0.1)
                except OSError as e:
                    if e.errno in (errno.EIO, errno.EBADF):
                        raise ValueError("This terminal has ended") from None
                    raise

    def resize(self, cols, rows):
        self.cols, self.rows = _clamp(cols, rows)
        with self._write_lock:
            if self.alive:
                try:
                    _winsize(self.fd, self.cols, self.rows)     # the shell gets SIGWINCH
                except OSError:
                    pass

    def _signal(self, sig):
        """To the shell and to the program in the foreground (its own process group), and
        never to anything outside this terminal: right after the start the terminal has no
        foreground group yet and the system answers 0, which killpg reads as our own group."""
        own = os.getpgrp()
        groups = {self.proc.pid}           # the shell leads its own session and group
        with self._write_lock:
            if self.alive:
                try:
                    fg = os.tcgetpgrp(self.fd)
                    if fg > 1 and fg != own and os.getsid(fg) == self.proc.pid:
                        groups.add(fg)
                except OSError:
                    pass
        for pgid in groups:
            if pgid <= 1 or pgid == own:
                continue
            try:
                os.killpg(pgid, sig)
            except OSError:
                pass

    def close(self):
        """Hang up, as closing a terminal window does; kill what is left after 2 seconds."""
        self.closing = time.time()
        if not self.alive:
            return
        self._signal(signal.SIGHUP)

        def finish():
            if self.proc.poll() is None:
                self._signal(signal.SIGKILL)
        timer = threading.Timer(2.0, finish)
        timer.daemon = True
        timer.start()


# ---------------------------------------------------------------------- registry

def _prune():
    now = time.time()
    for tid in [t.id for t in _terms.values() if t.ended and now - t.ended > GONE_AFTER]:
        del _terms[tid]


def create(cwd: str, cols=80, rows=24, shell: str | None = None) -> dict:
    path = resolve_shell(shell)
    with changed:
        _prune()
        if len(_terms) >= MAX_TERMINALS:
            raise ValueError(f"{MAX_TERMINALS} terminals are open. Close one first.")
    t = Terminal(cwd, path, cols, rows)
    with changed:
        _terms[t.id] = t
        changed.notify_all()
    return t.info()


def get(tid: str) -> Terminal:
    t = _terms.get(tid)
    if t is None:
        raise KeyError(f"terminal {tid}")
    return t


def listing() -> list:
    with changed:
        _prune()
        return [t.info() for t in sorted(_terms.values(), key=lambda t: t.number)]


def close(tid: str):
    t = get(tid)
    t.close()
    with changed:
        _terms.pop(tid, None)
        changed.notify_all()


def close_all(wait: float = 2.0):
    """Hang up every terminal (the service stops). Its exit would cancel the timers in
    Terminal.close, so shells still running after `wait` seconds are killed here."""
    terms = list(_terms.values())
    for t in terms:
        t.close()
    end = time.time() + wait
    for t in terms:
        while t.alive and t.proc.poll() is None and time.time() < end:
            time.sleep(0.05)
        if t.alive and t.proc.poll() is None:
            t._signal(signal.SIGKILL)
    with changed:
        _terms.clear()
        changed.notify_all()


def events(pos: dict, seen: dict, timeout: float) -> list:
    """Output since `pos` ({terminal id: offset}, updated) and what changed since `seen`
    (the listing the stream sent last, updated). Waits up to `timeout` for something."""
    deadline = time.time() + timeout
    with changed:
        while True:
            out = []
            now = {t.id: (t.alive, t.code) for t in _terms.values()}
            if now != seen.get("state"):
                seen["state"] = now
                out.append({"type": "terms", "terms": [t.info() for t in
                                                       sorted(_terms.values(), key=lambda t: t.number)]})
            for t in _terms.values():
                at = pos.get(t.id)
                if at is None or at < t.start:
                    at = t.start
                if at > t.end:          # an offset from a server that has since restarted
                    at = t.start
                if t.end > at:
                    data = bytes(t.buf[at - t.start: at - t.start + CHUNK])
                    out.append({"type": "output", "id": t.id, "at": at,
                                "data": base64.b64encode(data).decode("ascii")})
                    at += len(data)
                pos[t.id] = at
            for tid in [k for k in pos if k not in _terms]:
                del pos[tid]
            if out:
                return out
            left = deadline - time.time()
            if left <= 0:
                return []
            changed.wait(left)
