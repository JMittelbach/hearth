import tempfile
import unittest
from pathlib import Path

from kopernikus.streamparse import StreamSplitter, parse_tool_calls, split_output
from kopernikus.policy import DEFAULT_GUARDS, decide
from kopernikus.tools import Workspace, preview_edit, run_tool

TOOL_XML = """<tool_call>
<function=read_file>
<parameter=path>
src/app.py
</parameter>
<parameter=start_line>
10
</parameter>
</function>
</tool_call>"""


def feed_all(sp, pieces):
    out = []
    for p in pieces:
        out += sp.feed(p)
    out += sp.flush()
    merged = {}
    for kind, s in out:
        merged[kind] = merged.get(kind, "") + s
    return merged


class StreamSplitterTest(unittest.TestCase):
    def test_tags_split_across_pieces(self):
        raw = "Let me think\n</think>\n\nI will read it.\n\n" + TOOL_XML
        for size in (1, 2, 3, 5, 7, 1000):
            pieces = [raw[i:i + size] for i in range(0, len(raw), size)]
            got = feed_all(StreamSplitter(thinking=True), pieces)
            self.assertEqual(got["thinking"], "Let me think\n", size)
            self.assertEqual(got["text"], "I will read it.\n\n", size)
            self.assertTrue(got["tool"].startswith("<tool_call>"), size)

    def test_no_thinking_plain_text(self):
        got = feed_all(StreamSplitter(thinking=False), ["Hallo <b>", "Welt</b> <tool", "s>"])
        self.assertEqual(got, {"text": "Hallo <b>Welt</b> <tools>"})

    def test_split_output(self):
        parts = split_output("Antwort.\n\n" + TOOL_XML, thinking=False)
        self.assertEqual(parts["text"], "Antwort.")
        self.assertEqual(parts["thinking"], "")


class ToolCallParseTest(unittest.TestCase):
    def test_xml(self):
        calls = parse_tool_calls(TOOL_XML + "\n" + TOOL_XML.replace("read_file", "grep"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], {"name": "read_file",
                                    "arguments": {"path": "src/app.py", "start_line": "10"}})
        self.assertEqual(calls[1]["name"], "grep")

    def test_multiline_value_kept(self):
        xml = ("<tool_call>\n<function=write_file>\n<parameter=path>\na.py\n</parameter>\n"
               "<parameter=content>\ndef f():\n    return 1\n\n</parameter>\n</function>\n</tool_call>")
        self.assertEqual(parse_tool_calls(xml)[0]["arguments"]["content"], "def f():\n    return 1\n")

    def test_json_format(self):
        calls = parse_tool_calls('<tool_call>\n{"name": "grep", "arguments": {"pattern": "x"}}\n</tool_call>')
        self.assertEqual(calls, [{"name": "grep", "arguments": {"pattern": "x"}}])

    def test_garbage(self):
        self.assertIn("error", parse_tool_calls("<tool_call>\nnonsense\n</tool_call>")[0])


class ToolsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "src").mkdir()
        (self.root / "src" / "calc.py").write_text("def add(a, b):\n    return a - b\n")
        self.ws = Workspace(str(self.root))

    def tearDown(self):
        self.tmp.cleanup()

    def test_confinement(self):
        r = run_tool(self.ws, "read_file", {"path": "../../etc/passwd"})
        self.assertFalse(r.ok)
        self.assertIn("outside the workspace", r.content)

    def test_read_grep_find_list(self):
        r = run_tool(self.ws, "read_file", {"path": "src/calc.py", "start_line": "2"})
        self.assertTrue(r.ok)
        self.assertIn("    2\t    return a - b", r.content)
        self.assertEqual("1 match", run_tool(self.ws, "grep", {"pattern": "a - b"}).display["detail"])
        self.assertIn("src/calc.py", run_tool(self.ws, "find_files", {"pattern": "**/*.py"}).content)
        self.assertIn("calc.py", run_tool(self.ws, "list_dir", {}).content)

    def test_edit(self):
        args = {"path": "src/calc.py", "old_text": "return a - b", "new_text": "return a + b"}
        self.assertIn("+1 −1", preview_edit(self.ws, "edit_file", args)["detail"])
        r = run_tool(self.ws, "edit_file", args)
        self.assertTrue(r.ok, r.content)
        self.assertIn("a + b", (self.root / "src" / "calc.py").read_text())
        r = run_tool(self.ws, "edit_file", args)
        self.assertFalse(r.ok)
        self.assertIn("not found", r.content)

    def test_edit_tolerates_wrong_indentation(self):
        # The exact failure seen with Qwen3.5-9B: two extra spaces on every line.
        (self.root / "cart.py").write_text(
            "class Cart:\n    def subtotal(self):\n        return sum(i.price for i in self.items)\n")
        r = run_tool(self.ws, "edit_file", {
            "path": "cart.py",
            "old_text": "      def subtotal(self):\n          return sum(i.price for i in self.items)",
            "new_text": "      def subtotal(self):\n          return sum(i.price * i.quantity for i in self.items)"})
        self.assertTrue(r.ok, r.content)
        self.assertEqual((self.root / "cart.py").read_text(),
                         "class Cart:\n    def subtotal(self):\n        return sum(i.price * i.quantity for i in self.items)\n")

    def test_edit_strips_copied_line_numbers(self):
        r = run_tool(self.ws, "edit_file", {"path": "src/calc.py",
                                            "old_text": "    2\t    return a - b",
                                            "new_text": "    2\t    return a + b"})
        self.assertTrue(r.ok, r.content)
        self.assertEqual((self.root / "src" / "calc.py").read_text(), "def add(a, b):\n    return a + b\n")

    def test_edit_ambiguous(self):
        (self.root / "d.py").write_text("x = 1\ny = 2\nx = 1\n")
        r = run_tool(self.ws, "edit_file", {"path": "d.py", "old_text": "x = 1", "new_text": "x = 3"})
        self.assertFalse(r.ok)
        self.assertIn("2 times", r.content)
        r = run_tool(self.ws, "edit_file", {"path": "d.py", "old_text": "  x = 1", "new_text": "x = 3"})
        self.assertIn("2 places", r.content)

    def test_write_and_command(self):
        r = run_tool(self.ws, "write_file", {"path": "new/hello.txt", "content": "hi\n"})
        self.assertTrue(r.ok and r.display["created"])
        r = run_tool(self.ws, "run_command", {"command": "cat new/hello.txt; exit 3"})
        self.assertTrue(r.ok)
        self.assertEqual(r.display["exit_code"], 3)
        self.assertIn("Exit code: 3", r.content)
        self.assertIn("hi", r.content)

    def test_command_timeout(self):
        r = run_tool(self.ws, "run_command", {"command": "sleep 5", "timeout": "1"})
        self.assertIn("timed out", r.content)

    def test_bad_args(self):
        self.assertFalse(run_tool(self.ws, "read_file", {"pfad": "x"}).ok)
        self.assertFalse(run_tool(self.ws, "nope", {}).ok)

    def test_approval_policy(self):
        cfg = {"always_ask": DEFAULT_GUARDS, "auto_allow_readonly": True, "allowed_commands": []}

        def ask(name, mode, allowed=(), cmd="pytest"):
            return decide(name, {"command": cmd}, mode, cfg, allowed, "/tmp/ws")["decision"] == "ask"
        self.assertFalse(ask("read_file", "ask"))
        self.assertTrue(ask("edit_file", "ask"))
        self.assertFalse(ask("edit_file", "edits"))
        self.assertTrue(ask("run_command", "edits"))
        self.assertFalse(ask("run_command", "all"))
        self.assertFalse(ask("run_command", "ask", {"run_command"}))


if __name__ == "__main__":
    unittest.main()
