"""Terminal UI: rendering, event handling and command routing. No network, no terminal."""
import io
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kopernikus import cli, mascot
from kopernikus.tui_client import base_url, is_local, parse_sse
from kopernikus.tui_render import (Look, Renderer, activity_label, always_label, approval_decisions,
                                   approval_options, approval_question, dark_from_env, diff_counts,
                                   diff_rows, effort_of, mode_label, model_label, parse_mode,
                                   parse_osc11, rel, split_blocks, tool_title)
from kopernikus.tui_state import Chat, ExecPrinter, Printer

try:
    import prompt_toolkit  # noqa: F401
    HAVE_PT = True
except ImportError:
    HAVE_PT = False

WS = "/work/calc"
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
DIFF = ("--- a/calc.py\n+++ b/calc.py\n@@ -1,6 +1,6 @@\n def add(a, b):\n-    return a - b\n"
        "+    return a + b\n \n \n def mul(a, b):\n     return a * b\n")


def plain(width=80):
    return Renderer(Look(width=width, color=None, dark=True))


def sync(items=(), run=None, session=None):
    return {"type": "sync", "session": session or {"id": "s1", "settings": {"approval": "ask"}},
            "items": list(items), "queue": [], "run": run or {"state": "idle"}, "seq": 1}


class RoutingTest(unittest.TestCase):
    def test_no_arguments_opens_the_chat(self):
        self.assertEqual(cli.route([]), ("chat", None))

    def test_words_are_a_prompt(self):
        self.assertEqual(cli.route(["fix", "the", "tests"]), ("chat", "fix the tests"))
        self.assertEqual(cli.route(["fix the tests"]), ("chat", "fix the tests"))

    def test_exact_subcommands(self):
        for cmd in ("status", "models", "update", "open", "web", "serve"):
            self.assertEqual(cli.route([cmd]), ("cli", [cmd]))
        self.assertEqual(cli.route(["serve", "--port", "9"]), ("cli", ["serve", "--port", "9"]))
        self.assertEqual(cli.route(["pull", "mlx-community/x"]), ("cli", ["pull", "mlx-community/x"]))

    def test_subcommand_word_starting_a_sentence_is_a_prompt(self):
        self.assertEqual(cli.route(["open", "the", "readme"]), ("chat", "open the readme"))
        self.assertEqual(cli.route(["update", "the docs"]), ("chat", "update the docs"))

    def test_print_flag_means_exec(self):
        self.assertEqual(cli.route(["-p", "hi"]), ("cli", ["exec", "hi"]))
        a = cli._parser().parse_args(["exec", "--mode", "full", "--yes", "do", "it"])
        self.assertEqual((a.cmd, a.mode, a.yes, a.prompt), ("exec", "full", True, ["do", "it"]))

    def test_options_go_to_argparse(self):
        self.assertEqual(cli.route(["--version"]), ("cli", ["--version"]))


