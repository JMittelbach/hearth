"""Queue, steering, approvals, compaction, agents, git and the file explorer."""
import os
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path

from kopernikus import agent as agent_mod
from kopernikus import compaction, config, explorer, gitops
from kopernikus.agents import AgentStore, is_due, next_run
from kopernikus.engine import NeedsCompaction, cut_repeats, loop_period


def call(name, **params):
    body = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in params.items())
    return f"<tool_call>\n<function={name}>\n{body}</function>\n</tool_call>"


SUMMARY = ("## Goal\nFix the parser.\n\n## User instructions\n- keep it small\n\n## Done so far\n"
           "Read the files and found the bug in parse().\n\n## Key facts\nparse() in src/p.py\n\n"
           "## Open work\nWrite the fix.\n\n## Next step\nEdit src/p.py.")


class FakeEngine:
    """Scripted stand-in for the MLX engine. Tokens are counted as characters / 4."""
    state = "ready"
    can_think = True
    busy_flag = False      # pretend another job is queued (background work gives way)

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
        finish = "stop"
        if isinstance(raw, tuple):        # (text, finish reason)
            raw, finish = raw
        on_text(raw)
        return {"text": raw, "finish_reason": finish, "stopped": should_stop(),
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

    def others_waiting(self):
        return self.busy_flag

    def prewarm(self, key, messages, tools, thinking=False, effort=None):
        self.prewarmed = (key, [dict(m) for m in messages])
        return not self.busy_flag

    def warm(self, messages=None, tools=None, effort=None):
        self.warmed = messages

    def describe_images(self, paths, text="", should_stop=None, priority=0):
        self.described = list(paths)
        return "A screenshot of a ZeroDivisionError in calc.py."


class HubCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self._old = config.SESSIONS_DIR
        config.SESSIONS_DIR = base / "sessions"
        self.ws = base / "project"
        self.ws.mkdir()
        (self.ws / "app.py").write_text("def add(a, b):\n    return a - b\n")
        self.cfg = dict(config.DEFAULTS, notify=False, auto_title=False)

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

    def test_steer_ends_the_current_reply_and_is_read_next(self):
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
        # the reply that was cut short never got to run its tool call
        self.assertEqual(second[-2]["role"], "assistant")
        self.assertFalse(any(it["type"] == "tool" for it in s.items))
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


class TitleTest(HubCase):
    def wait_for(self, cond, timeout=5):
        t0 = time.time()
        while time.time() - t0 < timeout and not cond():
            time.sleep(0.02)
        return cond()

    def test_model_names_the_chat_after_the_first_turn(self):
        hub = self.hub(["The add function subtracted; it adds now.", '"Fix the add function."'],
                       auto_title=True)
        s = hub.create(str(self.ws))
        hub.send(s.id, "The tests fail. Find the bug, fix it and run the tests to make sure they pass.")
        self.wait_idle(hub, s.id)
        self.assertTrue(self.wait_for(lambda: s.title == "Fix the add function"), s.title)
        prompt = self.engine.calls[-1]["messages"][-1]["content"]
        self.assertIn("The tests fail.", prompt)
        self.assertIn("it adds now", prompt)
        self.assertEqual(self.engine.calls[-1]["opts"]["priority"], agent_mod.BACKGROUND)
        # named once: later turns keep the title
        hub.send(s.id, "Thanks!")
        self.wait_idle(hub, s.id)
        time.sleep(0.2)
        self.assertEqual(s.title, "Fix the add function")

    def test_a_title_the_user_set_stays(self):
        hub = self.hub(["Done.", "Model title"], auto_title=True)
        s = hub.create(str(self.ws))
        hub.update(s.id, title="My own name")
        hub.send(s.id, "Explain app.py")
        self.wait_idle(hub, s.id)
        time.sleep(0.3)
        self.assertEqual(s.title, "My own name")
        self.assertEqual(len(self.engine.calls), 1)       # nobody asked the model for a title

    def test_naming_gives_way_when_the_model_is_needed(self):
        hub = self.hub(["Done.", "Model title"], auto_title=True)
        self.engine.busy_flag = True                       # someone else is waiting for the model
        s = hub.create(str(self.ws))
        hub.send(s.id, "Explain app.py")
        self.wait_idle(hub, s.id)
        time.sleep(0.3)
        self.assertEqual(s.title, "Explain app.py")
        self.assertNotIn(s.id, hub._titled)                # tried again after the next turn

    def test_a_declined_turn_still_names_the_chat(self):
        hub = self.hub([call("run_command", command="rm -rf build"), "Clean up the build folder"],
                       auto_title=True)
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "please get rid of the build folder, it is huge and we never use it")
        self.wait_for(lambda: any(it.get("status") == "approval" for it in s.items))
        tool = next(it for it in s.items if it.get("status") == "approval")
        hub.approve(s.id, tool["id"], "deny")
        self.wait_idle(hub, s.id)
        self.assertTrue(self.wait_for(lambda: s.title == "Clean up the build folder"), s.title)

    def test_clean_title(self):
        self.assertEqual(agent_mod.clean_title('Title: "Fix the add function."\nMore text'), "Fix the add function")
        self.assertEqual(agent_mod.clean_title("**Explain the build script**"), "Explain the build script")
        self.assertEqual(agent_mod.clean_title("\n\n"), "")
        self.assertEqual(agent_mod.clean_title("I'll look at the project structure first and then fix it."), "")
        self.assertEqual(agent_mod.clean_title("<tool_call>"), "")
        self.assertEqual(agent_mod.first_line_title("x" * 70 + "\nsecond"), "x" * 60 + "…")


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
        # like Codex: "no" ends the turn and the user says what to do instead
        self.assertEqual(len(self.engine.calls), 1)
        self.assertEqual(s.items[0]["outcome"], "declined")
        self.assertEqual(s.items[-1]["type"], "notice")
        self.assertIn("declined", s.messages[-1]["content"])
        hub.send(s.id, "keep the folder, just list it")
        self.wait_idle(hub, s.id)
        self.assertEqual(self.engine.calls[1]["messages"][-1]["content"], "keep the folder, just list it")
        self.assertIn("stopped the turn", self.engine.calls[1]["messages"][-2]["content"])

    def test_skip_declines_and_lets_the_model_go_on(self):
        hub = self.hub([call("run_command", command="rm -rf build"), call("run_command", command="rm -rf dist"),
                        "Okay, I left them."])
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "clean up")
        seen = set()
        t0 = time.time()
        while s.id in hub._runs and time.time() - t0 < 5:
            for it in list(s.items):
                if it.get("status") == "approval" and it["id"] not in seen:
                    seen.add(it["id"])
                    hub.approve(s.id, it["id"], "skip")
            time.sleep(0.02)
        self.wait_idle(hub, s.id)
        self.assertEqual(len(seen), 2)
        self.assertEqual(s.items[0]["outcome"], "done")
        self.assertIn("Continue without it", self.engine.calls[1]["messages"][-1]["content"])
        with self.assertRaises(ValueError):
            hub.approve(s.id, "x", "maybe")

    def test_declining_skips_the_rest_of_the_step(self):
        hub = self.hub([call("run_command", command="rm -rf build") + "\n" + call("run_command", command="ls")])
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "clean up")
        self.wait_for(lambda: any(it.get("status") == "approval" for it in s.items))
        tool = next(it for it in s.items if it.get("status") == "approval")
        hub.approve(s.id, tool["id"], "deny")
        self.wait_idle(hub, s.id)
        tools = [it for it in s.items if it.get("type") == "tool"]
        self.assertEqual([t.get("detail") for t in tools], ["Declined", "Skipped"])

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
        # automatic compaction is invisible: no items, only the counter moves
        self.assertEqual([it["type"] for it in s.items],
                         ["user", "tool", "tool", "tool", "assistant"])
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
        self.assertGreaterEqual(s.compactions, 1)
        self.assertFalse([it for it in s.items if it["type"] not in ("user", "assistant")])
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
        note = [it for it in s.items if it["type"] == "notice"][-1]
        self.assertIn("Context compacted", note["text"])
        self.assertEqual(s.compactions, 1)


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
        self.assertIn("autonomous agent", s.messages[1]["content"])
        self.assertEqual(s.messages[0]["content"], agent_mod.SYSTEM_PROMPT)
        self.assertEqual(self.engine.calls[0]["opts"]["priority"], 1)

    def test_agent_waits_for_guarded_action(self):
        hub = self.hub([call("run_command", command="rm app.py"), "Report: skipped deleting."])
        a = hub.agents.create({"name": "Cleaner", "instructions": "Clean", "workspace": str(self.ws)})
        s = hub.run_agent(a["id"])
        self.wait_for(lambda: s.status == "waiting")
        tool = next(it for it in s.items if it.get("status") == "approval")
        hub.approve(s.id, tool["id"], "deny")
        self.wait_idle(hub, s.id)
        self.assertEqual(s.status, "declined")
        self.assertEqual(hub.agents.get(a["id"])["last_status"], "declined")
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

    def test_rebuild_keeps_unread_results_before_a_follow_up(self):
        m = self.msgs()[:6] + [{"role": "user", "content": "continue"}]   # paused, then "continue"
        self.assertEqual(compaction.unseen(m), [5])
        new = compaction.rebuild(m, "the summary", self.count, keep_tail=50)
        self.assertEqual([x["role"] for x in new[2:]], ["assistant", "tool", "user"])
        self.assertEqual(new[3]["content"], "B" * 4000)
        self.assertEqual(new[1]["request"], "first")
        self.assertEqual(new[-1]["content"], "continue")

    def test_fallback_summary_skips_the_environment(self):
        m = [{"role": "system", "content": "sys"},
             {"role": "user", "content": "<environment>\n" + "x" * 400 + "\n</environment>\n\nfix the parser",
              "env": "<environment>...</environment>", "text": "fix the parser"}]
        self.assertIn("fix the parser", compaction.fallback_summary(m))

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

    def repo(self, d):
        root = str(Path(d).resolve())
        git(root, "init", "-q")
        git(root, "config", "user.name", "T")
        git(root, "config", "user.email", "t@example.com")
        return root

    def test_compact_folders_and_folder_colors_like_vs_code(self):
        with tempfile.TemporaryDirectory() as d:
            root = self.repo(d)
            Path(root, "doc", "manuscript").mkdir(parents=True)
            Path(root, "doc", "manuscript", "main.tex").write_text("x\n")
            Path(root, "mixed").mkdir()
            Path(root, "mixed", "a.py").write_text("a\n")
            Path(root, "mixed", "b.py").write_text("b\n")
            git(root, "add", ".")
            git(root, "commit", "-qm", "init")
            Path(root, "doc", "manuscript", "figure.pdf").write_text("%PDF\n")   # untracked only
            Path(root, "mixed", "a.py").write_text("a2\n")                      # modified ...
            Path(root, "mixed", "c.py").write_text("c\n")                       # ... and untracked
            explorer.forget(root)
            listing = {e["name"]: e for e in explorer.list_dir(root)["entries"]}
            self.assertEqual(listing["doc"]["chain"], ["manuscript"])        # shown as doc / manuscript
            self.assertEqual(listing["doc"]["git"], "U")
            self.assertEqual(listing["mixed"]["git"], "M")                   # the more important change wins
            self.assertNotIn("chain", listing["mixed"])
            inner = {e["name"]: e["git"] for e in explorer.list_dir(root, "doc/manuscript")["entries"]}
            self.assertEqual(inner, {"figure.pdf": "U", "main.tex": None})

    def test_new_files_and_folders(self):
        with tempfile.TemporaryDirectory() as d:
            root = self.repo(d)
            self.assertEqual(explorer.create(root, "notes/todo.md", False), {"path": "notes/todo.md", "dir": False})
            self.assertTrue(Path(root, "notes", "todo.md").is_file())
            self.assertEqual(explorer.create(root, "data/raw", True), {"path": "data/raw", "dir": True})
            self.assertTrue(Path(root, "data", "raw").is_dir())
            for bad in ("", "a/../../b", "../x", ".git/hooks/x", "notes/todo.md", "a/ b", "x\x01"):
                with self.assertRaises(ValueError, msg=bad):
                    explorer.create(root, bad, False)
            self.assertFalse(Path(d).parent.joinpath("x").exists())


