"""The web app's editor, terminal and LaTeX: saving files, raw files, shells, compiling."""
import base64
import http.client
import json
import os
import stat
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from kopernikus import agent as agent_mod
from kopernikus import config, explorer, latex, server, terminal
from kopernikus.agents import AgentStore

from tests.test_features import FakeEngine


class FileEditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = str(Path(self.tmp.name).resolve())
        (Path(self.root) / "notes.md").write_text("# Notes\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_read_gives_a_version_and_editable_text(self):
        f = explorer.read_file(self.root, "notes.md")
        self.assertEqual((f["kind"], f["content"], f["editable"], f["eol"]), ("text", "# Notes\n", True, "lf"))
        self.assertEqual(f["version"], explorer.file_meta(self.root, "notes.md")["version"])

    def test_save_with_the_version_it_read(self):
        v = explorer.read_file(self.root, "notes.md")["version"]
        r = explorer.write_file(self.root, "notes.md", "# Notes\n\nmore\n", v)
        self.assertEqual((Path(self.root) / "notes.md").read_text(), "# Notes\n\nmore\n")
        self.assertNotEqual(r["version"], v)
        self.assertEqual(r["version"], explorer.file_meta(self.root, "notes.md")["version"])
        self.assertEqual([p.name for p in Path(self.root).iterdir()], ["notes.md"])     # no temp file left

    def test_a_change_on_disk_is_a_conflict(self):
        v = explorer.read_file(self.root, "notes.md")["version"]
        (Path(self.root) / "notes.md").write_text("# Changed by the agent, longer\n")
        with self.assertRaises(explorer.Conflict) as cm:
            explorer.write_file(self.root, "notes.md", "mine\n", v)
        self.assertEqual(cm.exception.version, explorer.file_meta(self.root, "notes.md")["version"])
        self.assertEqual((Path(self.root) / "notes.md").read_text(), "# Changed by the agent, longer\n")
        explorer.write_file(self.root, "notes.md", "mine\n", v, force=True)
        self.assertEqual((Path(self.root) / "notes.md").read_text(), "mine\n")

    def test_a_deleted_file_is_a_conflict_until_forced(self):
        v = explorer.read_file(self.root, "notes.md")["version"]
        (Path(self.root) / "notes.md").unlink()
        with self.assertRaises(explorer.Conflict) as cm:
            explorer.write_file(self.root, "notes.md", "back\n", v)
        self.assertIsNone(cm.exception.version)
        explorer.write_file(self.root, "notes.md", "back\n", v, force=True)
        self.assertEqual((Path(self.root) / "notes.md").read_text(), "back\n")

    def test_keeps_windows_line_ends_and_the_file_mode(self):
        p = Path(self.root) / "run.sh"
        p.write_bytes(b"echo a\r\necho b\r\n")
        p.chmod(0o755)
        f = explorer.read_file(self.root, "run.sh")
        self.assertEqual(f["eol"], "crlf")
        explorer.write_file(self.root, "run.sh", "echo a\necho b\necho c\n", f["version"], eol="crlf")
        self.assertEqual(p.read_bytes(), b"echo a\r\necho b\r\necho c\r\n")
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o755)

    def test_new_files_and_folders_on_the_way(self):
        explorer.write_file(self.root, "doc/new.tex", "x\n")
        self.assertEqual((Path(self.root) / "doc" / "new.tex").read_text(), "x\n")

    def test_never_outside_the_project_or_into_git(self):
        for bad in ("../evil.txt", "/etc/hosts", ".git/config", "a/../../x"):
            with self.assertRaises(ValueError, msg=bad):
                explorer.write_file(self.root, bad, "x")
        link = Path(self.root) / "out"
        link.symlink_to(tempfile.gettempdir())
        with self.assertRaises(ValueError):
            explorer.write_file(self.root, "out/escape.txt", "x")

    def test_git_folders_in_any_spelling_or_through_a_link(self):
        # git would run a command written into .git/config (core.fsmonitor), on the next status
        (Path(self.root) / ".git").mkdir(exist_ok=True)
        (Path(self.root) / "gitlink").symlink_to(Path(self.root) / ".git")
        (Path(self.root) / "sub").mkdir()
        (Path(self.root) / "sub" / ".Git").mkdir()        # a nested repository's folder
        for bad in (".GIT/config", ".Git/hooks/pre-commit", "gitlink/config", "sub/.Git/config"):
            with self.assertRaises(ValueError, msg=bad):
                explorer.write_file(self.root, bad, "x")
            with self.assertRaises(ValueError, msg=bad):
                explorer.create(self.root, bad, False)
        self.assertFalse((Path(self.root) / ".git" / "config").exists())
        explorer.write_file(self.root, "gitignore-notes.md", "fine\n")   # names that only look alike

    def test_not_utf8_or_cut_text_is_read_only(self):
        (Path(self.root) / "latin1.txt").write_bytes("caf\xe9\n".encode("latin-1"))
        self.assertFalse(explorer.read_file(self.root, "latin1.txt")["editable"])
        (Path(self.root) / "big.txt").write_text("x" * (explorer.MAX_PREVIEW + 10))
        f = explorer.read_file(self.root, "big.txt")
        self.assertTrue(f["truncated"])
        self.assertFalse(f["editable"])

    def test_kinds_and_raw_files(self):
        (Path(self.root) / "paper.pdf").write_bytes(b"%PDF-1.4\n%\xe2\xe3\n")
        (Path(self.root) / "fig.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (Path(self.root) / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
        (Path(self.root) / "page.html").write_text("<script>alert(1)</script>")
        self.assertEqual(explorer.read_file(self.root, "paper.pdf")["kind"], "pdf")
        self.assertEqual(explorer.read_file(self.root, "fig.png")["kind"], "image")
        self.assertEqual(explorer.read_file(self.root, "logo.svg")["kind"], "text")     # edited, with a picture beside
        self.assertEqual(explorer.raw_file(self.root, "paper.pdf")[1], "application/pdf")
        self.assertEqual(explorer.raw_file(self.root, "logo.svg")[1], "image/svg+xml")
        for bad in ("page.html", "notes.md", "../x.pdf"):
            with self.assertRaises(ValueError, msg=bad):
                explorer.raw_file(self.root, bad)
        self.assertEqual(explorer.file_meta(self.root, "gone.txt"), {"path": "gone.txt", "exists": False})


class LatexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.bin = self.root / "_bin"
        self.bin.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def fake(self, name, body):
        """A stand-in TeX program, so these tests need no TeX on the computer."""
        p = self.bin / name
        p.write_text(f"#!{sys.executable}\nimport sys, pathlib\n" + textwrap.dedent(body))
        p.chmod(0o755)
        return str(p)

    def test_magic_comments_and_engine_choice(self):
        self.assertEqual(latex.magic("% !TEX program = xelatex\n% !TeX root = ../main.tex\n\\begin{document}"),
                         {"program": "xelatex", "root": "../main.tex"})
        self.assertEqual(latex._program("\\usepackage{fontspec}"), "xelatex")
        self.assertEqual(latex._program("% !TEX program = lualatex\n"), "lualatex")
        self.assertEqual(latex._program("\\documentclass{article}"), "pdflatex")
        found = {"latexmk": "/x/latexmk", "tectonic": "/x/tectonic", "pdflatex": "/x/pdflatex"}
        engine, argv = latex.command(found, "xelatex", "a.tex")
        self.assertEqual((engine, argv[:2], argv[-1]), ("latexmk", ["/x/latexmk", "-norc"], "a.tex"))
        self.assertIn("-pdfxe", argv)                     # a project's latexmkrc (Perl) is never read
        self.assertEqual(latex.command({"pdflatex": "/x/p"}, "pdflatex", "-shell-escape.tex")[1][-1],
                         "./-shell-escape.tex")           # a file name, not an option
        self.assertEqual(latex.command({"tectonic": "/x/t"}, "pdflatex", "a.tex"), ("tectonic", ["/x/t", "--untrusted", "--keep-logs", "a.tex"]))
        engine, argv = latex.command({"pdflatex": "/x/p"}, "pdflatex", "a.tex")
        self.assertIn("-no-shell-escape", argv)
        with self.assertRaises(LookupError):
            latex.command({}, "pdflatex", "a.tex")

    def test_error_messages_with_their_lines(self):
        out = "./main.tex:12: Undefined control sequence.\n./ch/intro.tex:3: Missing $ inserted.\n"
        self.assertEqual(latex.parse_errors(out, "", "main.tex"), [
            {"file": "main.tex", "line": 12, "message": "Undefined control sequence."},
            {"file": "ch/intro.tex", "line": 3, "message": "Missing $ inserted."}])
        log = "(./main.tex\n! Missing } inserted.\n<inserted text>\n}\nl.7 \\end{document}\n"
        self.assertEqual(latex.parse_errors("", log, "main.tex"), [{"file": "main.tex", "line": 7, "message": "Missing } inserted."}])
        tectonic = "error: bad.tex:3: Undefined control sequence\nerror: the XeTeX engine had an unrecoverable error\n"
        self.assertEqual(latex.parse_errors(tectonic, "", "bad.tex"), [{"file": "bad.tex", "line": 3, "message": "Undefined control sequence"}])

    def test_the_main_file_of_a_chapter(self):
        (self.root / "book.tex").write_text("\\documentclass{book}\\begin{document}\\include{chapters/intro}\\end{document}")
        (self.root / "chapters").mkdir()
        intro = self.root / "chapters" / "intro.tex"
        intro.write_text("Some text.")
        self.assertEqual(latex._main_file(self.root, intro, intro.read_text()), self.root / "book.tex")
        named = self.root / "chapters" / "two.tex"
        named.write_text("% !TEX root = ../book.tex\nMore.")
        self.assertEqual(latex._main_file(self.root, named, named.read_text()), self.root / "book.tex")
        lost = self.root / "lost.tex"
        lost.write_text("No class here.")
        with self.assertRaises(ValueError):
            latex._main_file(self.root, lost, lost.read_text())
        out = self.root / "esc.tex"
        out.write_text("% !TEX root = ../../elsewhere.tex\n")
        with self.assertRaises(ValueError):
            latex._main_file(self.root, out, out.read_text())

    def test_compile_with_a_working_engine(self):
        (self.root / "paper.tex").write_text("\\documentclass{article}\\begin{document}Hi\\end{document}")
        prog = self.fake("pdflatex", """
            name = sys.argv[-1]
            stem = pathlib.Path(name).stem
            pathlib.Path(stem + ".pdf").write_bytes(b"%PDF-1.4 fake")
            pathlib.Path(stem + ".log").write_text("This is a fake TeX.\\n")
            print("Output written on", stem + ".pdf")
        """)
        with mock.patch.object(latex, "engines", return_value={"pdflatex": prog}):
            r = latex.compile(str(self.root), "paper.tex")
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["engine"], r["pdf"], r["main"], r["errors"]), ("pdflatex", "paper.pdf", "paper.tex", []))

    def test_compile_errors_and_the_old_pdf(self):
        (self.root / "paper.tex").write_text("\\documentclass{article}\\begin{document}\\oops\\end{document}")
        (self.root / "paper.pdf").write_bytes(b"%PDF old")
        old = time.time() - 600
        os.utime(self.root / "paper.pdf", (old, old))
        prog = self.fake("pdflatex", """
            pathlib.Path("paper.log").write_text("! Undefined control sequence.\\nl.1 ...\\\\oops\\n")
            print("./paper.tex:1: Undefined control sequence.")
            sys.exit(1)
        """)
        with mock.patch.object(latex, "engines", return_value={"pdflatex": prog}):
            r = latex.compile(str(self.root), "paper.tex")
        self.assertFalse(r["ok"])
        self.assertEqual(r["errors"], [{"file": "paper.tex", "line": 1, "message": "Undefined control sequence."}])
        self.assertEqual((r["pdf"], r["fresh"]), ("paper.pdf", False))

    def test_no_latex_on_this_computer(self):
        (self.root / "paper.tex").write_text("\\documentclass{article}")
        with mock.patch.object(latex, "engines", return_value={}):
            r = latex.compile(str(self.root), "paper.tex")
        self.assertTrue(r["missing"])
        self.assertIn("Tectonic", r["hint"])

    def test_a_stuck_engine_is_stopped(self):
        (self.root / "paper.tex").write_text("\\documentclass{article}")
        prog = self.fake("pdflatex", "import time\ntime.sleep(60)\n")
        with mock.patch.object(latex, "engines", return_value={"pdflatex": prog}), mock.patch.object(latex, "TIMEOUT", 1):
            t = time.time()
            r = latex.compile(str(self.root), "paper.tex")
        self.assertLess(time.time() - t, 10)
        self.assertFalse(r["ok"])
        self.assertIn("Stopped after 1 seconds", r["errors"][0]["message"])

    def test_only_tex_files_inside_the_project(self):
        (self.root / "notes.md").write_text("x")
        for bad in ("notes.md", "../x.tex"):
            with self.assertRaises(ValueError, msg=bad):
                latex.compile(str(self.root), bad)


