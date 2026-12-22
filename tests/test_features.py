"""Queue, steering, approvals, compaction, agents, git and the file explorer."""
import os
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path

from hearth import agent as agent_mod
from hearth import compaction, config, explorer, gitops
from hearth.agents import AgentStore, is_due, next_run
from hearth.engine import NeedsCompaction


def call(name, **params):
    body = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in params.items())
    return f"<tool_call>\n<function={name}>\n{body}</function>\n</tool_call>"


SUMMARY = ("## Goal\nFix the parser.\n\n## User instructions\n- keep it small\n\n## Done so far\n"
           "Read the files and found the bug in parse().\n\n## Key facts\nparse() in src/p.py\n\n"
           "## Open work\nWrite the fix.\n\n## Next step\nEdit src/p.py.")


class FakeEngine:
    """Scripted stand-in for the MLX engine. Tokens are counted as characters / 4."""
    state = "ready"

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.gate = None        # threading.Event: block the next generate until set
        self.entered = threading.Event()

    @staticmethod
    def _n(messages):
        return sum(len(m.get("content") or "") // 4 + 4 for m in messages)

    def generate(self, sid, messages, tools, opts, on_text, should_stop):
        n = self._n(messages)
        if opts.get("compact_at") and n > opts["compact_at"]:
            raise NeedsCompaction(n)
        if self.gate is not None:
            gate, self.gate = self.gate, None
            self.entered.set()
            gate.wait(5)
        self.calls.append({"messages": [dict(m) for m in messages], "opts": dict(opts)})
        if messages[-1]["content"] == compaction.SUMMARY_PROMPT:
            raw = SUMMARY
        else:
            raw = self.script.pop(0) if self.script else "Done."
            raw = raw(messages) if callable(raw) else raw
        on_text(raw)
        return {"text": raw, "finish_reason": "stop", "stopped": should_stop(),
                "stats": {"prompt_tokens": n, "cached_tokens": 0, "new_tokens": n, "prefill_s": 0,
                          "ttft_s": 0, "gen_tokens": len(raw) // 4, "gen_tps": 30.0,
                          "context_tokens": n + len(raw) // 4, "context_limit": 0}}

    def count_tokens(self, messages, tools, thinking, priority=0):
        return self._n(messages)

    def count_texts(self, texts, priority=0):
        return [len(t or "") // 4 for t in texts]

    def drop_session(self, sid):
        pass

    def waiting_for(self, sid):
        return False


class HubCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self._old = config.SESSIONS_DIR
        config.SESSIONS_DIR = base / "sessions"
        self.ws = base / "project"
        self.ws.mkdir()
        (self.ws / "app.py").write_text("def add(a, b):\n    return a - b\n")
        self.cfg = dict(config.DEFAULTS, notify=False)

    def tearDown(self):
        config.SESSIONS_DIR = self._old
        self.tmp.cleanup()

    def hub(self, script, **cfg):
        self.engine = FakeEngine(script)
        self.cfg.update(cfg)
        return agent_mod.Hub(self.engine, self.cfg, AgentStore(Path(self.tmp.name) / "agents.json"))

    def wait_idle(self, hub, sid, timeout=10):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if sid not in hub._runs:
                time.sleep(0.05)
                if sid not in hub._runs:
                    return
            time.sleep(0.02)
        self.fail("run did not finish")

    def wait_for(self, cond, timeout=5):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if cond():
                return
            time.sleep(0.02)
        self.fail("condition not reached")

    def texts(self, s, kind):
        return [it.get("text") for it in s.items if it["type"] == kind]


class QueueTest(HubCase):
    def test_queued_message_is_sent_after_the_run(self):
        hub = self.hub(["First answer.", "Second answer."])
        s = hub.create(str(self.ws))
        gate = self.engine.gate = threading.Event()
        hub.send(s.id, "one")
        self.wait_for(self.engine.entered.is_set)
        r = hub.send(s.id, "two")
        self.assertIn("queued", r)
        self.assertEqual([q["text"] for q in s.queue], ["two"])
        gate.set()
        self.wait_for(lambda: len(self.texts(s, "assistant")) == 2)
        self.wait_idle(hub, s.id)
        self.assertEqual(self.texts(s, "user"), ["one", "two"])
        self.assertEqual(self.texts(s, "assistant"), ["First answer.", "Second answer."])
        self.assertEqual(s.queue, [])

    def test_steer_is_delivered_at_the_next_step(self):
        hub = self.hub([call("list_dir", path="."), "Answer to both."])
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        gate = self.engine.gate = threading.Event()
        hub.send(s.id, "look around")
        self.wait_for(self.engine.entered.is_set)
        hub.send(s.id, "also check tests", mode="steer")
        gate.set()
        self.wait_idle(hub, s.id)
        second = self.engine.calls[1]["messages"]
        self.assertEqual(second[-1], {"role": "user", "content": "also check tests"})
        self.assertEqual(second[-2]["role"], "tool")
        steered = [it for it in s.items if it["type"] == "user" and it.get("steered")]
        self.assertEqual(len(steered), 1)
        self.assertEqual(s.queue, [])

    def test_steer_during_final_answer_gets_answered(self):
        hub = self.hub(["Final answer.", "Answer to the follow-up."])
        s = hub.create(str(self.ws))
        gate = self.engine.gate = threading.Event()
        hub.send(s.id, "question")
        self.wait_for(self.engine.entered.is_set)
        r = hub.send(s.id, "follow-up")
        hub.queue_action(s.id, r["queued"], "send")
        gate.set()
        self.wait_idle(hub, s.id)
        self.assertEqual(self.texts(s, "assistant"), ["Final answer.", "Answer to the follow-up."])
        self.assertEqual(len(self.engine.calls), 2)

    def test_stop_keeps_the_queue(self):
        hub = self.hub(["Partial."])
        s = hub.create(str(self.ws))
        gate = self.engine.gate = threading.Event()
        hub.send(s.id, "start")
        self.wait_for(self.engine.entered.is_set)
        hub.send(s.id, "later")
        hub.stop(s.id)
        gate.set()
        self.wait_idle(hub, s.id)
        self.assertEqual([q["text"] for q in s.queue], ["later"])
        hub.queue_action(s.id, s.queue[0]["id"], "remove")
        self.assertEqual(s.queue, [])


class ApprovalTest(HubCase):
    def test_guard_asks_even_in_full_auto(self):
        hub = self.hub([call("run_command", command="rm -rf build"), "Okay, I left it."])
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "clean up")
        self.wait_for(lambda: any(it.get("status") == "approval" for it in s.items))
        tool = next(it for it in s.items if it.get("status") == "approval")
        self.assertEqual(tool["reasons"], ["Deletes files"])
        self.assertIsNone(tool.get("allow_label"))
        hub.approve(s.id, tool["id"], "deny")
        self.wait_idle(hub, s.id)
        self.assertEqual(tool["status"], "denied")
        self.assertIn("declined", self.engine.calls[1]["messages"][-1]["content"])

    def test_always_allow_remembers_the_command(self):
        hub = self.hub([call("run_command", command="python3 -c 'print(1)' && make"), "ok"])
        s = hub.create(str(self.ws))
        hub.send(s.id, "run it")
        self.wait_for(lambda: any(it.get("status") == "approval" for it in s.items))
        tool = next(it for it in s.items if it.get("status") == "approval")
        self.assertIsNone(tool.get("allow_label"))   # two different programs: no key
        hub.approve(s.id, tool["id"], "allow")
        self.wait_idle(hub, s.id)

        hub2 = self.hub([call("run_command", command="python3 -c 'print(1)'"), "ok",
                         call("run_command", command="make -v || make help"), "ok",
                         call("run_command", command="make help"), "ok"])
        s2 = hub2.create(str(self.ws))
        hub2.send(s2.id, "inline code")
        self.wait_for(lambda: any(it.get("status") == "approval" for it in s2.items))
        tool = next(it for it in s2.items if it.get("status") == "approval")
        self.assertIsNone(tool.get("allow_label"))   # inline code: never "always allow"
        hub2.approve(s2.id, tool["id"], "allow")
        self.wait_idle(hub2, s2.id)
        hub2.send(s2.id, "first")
        self.wait_for(lambda: sum(it.get("status") == "approval" for it in s2.items) == 1 and
                      s2.items[-1].get("status") == "approval")
        tool = s2.items[-1]
        self.assertEqual(tool["allow_label"], "Always allow `make help`")
        hub2.approve(s2.id, tool["id"], "always")
        self.wait_idle(hub2, s2.id)
        self.assertIn("cmd:make help", s2.allowed)
        hub2.send(s2.id, "second")
        self.wait_idle(hub2, s2.id)
        statuses = [it["status"] for it in s2.items if it["type"] == "tool"]
        self.assertEqual(statuses, ["done", "done", "done"])

    def test_readonly_command_runs_without_asking(self):
        hub = self.hub([call("run_command", command="ls -la"), "Listed."])
        s = hub.create(str(self.ws))
        hub.send(s.id, "list")
        self.wait_idle(hub, s.id)
        tool = next(it for it in s.items if it["type"] == "tool")
        self.assertEqual(tool["status"], "done")


class CompactionFlowTest(HubCase):
    def test_auto_compaction_clears_old_output_and_continues(self):
        (self.ws / "big.txt").write_text("\n".join(f"line {i} " + "x" * 60 for i in range(140)))
        hub = self.hub([call("read_file", path="big.txt"), call("read_file", path="big.txt"),
                        call("read_file", path="app.py"), "All done."],
                       max_context=6000)
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "read things")
        self.wait_idle(hub, s.id)
        compacts = [it for it in s.items if it["type"] == "compact"]
        self.assertEqual(len(compacts), 1, [it["type"] for it in s.items])
        self.assertEqual(compacts[0]["status"], "done")
        self.assertLess(compacts[0]["after"], compacts[0]["before"])
        self.assertEqual(self.texts(s, "assistant")[-1], "All done.")
        stubs = [m for m in s.messages if m["role"] == "tool" and m["content"].startswith("[Output removed")]
        self.assertTrue(stubs)
        self.assertEqual(s.compactions, 1)

    def test_summary_when_clearing_is_not_enough(self):
        long_requests = ["Please remember this requirement: " + "detail " * 500 for _ in range(5)]
        hub = self.hub(["Noted."] * 5, max_context=4096)
        s = hub.create(str(self.ws))
        for text in long_requests:
            hub.send(s.id, text)
            self.wait_idle(hub, s.id)
        compacts = [it for it in s.items if it["type"] == "compact" and it["status"] == "done"]
        self.assertTrue(compacts)
        self.assertEqual(compacts[-1]["mode"], "summary")
        wrapper = s.messages[1]
        self.assertTrue(wrapper.get("compact"))
        self.assertIn("Fix the parser", wrapper["content"])
        self.assertIn("Please remember this requirement", wrapper["content"])

    def test_manual_compaction(self):
        (self.ws / "big.txt").write_text("\n".join("y" * 79 for _ in range(400)))
        hub = self.hub([call("read_file", path="big.txt"), "Read it."], max_context=65536)
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "read")
        self.wait_idle(hub, s.id)
        s.context_tokens = 9000
        hub.compact(s.id)
        self.wait_idle(hub, s.id)
        item = [it for it in s.items if it["type"] == "compact"][-1]
        self.assertEqual(item["status"], "done")
        self.assertLess(item["after"], item["before"])


class AgentRunTest(HubCase):
    def test_agent_runs_on_its_own_and_reports(self):
        hub = self.hub([call("read_file", path="app.py"),
                        call("edit_file", path="app.py", old_text="return a - b", new_text="return a + b"),
                        "Report: fixed add() in app.py."])
        a = hub.agents.create({"name": "Fixer", "instructions": "Fix add()", "workspace": str(self.ws)})
        s = hub.run_agent(a["id"])
        self.wait_idle(hub, s.id)
        self.assertEqual(s.status, "done")
        self.assertEqual(s.kind, "agent")
        self.assertIn("return a + b", (self.ws / "app.py").read_text())
        self.assertEqual(hub.agents.get(a["id"])["last_status"], "done")
        self.assertIn("autonomous agent", s.messages[0]["content"])
        self.assertEqual(self.engine.calls[0]["opts"]["priority"], 1)

    def test_agent_waits_for_guarded_action(self):
        hub = self.hub([call("run_command", command="rm app.py"), "Report: skipped deleting."])
        a = hub.agents.create({"name": "Cleaner", "instructions": "Clean", "workspace": str(self.ws)})
        s = hub.run_agent(a["id"])
        self.wait_for(lambda: s.status == "waiting")
        tool = next(it for it in s.items if it.get("status") == "approval")
        hub.approve(s.id, tool["id"], "deny")
        self.wait_idle(hub, s.id)
        self.assertEqual(s.status, "done")
        self.assertTrue((self.ws / "app.py").exists())


class ScheduleTest(unittest.TestCase):
    def test_interval(self):
        a = {"schedule": {"type": "interval", "hours": 6}, "enabled": True, "created": 1000,
             "scheduled_at": 1000, "last_run_at": None}
        self.assertFalse(is_due(a, 1000 + 5 * 3600))
        self.assertTrue(is_due(a, 1000 + 6 * 3600))
        a["last_run_at"] = 1000 + 6 * 3600
        self.assertFalse(is_due(a, 1000 + 7 * 3600))
        self.assertEqual(next_run(a, 1000 + 7 * 3600), 1000 + 12 * 3600)

    def test_daily_and_weekdays(self):
        created = datetime(2026, 12, 21, 8, 0).timestamp()   # a Monday
        a = {"schedule": {"type": "daily", "at": "09:00", "days": "all"}, "enabled": True,
             "created": created, "scheduled_at": created, "last_run_at": None}
        self.assertFalse(is_due(a, datetime(2026, 12, 21, 8, 59).timestamp()))
        self.assertTrue(is_due(a, datetime(2026, 12, 21, 9, 1).timestamp()))
        a["last_run_at"] = datetime(2026, 12, 21, 9, 1).timestamp()
        self.assertFalse(is_due(a, datetime(2026, 12, 21, 18, 0).timestamp()))
        self.assertEqual(datetime.fromtimestamp(next_run(a, datetime(2026, 12, 21, 18, 0).timestamp())),
                         datetime(2026, 12, 22, 9, 0))
        a["schedule"]["days"] = "weekdays"
        friday_evening = datetime(2026, 12, 25, 18, 0).timestamp()
        a["last_run_at"] = datetime(2026, 12, 25, 9, 0).timestamp()
        self.assertEqual(datetime.fromtimestamp(next_run(a, friday_evening)), datetime(2026, 12, 28, 9, 0))
        self.assertFalse(is_due(a, datetime(2026, 12, 26, 10, 0).timestamp()))

    def test_manual_and_disabled(self):
        self.assertFalse(is_due({"schedule": {"type": "manual"}}))
        self.assertIsNone(next_run({"schedule": {"type": "interval", "hours": 1}, "enabled": False}))

    def test_validation(self):
        with tempfile.TemporaryDirectory() as d:
            store = AgentStore(Path(d) / "agents.json")
            with self.assertRaises(ValueError):
                store.create({"name": "", "instructions": "x", "workspace": d})
            with self.assertRaises(ValueError):
                store.create({"name": "x", "instructions": "x", "workspace": d + "/nope"})
            with self.assertRaises(ValueError):
                store.create({"name": "x", "instructions": "x", "workspace": d,
                              "schedule": {"type": "daily", "at": "25:00"}})
            a = store.create({"name": "x", "instructions": "x", "workspace": d,
                              "schedule": {"type": "daily", "at": "7:5"}})
            self.assertEqual(a["schedule"]["at"], "07:05")
            self.assertEqual(AgentStore(Path(d) / "agents.json").get(a["id"])["name"], "x")


class CompactionUnitTest(unittest.TestCase):
    count = staticmethod(lambda t: len(t or "") // 4)

    def msgs(self):
        return [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "thinking...</think>\n\n" + call("read_file", path="a.py")},
            {"role": "tool", "content": "A" * 4000, "tool": "read_file", "args": {"path": "a.py"}},
            {"role": "assistant", "content": call("run_command", command="pytest")},
            {"role": "tool", "content": "B" * 4000, "tool": "run_command", "args": {"command": "pytest"}},
            {"role": "user", "content": "second"},
            {"role": "assistant", "content": call("read_file", path="a.py")},
            {"role": "tool", "content": "C" * 4000, "tool": "read_file", "args": {"path": "a.py"}},
        ]

    def test_superseded_first_and_recent_kept(self):
        m = self.msgs()
        total = sum(self.count(x["content"]) for x in m)
        new, est, cleared = compaction.clear_outputs(m, self.count, total, total - 900, keep_recent=1200)
        self.assertEqual(cleared, 1)
        self.assertTrue(new[3]["content"].startswith("[Output removed"))    # superseded read of a.py
        self.assertEqual(new[5]["content"], "B" * 4000)
        self.assertEqual(new[8]["content"], "C" * 4000)                     # most recent: kept
        self.assertNotIn("thinking", new[2]["content"])                     # old reasoning dropped
        self.assertEqual(m[3]["content"], "A" * 4000)                       # input untouched

    def test_unread_output_is_never_cleared(self):
        m = self.msgs()
        m[8]["content"] = "C" * 40000           # huge, and the model has not read it yet
        total = sum(self.count(x["content"]) for x in m)
        new, est, cleared = compaction.clear_outputs(m, self.count, total, 500, keep_recent=100)
        self.assertEqual(compaction.unseen(m), [8])
        self.assertEqual(new[8]["content"], "C" * 40000)
        self.assertTrue(new[3]["content"].startswith("[Output removed"))
        self.assertTrue(new[5]["content"].startswith("[Output removed"))
        rebuilt = compaction.rebuild(new, "the summary", self.count, keep_tail=50)
        self.assertEqual([x["role"] for x in rebuilt[2:]], ["assistant", "tool"])
        self.assertEqual(rebuilt[-1]["content"], "C" * 40000)
        m.append({"role": "assistant", "content": "Done."})
        self.assertEqual(compaction.unseen(m), [])

    def test_rebuild_keeps_request_and_tail(self):
        m = self.msgs()
        new = compaction.rebuild(m, "the summary", self.count, keep_tail=2000)
        self.assertEqual(new[0]["role"], "system")
        self.assertTrue(new[1]["compact"])
        self.assertIn("the summary", new[1]["content"])
        self.assertIn("second", new[1]["content"])
        self.assertEqual(new[2]["role"], "assistant")
        again = compaction.rebuild(new, "newer summary", self.count, keep_tail=10)
        self.assertEqual(again[1]["request"], "second")
        self.assertNotIn("the summary", again[1]["content"])

    def test_fallback_summary(self):
        m = self.msgs()
        m.append({"role": "assistant", "content": call("edit_file", path="a.py", old_text="x", new_text="y")})
        m.append({"role": "tool", "content": "Edited a.py", "tool": "edit_file", "args": {"path": "a.py"}})
        text = compaction.fallback_summary(m)
        self.assertIn("- first", text)
        self.assertIn("- a.py", text)

    def test_annotate_without_metadata(self):
        m = [{"role": "system", "content": ""},
             {"role": "assistant", "content": call("grep", pattern="foo") + call("list_dir", path="src")},
             {"role": "tool", "content": "x"}, {"role": "tool", "content": "y"}]
        info = compaction.annotate(m)
        self.assertEqual(info[2][0], "grep")
        self.assertEqual(info[3], ("list_dir", {"path": "src"}))


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


class GitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve() / "repo"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.name", "Test")
        git(self.root, "config", "user.email", "test@example.com")

    def tearDown(self):
        self.tmp.cleanup()

    def test_status_diff_commit_branches(self):
        st = gitops.status(self.root)
        self.assertTrue(st["repo"])
        self.assertFalse(st["has_commits"])
        (self.root / "a.py").write_text("print(1)\n")
        (self.root / "b.py").write_text("print(2)\n")
        self.assertEqual({f["path"]: f["code"] for f in gitops.status(self.root)["files"]},
                         {"a.py": "U", "b.py": "U"})
        self.assertIn("+print(1)", gitops.diff(self.root, "a.py"))
        res = gitops.commit(self.root, "Add a", ["a.py"])
        self.assertEqual(res["subject"], "Add a")
        st = gitops.status(self.root)
        self.assertEqual([(f["path"], f["code"]) for f in st["files"]], [("b.py", "U")])
        (self.root / "a.py").write_text("print(10)\n")
        st = gitops.status(self.root)
        self.assertEqual({f["path"]: f["code"] for f in st["files"]}, {"a.py": "M", "b.py": "U"})
        d = gitops.diff(self.root)
        self.assertIn("-print(1)", d)
        self.assertIn("+print(2)", d)
        gitops.commit(self.root, "Update everything")
        self.assertEqual(gitops.status(self.root)["files"], [])
        self.assertEqual([c["subject"] for c in gitops.log(self.root)], ["Update everything", "Add a"])
        gitops.switch(self.root, "feature", create=True)
        self.assertEqual(gitops.current_branch(self.root), "feature")
        self.assertEqual({b["name"] for b in gitops.branches(self.root)}, {"main", "feature"})
        (self.root / "a.py").unlink()
        self.assertEqual(gitops.status(self.root)["files"][0]["code"], "D")
        gitops.commit(self.root, "Remove a", ["a.py"])
        self.assertFalse(gitops.status(self.root)["files"])
        with self.assertRaises(gitops.GitError):
            gitops.switch(self.root, "bad name")
        with self.assertRaises(gitops.GitError):
            gitops.commit(self.root, "  ")
        with self.assertRaises(gitops.GitError):
            gitops.push(self.root)        # no remote

    def test_not_a_repo(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(gitops.status(d), {"repo": False})
            self.assertIsNone(gitops.current_branch(d))
            gitops.init(d)
            self.assertTrue(gitops.status(d)["repo"])

    def test_clean_message(self):
        self.assertEqual(gitops.clean_message('```\nFix bug in parser\n```'), "Fix bug in parser")
        self.assertEqual(gitops.clean_message('Commit message: "Add tests"'), "Add tests")
        self.assertEqual(gitops.clean_message("Add x\n\nBecause y."), "Add x\n\nBecause y.")


class ExplorerTest(unittest.TestCase):
    def test_listing_with_git_status_and_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            root = str(Path(d).resolve())
            git(root, "init", "-q")
            git(root, "config", "user.name", "T")
            git(root, "config", "user.email", "t@example.com")
            Path(root, ".gitignore").write_text("build/\n")
            Path(root, "src").mkdir()
            Path(root, "src", "m.py").write_text("x = 1\n")
            Path(root, "build").mkdir()
            Path(root, "build", "out.bin").write_bytes(b"\0\1")
            git(root, "add", ".")
            git(root, "commit", "-qm", "init")
            Path(root, "src", "m.py").write_text("x = 2\n")
            Path(root, "new.txt").write_text("hi\n")
            explorer.forget(root)
            listing = {e["name"]: e for e in explorer.list_dir(root)["entries"]}
            self.assertNotIn(".git", listing)
            self.assertTrue(listing["build"]["ignored"])
            self.assertEqual(listing["src"]["git"], "M")
            self.assertEqual(listing["new.txt"]["git"], "U")
            self.assertEqual(explorer.list_dir(root, "src")["entries"][0]["git"], "M")
            self.assertEqual(explorer.read_file(root, "src/m.py")["content"], "x = 2\n")
            self.assertTrue(explorer.read_file(root, "build/out.bin")["binary"])
            with self.assertRaises(ValueError):
                explorer.list_dir(root, "../")
            with self.assertRaises(ValueError):
                explorer.read_file(root, "../../etc/passwd")


if __name__ == "__main__":
    unittest.main()