if __name__ == "__main__":
    unittest.main()


class SpeedFeaturesTest(HubCase):
    def test_system_prompt_is_shared_and_environment_comes_first(self):
        hub = self.hub(["Hello.", "Again."])
        s = hub.create(str(self.ws))
        hub.send(s.id, "hi")
        self.wait_idle(hub, s.id)
        hub.send(s.id, "and again")
        self.wait_idle(hub, s.id)
        self.assertEqual(s.messages[0]["content"], agent_mod.SYSTEM_PROMPT)
        first, second = [m for m in s.messages if m["role"] == "user"]
        self.assertTrue(first["content"].startswith("<environment>"))
        self.assertIn(str(self.ws.resolve()), first["content"])
        self.assertTrue(first["content"].endswith("\n\nhi"))
        self.assertEqual(second["content"], "and again")
        self.assertTrue(self.engine.calls[0]["opts"]["shared_prefix"])
        self.assertEqual(self.texts(s, "user"), ["hi", "and again"])

    def test_environment_survives_a_summary(self):
        msgs = [{"role": "system", "content": "sys"},
                {"role": "user", "content": "<environment>E</environment>\n\nfix it",
                 "env": "<environment>E</environment>", "text": "fix it"},
                {"role": "assistant", "content": "ok"}]
        out = compaction.rebuild(msgs, "## Goal\nfix", lambda t: len(t or "") // 4, 1000)
        self.assertTrue(out[1]["content"].startswith("<environment>E</environment>"))
        self.assertEqual(out[1]["env"], "<environment>E</environment>")
        self.assertEqual(out[1]["content"].count("<environment>"), 1)
        self.assertIn("fix it", out[1]["content"])

    def test_low_effort_thinks_only_on_the_first_step(self):
        hub = self.hub(["A plan.</think>\n\n" + call("list_dir", path="."), "Done."])
        s = hub.create(str(self.ws))
        hub.update(s.id, settings={"effort": "low"})
        s.settings["approval"] = "all"
        hub.send(s.id, "look")
        self.wait_idle(hub, s.id)
        o1, o2 = (c["opts"] for c in self.engine.calls)
        self.assertEqual((o1["thinking"], o1["think_budget"]), (True, 384))
        self.assertEqual((o2["thinking"], o2["think_budget"]), (False, None))

    def test_legacy_thinking_switch_maps_to_effort(self):
        self.assertEqual(config.effort_of({"thinking": True}), "high")
        self.assertEqual(config.effort_of({"thinking": False}), "off")
        self.assertEqual(config.effort_of({"effort": "medium", "thinking": True}), "medium")
        hub = self.hub([])
        s = hub.create(str(self.ws))
        hub.update(s.id, settings={"thinking": True})
        self.assertEqual(s.settings, {"effort": "high", "approval": "ask"})

    def test_large_chat_is_tidied_in_the_background(self):
        hub = self.hub([call("read_file", path="big.txt"), "Read it."],
                       max_context=8192, tidy_delay=0)
        (self.ws / "big.txt").write_text("\n".join("z" * 70 + str(i) for i in range(300)))
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "read big.txt")
        self.wait_idle(hub, s.id)
        self.wait_for(lambda: s.compactions == 1 and not hub._tidying)
        self.assertEqual(self.engine.prewarmed[0], f"{s.id}~tidy")
        self.assertEqual(self.engine.prewarmed[1], s.messages)
        self.assertEqual([it["type"] for it in s.items], ["user", "tool", "assistant"])

    def test_tidying_gives_way_to_the_user(self):
        hub = self.hub([call("read_file", path="big.txt"), "Read it.", "Next answer."],
                       max_context=8192, tidy_delay=0.3)
        (self.ws / "big.txt").write_text("\n".join("z" * 70 + str(i) for i in range(260)))
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "read big.txt")
        self.wait_idle(hub, s.id)
        before = list(s.messages)
        hub.send(s.id, "next")         # the user writes while the tidy waits to start
        self.wait_idle(hub, s.id)
        self.wait_for(lambda: not hub._tidying)
        # the answer to "next" was written with the full, untouched context
        seen = self.engine.calls[2]["messages"]
        self.assertEqual(seen[:len(before)], before)
        self.assertEqual(seen[-1]["content"], "next")
        self.assertEqual(self.texts(s, "assistant")[-1], "Next answer.")


PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
       b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x35\x81\x84"
       b"\x00\x00\x00\x00IEND\xaeB`\x82")


class AttachmentTest(HubCase):
    def setUp(self):
        super().setUp()
        self._old_att = config.ATTACH_DIR
        config.ATTACH_DIR = Path(self.tmp.name) / "attachments"

    def tearDown(self):
        config.ATTACH_DIR = self._old_att
        super().tearDown()

    def test_image_is_described_for_the_model_and_shown_to_the_user(self):
        hub = self.hub(["The list is empty, so len(xs) is 0."])
        s = hub.create(str(self.ws))
        a = hub.save_attachment(s.id, PNG, "image/png", "error shot.png")
        self.assertEqual(a["name"], "error shot.png")
        hub.send(s.id, "why does this fail?", attachments=[a["id"]])
        self.wait_idle(hub, s.id)
        user = s.items[0]
        self.assertEqual(user["images"][0]["id"], a["id"])
        self.assertEqual(user["images"][0]["name"], "error shot.png")
        self.assertEqual(user["text"], "why does this fail?")
        msg = [m for m in s.messages if m["role"] == "user"][0]
        self.assertIn("ZeroDivisionError in calc.py", msg["content"])
        self.assertTrue(msg["content"].startswith("<environment>"))
        self.assertTrue(self.engine.described[0].endswith(".png"))

    def test_image_without_text_and_bad_uploads(self):
        hub = self.hub(["I see an error."])
        s = hub.create(str(self.ws))
        with self.assertRaises(ValueError):
            hub.save_attachment(s.id, b"not an image", "image/png")
        self.assertEqual(hub.save_attachment(s.id, PNG, "application/pdf", "x.pdf")["kind"], "file")
        with self.assertRaises(ValueError):
            hub.save_attachment(s.id, b"", "text/plain", "empty.txt")
        a = hub.save_attachment(s.id, PNG, "image/png")
        hub.send(s.id, "", attachments=[a["id"]])
        self.wait_idle(hub, s.id)
        self.assertEqual(s.title, "Image")
        with self.assertRaises(agent_mod.NotFound):
            hub.attachment_path(s.id, "../../etc")
        hub.delete(s.id)
        self.assertFalse((config.ATTACH_DIR / s.id).exists())