def _drain(pos, seen, secs, want=None):
    """Output of the terminals for a while (or until `want` shows up)."""
    out = {}
    end = time.time() + secs
    while time.time() < end:
        for ev in terminal.events(pos, seen, 0.2):
            if ev["type"] == "output":
                out[ev["id"]] = out.get(ev["id"], b"") + base64.b64decode(ev["data"])
        if want and any(want in v for v in out.values()):
            break
    return out


class TerminalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = str(Path(self.tmp.name).resolve())

    def tearDown(self):
        terminal.close_all()
        self.tmp.cleanup()

    def test_a_shell_in_the_project_folder(self):
        info = terminal.create(self.dir, 77, 19, "/bin/sh")
        self.assertTrue(info["alive"])
        t = terminal.get(info["id"])
        pos, seen = {}, {}
        t.write(b"printf 'cwd=%s\\n' \"$PWD\"; stty size; echo TERM=$TERM\n")
        out = _drain(pos, seen, 5, b"TERM=xterm")[info["id"]].decode()
        self.assertIn("cwd=" + self.dir, out)
        self.assertIn("19 77", out)
        self.assertIn("TERM=xterm-256color", out)
        t.resize(101, 33)
        t.write(b"stty size\n")
        self.assertIn(b"33 101", _drain(pos, seen, 5, b"33 101")[info["id"]])

    def test_output_resumes_from_an_offset(self):
        info = terminal.create(self.dir, 80, 24, "/bin/sh")
        t = terminal.get(info["id"])
        t.write(b"echo first-part\n")
        pos, seen = {}, {}
        _drain(pos, seen, 5, b"first-part")
        at = pos[info["id"]]
        t.write(b"echo second-part\n")
        again = {info["id"]: at}
        out = _drain(again, {}, 5, b"second-part")[info["id"]]
        self.assertIn(b"second-part", out)
        self.assertNotIn(b"first-part", out)          # nothing from before the offset again

    def test_exit_and_close(self):
        info = terminal.create(self.dir, 80, 24, "/bin/sh")
        t = terminal.get(info["id"])
        t.write(b"exit 3\n")
        for _ in range(50):
            if not t.alive:
                break
            time.sleep(0.1)
        self.assertEqual(t.code, 3)
        listed = {x["id"]: x for x in terminal.listing()}
        self.assertFalse(listed[info["id"]]["alive"])
        with self.assertRaises(ValueError):
            t.write(b"echo too late\n")
        terminal.close(info["id"])
        self.assertNotIn(info["id"], {x["id"] for x in terminal.listing()})

    def test_closing_ends_what_runs_in_it(self):
        info = terminal.create(self.dir, 80, 24, "/bin/sh")
        t = terminal.get(info["id"])
        t.write(b"sleep 300\n")
        time.sleep(0.4)
        terminal.close(info["id"])
        for _ in range(60):
            if not t.alive:
                break
            time.sleep(0.1)
        self.assertFalse(t.alive)

    def test_closing_at_once_never_hits_kopernikus(self):
        """Closed before the shell has the terminal: the system names process group 0 then,
        which must never be signalled (it would hang up Kopernikus itself)."""
        import subprocess
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); from kopernikus import terminal as T\n"
                "for _ in range(3):\n"
                "    i = T.create(sys.argv[2], 80, 24, '/bin/sh'); T.close(i['id'])\n"
                "time.sleep(2.6); print('still here')\n")
        r = subprocess.run([sys.executable, "-c", code, str(Path(__file__).resolve().parents[1]), self.dir],
                           capture_output=True, text=True, timeout=30, start_new_session=True)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "still here"), r.stderr)

    def test_limits_and_shells(self):
        with self.assertRaises(ValueError):
            terminal.resolve_shell("no-such-shell-here")
        self.assertTrue(os.path.isabs(terminal.resolve_shell("")))
        with mock.patch.object(terminal, "MAX_TERMINALS", 2):
            terminal.create(self.dir, 80, 24, "/bin/sh")
            terminal.create(self.dir, 80, 24, "/bin/sh")
            with self.assertRaises(ValueError):
                terminal.create(self.dir, 80, 24, "/bin/sh")


class WorkspaceRouteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self._old = (config.HOME, config.SESSIONS_DIR, config.ATTACH_DIR, config.CONFIG_FILE)
        config.HOME, config.SESSIONS_DIR, config.ATTACH_DIR = base / "home", base / "home" / "sessions", base / "home" / "att"
        config.CONFIG_FILE = base / "home" / "config.json"      # never the real settings
        self.proj = base / "proj"
        self.proj.mkdir()
        (self.proj / "a.md").write_text("hello\n")
        (self.proj / "paper.pdf").write_bytes(b"%PDF-1.4 tiny")
        (self.proj / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'><script>x()</script></svg>")
        engine = FakeEngine([])
        engine.status = lambda: {"state": "ready"}
        cfg = dict(config.DEFAULTS, notify=False, auto_title=False, terminal_shell="/bin/sh")

        class Srv(server.Server):
            def __init__(self):
                self.cfg = cfg
                self.token = config.token()
                self.engine = engine
                self.downloads = server.models.Downloads()
                self.hub = agent_mod.Hub(engine, cfg, AgentStore(base / "agents.json"))
                server.ThreadingHTTPServer.__init__(self, ("127.0.0.1", 0), server.Handler)

        self.srv = Srv()
        self.srv.hub.create(str(self.proj))
        self.port = self.srv.server_port
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        config.HOME, config.SESSIONS_DIR, config.ATTACH_DIR, config.CONFIG_FILE = self._old
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.port}", **(headers or {})}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r, raw

    def q(self, path):
        from urllib.parse import quote
        return f"root={quote(str(self.proj))}&path={quote(path)}"

    def test_save_and_conflict(self):
        r, raw = self.req("GET", "/api/file?" + self.q("a.md"))
        v = json.loads(raw)["version"]
        r, raw = self.req("POST", "/api/file/save", {"root": str(self.proj), "path": "a.md", "content": "new\n", "version": v})
        self.assertEqual(r.status, 200, raw)
        self.assertEqual((self.proj / "a.md").read_text(), "new\n")
        r, raw = self.req("POST", "/api/file/save", {"root": str(self.proj), "path": "a.md", "content": "stale\n", "version": v})
        self.assertEqual(r.status, 409)
        d = json.loads(raw)
        self.assertTrue(d["conflict"])
        self.assertEqual(d["version"], json.loads(self.req("GET", "/api/file?" + self.q("a.md") + "&meta=1")[1])["version"])
        r, _ = self.req("POST", "/api/file/save", {"root": "/tmp", "path": "x.md", "content": "x"})
        self.assertEqual(r.status, 400)       # not a project of Kopernikus

    def test_raw_files_only_for_this_app(self):
        r, raw = self.req("GET", "/api/raw?" + self.q("paper.pdf"), headers={"Sec-Fetch-Site": "same-origin"})
        self.assertEqual((r.status, r.getheader("Content-Type"), raw), (200, "application/pdf", b"%PDF-1.4 tiny"))
        self.assertEqual(r.getheader("X-Frame-Options"), "SAMEORIGIN")
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
        r, _ = self.req("GET", "/api/raw?" + self.q("paper.pdf"), headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(r.status, 403)
        r, _ = self.req("GET", "/api/raw?" + self.q("logo.svg"))
        self.assertIn("sandbox", r.getheader("Content-Security-Policy"))
        r, _ = self.req("GET", "/api/raw?" + self.q("a.md"))
        self.assertEqual(r.status, 400)

    def test_terminal_over_http(self):
        r, raw = self.req("POST", "/api/terminals", {"root": str(self.proj), "cols": 90, "rows": 20})
        self.assertEqual(r.status, 201, raw)
        tid = json.loads(raw)["id"]
        r, _ = self.req("POST", f"/api/terminals/{tid}/input", {"data": "echo via-$((40+2))\n"})
        self.assertEqual(r.status, 200)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", "/api/terminals/events", headers={"Host": f"127.0.0.1:{self.port}"})
        resp = c.getresponse()
        self.assertEqual(resp.getheader("Content-Type"), "text/event-stream; charset=utf-8")
        seen, out, end = set(), b"", time.time() + 8
        while time.time() < end and b"via-42" not in out:
            line = resp.fp.readline()
            if line.startswith(b"data: "):
                ev = json.loads(line[6:])
                seen.add(ev["type"])
                if ev["type"] == "output" and ev["id"] == tid:
                    out += base64.b64decode(ev["data"])
        c.close()
        self.assertIn("terms", seen)
        self.assertIn(b"via-42", out)
        r, raw = self.req("GET", "/api/terminals")
        self.assertEqual([t["id"] for t in json.loads(raw)["terminals"]], [tid])
        r, _ = self.req("DELETE", f"/api/terminals/{tid}")
        self.assertEqual(r.status, 200)
        r, _ = self.req("POST", f"/api/terminals/{tid}/input", {"data": "x"})
        self.assertEqual(r.status, 404)

    def test_no_terminal_for_vscode_webviews(self):
        r, _ = self.req("POST", "/api/terminals", {"cols": 80, "rows": 24},
                        headers={"Origin": "vscode-webview://abc", "X-Kopernikus-Token": self.srv.token})
        self.assertEqual(r.status, 403)
        web = {"Origin": "vscode-webview://abc", "X-Kopernikus-Token": self.srv.token}
        (self.proj / "run.sh").write_text("echo hi\n")
        r, _ = self.req("POST", "/api/file/save", {"root": str(self.proj), "path": "run.sh", "content": "x"},
                        headers=web)
        self.assertEqual(r.status, 403)
        self.assertEqual((self.proj / "run.sh").read_text(), "echo hi\n")
        r, _ = self.req("POST", "/api/latex", {"root": str(self.proj), "path": "p.tex"}, headers=web)
        self.assertEqual(r.status, 403)
        r, _ = self.req("PATCH", "/api/config", {"terminal_shell": "/bin/sh"}, headers=web)
        self.assertEqual(r.status, 403)

    def test_latex_routes(self):
        r, raw = self.req("GET", "/api/latex")
        self.assertIn("engines", json.loads(raw))
        (self.proj / "p.tex").write_text("\\documentclass{article}")
        with mock.patch.object(latex, "engines", return_value={}):
            r, raw = self.req("POST", "/api/latex", {"root": str(self.proj), "path": "p.tex"})
        self.assertEqual(r.status, 200)
        self.assertTrue(json.loads(raw)["missing"])

    def test_terminal_settings(self):
        r, raw = self.req("PATCH", "/api/config", {"terminal_font_size": 15, "terminal_shell": "sh"})
        self.assertEqual(r.status, 200, raw)
        self.assertEqual(json.loads(raw)["terminal_font_size"], 15)
        r, _ = self.req("PATCH", "/api/config", {"terminal_shell": "definitely-not-a-shell"})
        self.assertEqual(r.status, 400)


if __name__ == "__main__":
    unittest.main()
