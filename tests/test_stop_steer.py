"""Stop always stops, "Send now" is read right away, and dictation's bookkeeping."""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from kopernikus import config, dictation
from tests.test_features import HubCase, call


class StopTest(HubCase):
    def test_stop_without_a_run_says_nothing_runs(self):
        hub = self.hub([])
        s = hub.create(str(self.ws))
        self.assertEqual(hub.stop(s.id), {"running": False})

    def test_stop_ends_a_long_command_at_once(self):
        hub = self.hub([call("run_command", command="sleep 30"), "Stopped, as you asked."])
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "wait a while")
        self.wait_for(lambda: any(it.get("status") == "running" for it in s.items))
        t0 = time.time()
        self.assertEqual(hub.stop(s.id), {"running": False})
        self.assertLess(time.time() - t0, 3)
        tool = next(it for it in s.items if it["type"] == "tool")
        self.assertTrue(tool["detail"].startswith("Stopped"))
        self.assertEqual(s.items[0]["outcome"], "stopped")

    def test_a_step_that_does_not_listen_is_let_go(self):
        hub = self.hub(["Late answer."])
        s = hub.create(str(self.ws))
        stuck = threading.Event()
        real = self.engine.generate

        def deaf(sid, messages, tools, opts, on_text, should_stop):
            stuck.set()
            release.wait(10)                 # ignores should_stop, like a hung call
            return real(sid, messages, tools, opts, on_text, should_stop)
        release = threading.Event()
        self.engine.generate = deaf
        hub.send(s.id, "hello")
        self.wait_for(stuck.is_set)
        hub.send(s.id, "queued meanwhile")
        r = hub.stop(s.id, wait=0.3)
        self.assertEqual(r, {"running": False, "forced": True})
        self.assertNotIn(s.id, hub._runs)
        self.assertEqual(s.items[0]["outcome"], "stopped")
        self.assertIn("did not respond", s.items[-1]["text"])
        snap = hub.snapshot(s.id)
        self.assertEqual(snap["run"], {"state": "idle"})
        self.assertEqual([q["text"] for q in s.queue], ["queued meanwhile"])   # kept, not lost
        hub.queue_action(s.id, s.queue[0]["id"], "remove")
        # a new message works at once, and the old thread waking up later changes nothing
        self.engine.generate = real
        hub.send(s.id, "next question")
        self.wait_idle(hub, s.id)
        seq = hub.channel(s.id).seq
        n_items, n_msgs = len(s.items), len(s.messages)
        release.set()
        time.sleep(0.5)
        self.assertEqual((len(s.items), len(s.messages)), (n_items, n_msgs))
        self.assertEqual(hub.channel(s.id).seq, seq)
        self.assertNotIn(s.id, hub._runs)


class SteerTest(HubCase):
    def test_send_now_ends_a_long_command_and_is_read_next(self):
        hub = self.hub([call("run_command", command="sleep 30"), "Okay, the other thing."])
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "wait a while")
        self.wait_for(lambda: any(it.get("status") == "running" for it in s.items))
        t0 = time.time()
        hub.send(s.id, "never mind, do the other thing", mode="steer")
        self.wait_idle(hub, s.id)
        self.assertLess(time.time() - t0, 5)
        second = self.engine.calls[1]["messages"]
        self.assertEqual(second[-1], {"role": "user", "content": "never mind, do the other thing"})
        self.assertEqual(second[-2]["role"], "tool")
        self.assertEqual(self.texts(s, "assistant")[-1], "Okay, the other thing.")
        self.assertEqual(s.queue, [])

    def test_send_now_from_the_queue_interrupts_too(self):
        hub = self.hub([call("run_command", command="sleep 30"), "Done with the follow-up."])
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "wait a while")
        self.wait_for(lambda: any(it.get("status") == "running" for it in s.items))
        q = hub.send(s.id, "follow-up")["queued"]
        time.sleep(0.2)
        self.assertIn(s.id, hub._runs)       # queued only: the command goes on
        hub.queue_action(s.id, q, "send")
        self.wait_idle(hub, s.id, timeout=5)
        self.assertEqual(self.engine.calls[1]["messages"][-1]["content"], "follow-up")

    def test_send_now_answers_a_waiting_approval(self):
        hub = self.hub([call("run_command", command="rm -rf build"), "Fine, I will not."])
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "clean up")
        self.wait_for(lambda: any(it.get("status") == "approval" for it in s.items))
        hub.send(s.id, "do not delete anything", mode="steer")
        self.wait_idle(hub, s.id)
        tool = next(it for it in s.items if it["type"] == "tool")
        self.assertEqual(tool["status"], "denied")
        second = self.engine.calls[1]["messages"]
        self.assertEqual(second[-1]["content"], "do not delete anything")
        self.assertIn("new message", second[-2]["content"])


class DictationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._home = config.HOME
        config.HOME = Path(self.tmp.name)

    def tearDown(self):
        config.HOME = self._home
        self.tmp.cleanup()

    def test_status_outside_macos(self):
        with mock.patch.object(dictation.sys, "platform", "linux"):
            self.assertFalse(dictation.status()["available"])

    def run_fake(self, lines, stop_lines=()):
        """A launcher that plays the helper: writes `lines`, and `stop_lines` once stopped."""
        written = {}

        def launch(out, lang):
            written["out"], written["lang"] = out, lang
            out.write_text("".join(json.dumps(x) + "\n" for x in lines))
        d = dictation.Dictation(launcher=launch)
        with mock.patch.object(dictation, "built", return_value=True):
            did = d.start("de-DE; rm")["id"]
        return d, did, written

    def test_partial_then_final_text(self):
        d, did, w = self.run_fake([{"pid": 999999}, {"state": "listening", "on_device": True},
                                   {"partial": "zähl die"}])
        self.assertEqual(w["lang"], "de-DErm")            # only letters, digits, - and _
        st = d.state(did)
        self.assertEqual((st["state"], st["text"], st["final"]), ("listening", "zähl die", False))
        with open(w["out"], "a") as f:
            f.write(json.dumps({"final": "zähl die Wörter"}) + "\n" + json.dumps({"state": "done"}) + "\n")
        st = d.state(did)
        self.assertEqual((st["state"], st["text"], st["final"]), ("done", "zähl die Wörter", True))
        self.assertFalse(w["out"].exists())               # nothing said stays on disk
        self.assertEqual(d.state(did)["text"], "zähl die Wörter")

    def test_errors_reach_the_page(self):
        d, did, _ = self.run_fake([{"pid": 999999}, {"error": "No microphone", "code": "mic_denied"},
                                   {"state": "done"}])
        st = d.state(did)
        self.assertEqual((st["state"], st["code"]), ("error", "mic_denied"))

    def test_stop_never_signals_a_stranger(self):
        d, did, _ = self.run_fake([{"pid": os.getppid()}, {"state": "listening"}])
        with mock.patch.object(dictation.os, "kill") as kill:
            d.state(did)
            d.stop(did)
        kill.assert_not_called()
        self.assertFalse(dictation._is_helper(1))
        self.assertFalse(dictation._is_helper(os.getpid()))

    def test_a_helper_that_never_starts_times_out(self):
        d, did, _ = self.run_fake([])
        d._cur["t0"] -= dictation.START_SECONDS + 1
        st = d.state(did)
        self.assertEqual((st["state"], st["code"]), ("error", "timeout"))

    def test_unknown_id(self):
        d = dictation.Dictation(launcher=lambda out, lang: None)
        with self.assertRaises(KeyError):
            d.state("nope")


if __name__ == "__main__":
    unittest.main()