class LoopGuardTest(HubCase):
    def test_a_reply_that_repeats_itself_is_noticed(self):
        para = "I will check the file again to be sure that the value is right. "
        looping = "Let me look at the code first.\n" + para * 60
        p = loop_period(looping)
        self.assertEqual(p, len(para))
        self.assertEqual(cut_repeats(looping, p), "Let me look at the code first.\n" + para)

    def test_ordinary_text_is_not_a_loop(self):
        lines = "".join(f"- step {i}: run the tests for module {i % 7} and read the output\n"
                        for i in range(80))
        table = "| a | b |\n|---|---|\n" + "".join(f"| {i} | {i * i} |\n" for i in range(200))
        for text in (lines, table, "short " * 10):
            self.assertEqual(loop_period(text), 0)

    def test_the_hub_stops_a_looping_reply_and_runs_no_tools(self):
        loop = "Thinking about it. " * 200
        hub = self.hub([(loop + call("list_dir", path="."), "repetition")])
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "look")
        self.wait_idle(hub, s.id)
        self.assertEqual([it["type"] for it in s.items], ["user", "assistant", "notice"])
        self.assertIn("kept repeating itself", self.texts(s, "notice")[0])
        self.assertEqual(s.items[0]["outcome"], "stopped")
        self.assertEqual(len(self.engine.calls), 1)

    def test_the_same_tool_call_is_skipped_the_third_time(self):
        same = call("read_file", path="app.py")
        hub = self.hub([same, same, same, "Done reading."])
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "read app.py")
        self.wait_idle(hub, s.id)
        tools = [it for it in s.items if it["type"] == "tool"]
        self.assertEqual([t["status"] for t in tools], ["done", "done", "denied"])
        results = [m["content"] for m in s.messages if m["role"] == "tool"]
        self.assertEqual(results[2], agent_mod.REPEAT_NOTE)
        self.assertEqual(self.texts(s, "assistant")[-1], "Done reading.")

    def test_a_changed_result_is_not_a_repeat(self):
        same = call("read_file", path="app.py")
        def edit_then(raw):
            def step(messages):
                (self.ws / "app.py").write_text(f"# {len(messages)}\n")
                return raw
            return step
        hub = self.hub([edit_then(same), edit_then(same), edit_then(same), "Done."])
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "watch app.py")
        self.wait_idle(hub, s.id)
        tools = [it for it in s.items if it["type"] == "tool"]
        self.assertEqual([t["status"] for t in tools], ["done", "done", "done"])

    def test_a_call_after_an_edit_is_not_a_repeat(self):
        # tests run again after each try at a fix, even when the try changed nothing yet
        check = call("read_file", path="app.py")
        fix = [call("write_file", path="util.py", content=f"x = {n}\n") for n in range(3)]
        hub = self.hub([check, fix[0], check, fix[1], check, fix[2], check, "Fixed."])
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "fix app.py")
        self.wait_idle(hub, s.id)
        tools = [it for it in s.items if it["type"] == "tool"]
        self.assertEqual([t["status"] for t in tools], ["done"] * 7)

    def test_a_model_that_keeps_repeating_a_call_is_stopped(self):
        same = call("list_dir", path=".")
        hub = self.hub([same] * 10)
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "list")
        self.wait_idle(hub, s.id)
        tools = [it for it in s.items if it["type"] == "tool"]
        self.assertEqual(len(tools), 2 + agent_mod.MAX_REPEATS)
        self.assertIn("same tool call", self.texts(s, "notice")[-1])
        self.assertEqual(s.items[0]["outcome"], "stopped")