class ClientTest(unittest.TestCase):
    def test_base_url(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KOPERNIKUS_URL", None)
            self.assertEqual(base_url({"host": "127.0.0.1", "port": 7878}), "http://127.0.0.1:7878")
            self.assertEqual(base_url({"host": "0.0.0.0", "port": 9}), "http://127.0.0.1:9")
            self.assertEqual(base_url({"host": "::1", "port": 9}), "http://[::1]:9")
        with mock.patch.dict(os.environ, {"KOPERNIKUS_URL": "box.local:7000/"}):
            self.assertEqual(base_url({"port": 1}), "http://box.local:7000")
        self.assertTrue(is_local("http://localhost:1"))
        self.assertFalse(is_local("http://box.local:1"))

    def test_sse_parser(self):
        lines = [": ping\n", 'data: {"type": "run", "state": "idle"}\n', "\n", "\n",
                 'data: {"type":\n', 'data: "queue", "queue": []}\n', "\n", "data: not json\n", "\n"]
        evs = list(parse_sse(lines))
        self.assertEqual(evs, [{"type": "run", "state": "idle"}, {"type": "queue", "queue": []}])


class LabelsTest(unittest.TestCase):
    def test_model_label(self):
        self.assertEqual(model_label("mlx-community/Qwen3.5-9B-4bit"), "Qwen3.5 9B")
        self.assertEqual(model_label("mlx-community/Qwen3-Coder-30B-A3B-Instruct-4bit"), "Qwen3 Coder 30B A3B")
        self.assertEqual(model_label(""), "no model")

    def test_modes(self):
        self.assertEqual([mode_label(m) for m in ("ask", "edits", "all")],
                         ["Read only", "Auto-edit", "Approve for me"])
        self.assertEqual([parse_mode(w) for w in ("read", "auto", "full", "nope")], ["ask", "edits", "all", None])

    def test_effort(self):
        self.assertEqual(effort_of({"effort": "high"}), "high")
        self.assertEqual(effort_of({"thinking": True}), "high")   # as config.effort_of
        self.assertEqual(effort_of({}), "off")

    def test_paths(self):
        self.assertEqual(rel("/work/calc/src/a.py", WS), "src/a.py")
        self.assertEqual(rel("/work/calc", WS), ".")
        self.assertEqual(rel(str(Path.home() / "x.py"), WS), "~/x.py")

    def test_tool_titles(self):
        def t(name, args, **kw):
            return tool_title({"name": name, "args": args, "status": "done", **kw}, WS)[:2]
        self.assertEqual(t("read_file", {"path": "calc.py"}), ("Read", "calc.py"))
        self.assertEqual(t("list_dir", {"path": "."}), ("Listed", "project folder"))
        self.assertEqual(t("grep", {"pattern": "def add", "path": "src"}), ("Searched for", '"def add" in src'))
        self.assertEqual(t("run_command", {"command": "pytest -q\necho hi"}), ("Ran", "pytest -q …"))
        self.assertEqual(tool_title({"name": "edit_file", "args": {"path": "a.py"}, "detail": "+1 −1"}, WS),
                         ("Edited", "a.py", "(+1 −1)"))
        self.assertEqual(t("write_file", {"path": "n.md"}, diff="@@ -0,0 +1,2 @@\n+a\n+b\n")[0], "Created")

    def test_activity_labels(self):
        items = [{"type": "tool", "name": "read_file", "args": {"path": "calc.py"}, "status": "running"}]
        self.assertEqual(activity_label({"phase": "tool", "tool": "read_file"}, items, WS), "Reading calc.py")
        run = [{"type": "tool", "name": "run_command", "args": {"command": "pytest"}, "status": "running"}]
        self.assertEqual(activity_label({"phase": "tool"}, run, WS), "Running `pytest`…")
        self.assertEqual(activity_label({"phase": "loading"}, [], WS), "Loading model…")
        self.assertEqual(activity_label({"phase": "compact"}, [], WS), "Tidying context…")
        self.assertEqual(activity_label({"phase": "approval"}, [], WS), "Waiting for approval")
        self.assertEqual(activity_label({"phase": "vision"}, [], WS), "Looking at the image…")
        self.assertEqual(activity_label({"phase": "prefill", "done": 5000, "total": 10000}, [], WS),
                         "Reading context… 50%")
        self.assertEqual(activity_label({"phase": "generate"}, [{"type": "assistant", "text": "x"}], WS), "Writing…")
        self.assertEqual(activity_label({"phase": "generate"}, [{"type": "assistant", "text": ""}], WS), "Thinking…")

    def test_approval_options(self):
        cmd = {"name": "run_command", "allow_label": "Always allow `pytest`"}
        self.assertEqual(approval_options(cmd),
                         ["Yes", "Yes, and don't ask again for `pytest` in this chat",
                          "No, and tell Kopernikus what to do instead (esc)"])
        self.assertEqual(approval_decisions(cmd), ["allow", "always", "deny"])
        guarded = {"name": "run_command", "reasons": ["Deleting files"], "allow_label": None}
        self.assertEqual(approval_options(guarded), ["Yes", "No, and tell Kopernikus what to do instead (esc)"])
        self.assertEqual(approval_decisions(guarded), ["allow", "deny"])
        self.assertEqual(always_label("Allow all edits in this chat"), "Yes, allow all edits in this chat")
        self.assertEqual(approval_question({"name": "write_file", "diff": "@@ -0,0 +1 @@\n+x\n"}), "Create this file?")
        self.assertEqual(approval_question({"name": "write_file", "diff": "@@ -1 +1 @@\n-a\n+x\n"}), "Overwrite this file?")
        self.assertEqual(approval_question({"name": "edit_file"}), "Apply this edit?")

    def test_terminal_background(self):
        self.assertTrue(parse_osc11("\x1b]11;rgb:1e1e/1e1e/1e1e\x1b\\"))
        self.assertFalse(parse_osc11("\x1b]11;rgb:ffff/ffff/ffff\x07"))
        self.assertIsNone(parse_osc11("\x1b[?62;c"))
        self.assertTrue(dark_from_env({"COLORFGBG": "15;0"}))
        self.assertFalse(dark_from_env({"COLORFGBG": "0;15"}))
        self.assertFalse(dark_from_env({"KOPERNIKUS_THEME": "light", "COLORFGBG": "15;0"}))
        self.assertIsNone(dark_from_env({}))


class MarkdownTest(unittest.TestCase):
    def test_split_blocks(self):
        blocks, used = split_blocks("One.\n\nTwo lines\nhere.\n\nunfinished")
        self.assertEqual(blocks, ["One.\n", "Two lines\nhere.\n"])
        self.assertEqual("One.\n\nTwo lines\nhere.\n\nunfinished"[used:], "unfinished")

    def test_code_fence_is_one_block_and_ends_at_the_fence(self):
        text = "```py\na = 1\n\nb = 2\n```\nafter"
        blocks, used = split_blocks(text)
        self.assertEqual(blocks, ["```py\na = 1\n\nb = 2\n```\n"])
        self.assertEqual(text[used:], "after")
        self.assertEqual(split_blocks("```py\nopen fence\n\n")[0], [])

    def test_rendered_spacing(self):
        out = plain().markdown("Intro:\n\n1. One\n2. Two `x`\n\n| a | b |\n|---|---|\n| 1 | 2 |")
        lines = out.split("\n")
        self.assertEqual(lines[0], "● Intro:")
        self.assertEqual(lines[1:4], ["", "  1. One", "  2. Two x"])
        self.assertEqual(lines[4], "")
        self.assertIn("a", lines[5])
        self.assertNotIn("\n\n\n", out)
        self.assertTrue(all(not ln.endswith(" ") for ln in lines))


class RenderTest(unittest.TestCase):
    def test_tool_lines(self):
        r = plain()
        read = {"type": "tool", "name": "read_file", "args": {"path": "calc.py"}, "status": "done",
                "detail": "42 lines", "path": WS + "/calc.py"}
        self.assertEqual(r.tool(read, WS), "● Read calc.py\n  ⎿ 42 lines\n\n")
        out = "\n".join(f"line {i}" for i in range(10))
        ran = {"type": "tool", "name": "run_command", "args": {"command": "python3 -m unittest"},
               "status": "done", "output": out, "exit_code": 0, "detail": "exit 0 · 0.2 s"}
        text = r.tool(ran, WS)
        self.assertTrue(text.startswith("● Ran python3 -m unittest\n  ⎿ … +6 lines\n    line 6\n"))
        self.assertIn("    line 9\n", text)
        failed = dict(ran, output="boom", exit_code=1, detail="exit 1 · 0.1 s")
        self.assertIn("exit 1 · 0.1 s", r.tool(failed, WS))
        denied = dict(ran, status="denied", detail="Declined")
        self.assertIn("⎿ Declined", r.tool(denied, WS))

    def test_edit_shows_a_short_diff(self):
        edit = {"type": "tool", "name": "edit_file", "args": {"path": "calc.py"}, "status": "done",
                "detail": "+1 −1", "diff": DIFF, "path": WS + "/calc.py"}
        text = plain().tool(edit, WS)
        self.assertTrue(text.startswith("● Edited calc.py (+1 −1)\n"))
        self.assertIn("2 -     return a - b", text)
        self.assertIn("2 +     return a + b", text)
        self.assertNotIn("def mul", text)          # only one line of context around changes
        big = "--- a/x\n+++ b/x\n@@ -1,0 +1,30 @@\n" + "".join(f"+l{i}\n" for i in range(30))
        lines = plain().diff(big, limit=12).rstrip("\n").split("\n")
        self.assertEqual(len(lines), 13)
        self.assertIn("… +18 lines", lines[-1])

    def test_diff_helpers(self):
        rows = diff_rows(DIFF, context=None)
        self.assertEqual([r[0] for r in rows].count("+"), 1)
        self.assertEqual(diff_counts("diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1,2 @@\n-a\n+b\n+c\n"),
                         {"x.py": (2, 1)})

    def test_header(self):
        out = ANSI.sub("", Renderer(Look(width=100, color="truecolor")).header(
            "0.3.0", "mlx-community/Qwen3.5-9B-4bit", "edits", str(Path.home() / "p"), "main"))
        self.assertIn("Kopernikus 0.3.0", out)
        self.assertIn("Qwen3.5 9B · Auto-edit", out)
        self.assertIn("~/p (main)", out)
        self.assertIn("/help for commands · esc to interrupt", out)
        self.assertIn("▀", out)
        flat = plain().header("0.3.0", "m/X-4bit", "ask", "/tmp", None)
        self.assertIn("✦ Kopernikus 0.3.0", flat)
        self.assertNotIn("▀", flat)

    def test_user_message_and_approval(self):
        r = plain()
        self.assertIn("› fix it", r.user("fix it"))
        self.assertIn("1 image · shot.png", r.user("", images=[{"name": "shot.png"}]))
        item = {"type": "tool", "name": "run_command", "args": {"command": "rm -rf build"},
                "status": "approval", "reasons": ["Deleting files"]}
        box = r.approval(item, WS, 0)
        for s in ("Run this command?", "rm -rf build", "⚠ Deleting files", "❯ 1. Yes",
                  "2. No, and tell Kopernikus what to do instead (esc)"):
            self.assertIn(s, box)


class PrinterTest(unittest.TestCase):
    def setUp(self):
        self.chat = Chat()
        self.t = [100.0]
        self.p = Printer(self.chat, plain(), WS, clock=lambda: self.t[0])

    def feed(self, *events):
        out = ""
        for ev in events:
            self.chat.apply(ev)
            out += self.p.after()
        return out

    def test_a_whole_turn(self):
        out = self.feed(sync(run={"state": "running", "phase": "prefill"}),
                        {"type": "item", "item": {"id": "i1", "type": "user", "text": "fix calc", "time": 1.0}},
                        {"type": "item", "item": {"id": "i2", "type": "assistant", "text": "", "streaming": True}})
        self.assertEqual(out, self.p.r.user("fix calc"))
        out = self.feed({"type": "delta", "id": "i2", "field": "text", "text": "First block.\n\nSec"})
        self.assertEqual(out, "● First block.\n\n")
        self.assertEqual(self.p.partial(), ("Sec", False))
        out = self.feed({"type": "delta", "id": "i2", "field": "text", "text": "ond."},
                        {"type": "patch", "id": "i2", "patch": {"streaming": None, "stats": {"gen_tps": 33.0, "ttft_s": 0.2}}})
        self.assertEqual(out, "  Second.\n\n")
        out = self.feed({"type": "item", "item": {"id": "i3", "type": "compact", "status": "running"}},
                        {"type": "item", "item": {"id": "i4", "type": "tool", "name": "read_file",
                                                  "args": {"path": "calc.py"}, "status": "running"}})
        self.assertEqual(out, "")                   # compaction is invisible, the tool still runs
        out = self.feed({"type": "patch", "id": "i3", "patch": {"status": "done"}},
                        {"type": "patch", "id": "i4", "patch": {"status": "done", "detail": "3 lines"}})
        self.assertEqual(out, "● Read calc.py\n  ⎿ 3 lines\n\n")
        out = self.feed({"type": "patch", "id": "i1", "patch": {"ended": 7.5, "outcome": "done"}},
                        {"type": "run", "state": "idle"})
        self.assertEqual(out, "  33 tok/s · 0.2 s to first token · 6.5 s\n\n")

    def test_manual_compaction_does_not_repeat_the_stats(self):
        self.feed(sync(run={"state": "running"}),
                  {"type": "item", "item": {"id": "i1", "type": "user", "text": "go", "time": 1.0}},
                  {"type": "item", "item": {"id": "i2", "type": "assistant", "text": "Done.",
                                            "stats": {"gen_tps": 36.0, "ttft_s": 0.3}}})
        out = self.feed({"type": "patch", "id": "i1", "patch": {"ended": 3.5, "outcome": "done"}},
                        {"type": "run", "state": "idle"})
        self.assertIn("36 tok/s", out)
        out = self.feed({"type": "run", "state": "running", "phase": "compact"},
                        {"type": "item", "item": {"id": "i3", "type": "notice", "level": "info",
                                                  "text": "Context compacted from 11,286 to 799 tokens."}},
                        {"type": "run", "state": "idle"})
        self.assertIn("Context compacted from 11,286 to 799 tokens.", out)
        self.assertNotIn("tok/s", out)

    def test_items_print_in_order(self):
        out = self.feed(sync(run={"state": "running"}),
                        {"type": "item", "item": {"id": "i1", "type": "tool", "name": "list_dir", "args": {},
                                                  "status": "approval"}},
                        {"type": "item", "item": {"id": "i2", "type": "notice", "level": "warn", "text": "later"}})
        self.assertEqual(out, "")
        self.assertEqual(self.chat.approval()["id"], "i1")
        out = self.feed({"type": "patch", "id": "i1", "patch": {"status": "denied", "detail": "Declined"}})
        self.assertTrue(out.startswith("● Listed project folder\n  ⎿ Declined"))
        self.assertTrue(out.endswith("⚠ later\n\n"))

    def test_thinking_and_interrupt(self):
        self.feed(sync(run={"state": "running"}),
                  {"type": "item", "item": {"id": "i1", "type": "user", "text": "go", "time": 1}},
                  {"type": "item", "item": {"id": "i2", "type": "assistant", "text": "", "thinking": "", "streaming": True}},
                  {"type": "delta", "id": "i2", "field": "thinking", "text": "hmm"})
        self.t[0] = 103.0
        out = self.feed({"type": "delta", "id": "i2", "field": "text", "text": "Half"},
                        {"type": "patch", "id": "i2", "patch": {"streaming": None, "stopped": True}})
        self.assertIn("✻ Thought for 3s", out)
        self.assertIn("● Half\n", out)
        self.assertIn("⎿ Interrupted", out)

    def test_removed_empty_answer_does_not_block(self):
        out = self.feed(sync(run={"state": "running"}),
                        {"type": "item", "item": {"id": "i1", "type": "assistant", "text": "", "streaming": True}},
                        {"type": "remove", "id": "i1"},
                        {"type": "item", "item": {"id": "i2", "type": "notice", "level": "error", "text": "Error: x"}})
        self.assertEqual(out, "✗ Error: x\n\n")

    def test_replay_of_an_existing_chat(self):
        items = [{"id": f"i{n}", "type": "user", "text": f"msg {n}"} for n in range(70)]
        self.chat.apply(sync(items))
        out = self.p.replay(limit=5)
        self.assertIn("65 earlier messages not shown", out)
        self.assertIn("msg 69", out)
        self.assertNotIn("msg 64", out)
        self.assertEqual(self.p.after(), "")


class ExecPrinterTest(unittest.TestCase):
    def test_answer_on_stdout_steps_on_stderr(self):
        chat = Chat()
        err, out = io.StringIO(), io.StringIO()
        p = ExecPrinter(chat, WS, err, out)
        for ev in (sync(run={"state": "running"}),
                   {"type": "item", "item": {"id": "i1", "type": "user", "text": "go"}},
                   {"type": "item", "item": {"id": "i2", "type": "assistant", "text": "Looking.", "streaming": False}},
                   {"type": "item", "item": {"id": "i3", "type": "tool", "name": "read_file",
                                             "args": {"path": "a.py"}, "status": "done", "detail": "2 lines"}},
                   {"type": "item", "item": {"id": "i4", "type": "assistant", "text": "All done.", "streaming": False}}):
            chat.apply(ev)
            p.feed()
        self.assertEqual(p.finish(), "All done.")
        self.assertEqual(out.getvalue(), "All done.\n")
        self.assertEqual(err.getvalue(), "  Looking.\n● Read a.py · 2 lines\n")


class MascotTest(unittest.TestCase):
    def test_sprite_and_frames_are_consistent(self):
        w, h = mascot.WIDTH, mascot.HEIGHT
        self.assertLessEqual(max(w, h), 16)
        for frames in mascot.FRAMES.values():
            for f in frames:
                self.assertEqual(len(f), h)
                for row in f:
                    self.assertEqual(len(row), w)
                    self.assertTrue(set(row) <= set(mascot.PALETTE) | {"."})
        self.assertEqual(set(mascot.PALETTE), set(mascot.PALETTE_LIGHT))
        self.assertTrue(all(re.fullmatch(r"#[0-9a-f]{6}", c) for c in mascot.PALETTE.values()))

    def test_web_ui_draws_the_same_astronomer(self):
        js = (Path(mascot.__file__).parent / "web" / "mascot.js").read_text()
        head, _, rest = js.partition("const SPRITE")
        palette = dict(re.findall(r'\b(\w): "(#[0-9a-fA-F]{6})"', head))
        sprite = re.findall(r'^\s*"([^"]+)",?$', rest.split("];")[0], re.M)
        self.assertEqual(sprite, mascot.SPRITE)
        self.assertEqual(palette, mascot.PALETTE)


@unittest.skipUnless(HAVE_PT, "prompt_toolkit is not installed")
class AppTest(unittest.TestCase):
    """The interactive app without a terminal: prompt_toolkit's dummy output, no server."""

    def make(self):
        from prompt_toolkit.application import create_app_session
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput
        from kopernikus import tui
        pipe = create_pipe_input()
        self.inp = pipe.__enter__()
        self.addCleanup(pipe.__exit__, None, None, None)
        session = create_app_session(input=self.inp, output=DummyOutput())
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        home = tempfile.mkdtemp()
        patcher = mock.patch.object(tui.config, "HOME", Path(home))
        patcher.start()
        self.addCleanup(patcher.stop)
        app = tui.TUI({"model": "mlx-community/Qwen3.5-9B-4bit", "approval": "ask", "max_context": 1000},
                      api=mock.Mock(url="http://127.0.0.1:1"), workspace=WS, look=Look(width=100, color=None),
                      status={"version": "0.3.0", "engine": {"model": "mlx-community/Qwen3.5-9B-4bit", "thinking": True}},
                      server_cfg={"approval": "edits", "effort": "low", "max_context": 1000})
        app.stdout = io.StringIO()
        return app

    @staticmethod
    def text(frags):
        return "".join(t for _, t in frags)

    def test_slash_menu(self):
        app = self.make()
        app.buffer.text = "/mo"
        self.assertEqual([c for c, _ in app._menu_items()], ["/model", "/mode"])
        app.buffer.text = "/mode "
        self.assertEqual([c for c, _ in app._menu_items()], ["/mode read", "/mode auto", "/mode full"])
        app.buffer.text = "hello /mo"
        self.assertEqual(app._menu_items(), [])

    def test_toolbar(self):
        app = self.make()
        bar = self.text(app._toolbar())
        self.assertIn("Qwen3.5 9B · low effort · Auto-edit", bar)
        self.assertIn("0% context", bar)
        self.assertIn("/ commands", bar)          # the dummy output is 80 columns wide

    def test_events_open_and_close_the_approval_panel(self):
        app = self.make()
        app.attach = None
        item = {"id": "i1", "type": "tool", "name": "run_command", "args": {"command": "make"},
                "status": "approval", "allow_label": "Always allow `make`"}
        app._event(app.gen, sync([item], run={"state": "running", "phase": "approval"},
                                 session={"id": "s1", "settings": {"approval": "all", "effort": "high"},
                                          "context_tokens": 500}))
        self.assertEqual(app.panel.kind, "approval")
        self.assertEqual(app.panel.values, ["allow", "always", "deny"])
        self.assertEqual((app.mode, app.effort), ("all", "high"))
        self.assertIn("50% context", self.text(app._toolbar()))
        self.assertIn("Waiting for approval", self.text(app._activity()))
        app._event(app.gen, {"type": "patch", "id": "i1", "patch": {"status": "running"}})
        self.assertIsNone(app.panel)

    def test_compact_refusals_are_notes(self):
        import asyncio
        from kopernikus.tui_client import ApiError
        app = self.make()
        app.sid = "s1"
        app.note = mock.Mock()
        app.call = mock.AsyncMock(side_effect=ApiError("There is not enough context to compact yet", 400))
        asyncio.run(app.c_compact(""))
        app.note.assert_called_once_with("There is not enough context to compact yet.", "info")
        app.call = mock.AsyncMock(side_effect=ApiError("Kopernikus is working in this chat. Try again when it is done.", 409))
        asyncio.run(app.c_compact(""))
        app.note.assert_called_with("Kopernikus is working in this chat. Try again when it is done.", "warn")
        app.call = mock.AsyncMock(side_effect=ApiError("HTTP 500", 500))
        with self.assertRaises(ApiError):
            asyncio.run(app.c_compact(""))

    def test_dropped_image_paths(self):
        from kopernikus.tui import image_file
        d = Path(tempfile.mkdtemp())
        f = d / "my shot.png"
        f.write_bytes(b"\x89PNG")
        self.assertEqual(image_file(str(f).replace(" ", "\\ ")), f)
        self.assertEqual(image_file(f"'{f}'"), f)
        self.assertEqual(image_file("file://" + str(f).replace(" ", "%20")), f)
        self.assertIsNone(image_file(str(d / "notes.txt")))
        self.assertIsNone(image_file("just some text"))

    def test_git_branch_without_git(self):
        from kopernikus.tui import git_branch
        d = Path(tempfile.mkdtemp())
        (d / ".git").mkdir()
        (d / ".git" / "HEAD").write_text("ref: refs/heads/feature/x\n")
        (d / "sub").mkdir()
        self.assertEqual(git_branch(str(d / "sub")), "feature/x")


if __name__ == "__main__":
    unittest.main()
