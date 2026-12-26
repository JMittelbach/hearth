"""The service's front door, the tools' path rules, the OS sandbox and its escalation."""
import http.client
import json
import os
import stat
import tempfile
import threading
import unittest
from pathlib import Path

from kopernikus import agent as agent_mod
from kopernikus import config, sandbox, server, store
from kopernikus.agents import AgentStore
from kopernikus.tools import Workspace, run_tool

from tests.test_features import FakeEngine, HubCase, call

HAS_SANDBOX = sandbox.kind() is not None


class ServerAccessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self._old = (config.HOME, config.SESSIONS_DIR, config.ATTACH_DIR, config.CONFIG_FILE)
        config.HOME, config.SESSIONS_DIR, config.ATTACH_DIR = base, base / "sessions", base / "att"
        config.CONFIG_FILE = base / "config.json"      # never the real settings
        engine = FakeEngine([])
        engine.status = lambda: {"state": "ready"}
        cfg = dict(config.DEFAULTS, notify=False, auto_title=False)

        class Srv(server.Server):
            def __init__(self):
                self.cfg = cfg
                self.token = config.token()
                self.engine = engine
                self.downloads = server.models.Downloads()
                self.hub = agent_mod.Hub(engine, cfg, AgentStore(base / "agents.json"))
                server.ThreadingHTTPServer.__init__(self, ("127.0.0.1", 0), server.Handler)

        self.srv = Srv()
        self.port = self.srv.server_port
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        config.HOME, config.SESSIONS_DIR, config.ATTACH_DIR, config.CONFIG_FILE = self._old
        self.tmp.cleanup()

    def req(self, method, path, headers=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": host or f"127.0.0.1:{self.port}", **(headers or {})}
        c.request(method, path, headers=h)
        r = c.getresponse()
        r.read()
        c.close()
        return r

    def test_local_clients_need_no_token(self):
        r = self.req("GET", "/api/status")
        self.assertEqual(r.status, 200)
        self.assertEqual(self.req("GET", "/api/sessions",
                                  {"Origin": f"http://127.0.0.1:{self.port}"}).status, 200)

    def test_vscode_webviews_need_the_token(self):
        web = {"Origin": "vscode-webview://abc123"}
        self.assertEqual(self.req("GET", "/api/sessions", web).status, 403)
        self.assertEqual(self.req("GET", "/api/sessions", {**web, "X-Kopernikus-Token": "nope"}).status, 403)
        token = self.srv.token
        self.assertEqual(self.req("GET", "/api/sessions", {**web, "X-Kopernikus-Token": token}).status, 200)
        self.assertEqual(self.req("GET", f"/api/sessions?token={token}", web).status, 200)
        pre = self.req("OPTIONS", "/api/sessions", {**web, "Access-Control-Request-Method": "PATCH"})
        self.assertEqual(pre.status, 204)
        self.assertIn("X-Kopernikus-Token", pre.getheader("Access-Control-Allow-Headers"))
        self.assertIn("X-Filename", pre.getheader("Access-Control-Allow-Headers"))

    def post(self, path, body):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", path, body=json.dumps(body), headers={
            "Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}"})
        r = c.getresponse()
        data = json.loads(r.read() or b"{}")
        c.close()
        return r.status, data

    def test_new_files_only_inside_known_projects(self):
        with tempfile.TemporaryDirectory() as d:
            proj, other = Path(d, "proj"), Path(d, "other")
            proj.mkdir()
            other.mkdir()
            status, data = self.post("/api/files", {"root": str(other), "path": "x.txt"})
            self.assertEqual(status, 400)
            self.assertIn("Unknown project", data["error"])
            self.srv.hub.create(str(proj.resolve()))
            status, data = self.post("/api/files", {"root": str(proj), "path": "../other/x.txt"})
            self.assertEqual(status, 400)
            self.assertFalse(Path(other, "x.txt").exists())
            status, data = self.post("/api/files", {"root": str(proj), "path": "src/x.txt"})
            self.assertEqual(status, 201, data)
            self.assertTrue(Path(proj, "src", "x.txt").is_file())

    def test_foreign_pages_and_hosts_are_refused(self):
        self.assertEqual(self.req("GET", "/api/sessions", {"Origin": "https://evil.example"}).status, 403)
        self.assertEqual(self.req("GET", "/api/sessions", host=f"evil.example:{self.port}").status, 403)
        self.assertEqual(self.req("OPTIONS", "/api/sessions", {"Origin": "https://evil.example"}).status, 403)

    def test_page_cannot_be_framed_and_token_is_private(self):
        r = self.req("GET", "/")
        self.assertEqual(r.getheader("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'", r.getheader("Content-Security-Policy"))
        mode = stat.S_IMODE(os.stat(Path(self.tmp.name) / "token").st_mode)
        self.assertEqual(mode, 0o600)
        self.assertEqual(config.token(), self.srv.token)     # stable across restarts


class ToolSafetyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.root = base / "project"
        (self.root / ".git" / "hooks").mkdir(parents=True)
        self.outside = base / "outside.txt"
        self.outside.write_text("keep me\n")
        self.ws = Workspace(str(self.root))

    def tearDown(self):
        self.tmp.cleanup()

    def test_edit_tools_never_write_into_git(self):
        for path in (".git/hooks/pre-commit", ".git/config", "sub/.git/config"):
            r = run_tool(self.ws, "write_file", {"path": path, "content": "#!/bin/sh\ntouch x\n"})
            self.assertFalse(r.ok, path)
            self.assertIn(".git", r.content)
        self.assertFalse((self.root / ".git" / "hooks" / "pre-commit").exists())
        self.assertTrue(run_tool(self.ws, "write_file", {"path": ".gitignore", "content": "x\n"}).ok)

    def test_edit_tools_refuse_hard_links(self):
        os.link(self.outside, self.root / "rc")
        r = run_tool(self.ws, "edit_file", {"path": "rc", "old_text": "keep me", "new_text": "owned"})
        self.assertFalse(r.ok)
        self.assertEqual(self.outside.read_text(), "keep me\n")

    def test_edit_tools_refuse_symlinks_out(self):
        (self.root / "link").symlink_to(self.outside)
        r = run_tool(self.ws, "write_file", {"path": "link", "content": "owned"})
        self.assertFalse(r.ok)
        self.assertEqual(self.outside.read_text(), "keep me\n")

    def test_read_file_output_is_capped(self):
        (self.root / "big.csv").write_text("\n".join("x" * 100 for _ in range(1400)))
        r = run_tool(self.ws, "read_file", {"path": "big.csv"})
        self.assertLess(len(r.content), 45_000)
        self.assertIn("of 1400. Use start_line/end_line for more.", r.content)

    def test_grep_path_is_never_an_option(self):
        (self.root / "evil.sh").write_text(f"touch {self.root}/marker\n")
        run_tool(self.ws, "grep", {"pattern": "x", "path": "--pre=sh"})
        self.assertFalse((self.root / "marker").exists())

    @unittest.skipUnless(HAS_SANDBOX, "no OS sandbox here")
    def test_write_sandbox_confines_commands_to_the_project(self):
        probe = Path.home() / ".kopernikus_sandbox_probe"
        try:
            r = run_tool(self.ws, "run_command", {"command": f"echo x > {probe}; echo ok > in.txt"},
                         sandbox="write")
            self.assertFalse(probe.exists())
            self.assertTrue((self.root / "in.txt").exists())
            self.assertTrue(r.display.get("sandbox_blocked") is None)   # last command succeeded
            r = run_tool(self.ws, "run_command", {"command": f"echo x > {probe}"}, sandbox="write")
            self.assertTrue(r.display.get("sandbox_blocked"))
            r = run_tool(self.ws, "run_command", {"command": "echo x > .git/hooks/pre-commit"},
                         sandbox="write")
            self.assertTrue(r.display.get("sandbox_blocked"))
        finally:
            probe.unlink(missing_ok=True)

    @unittest.skipUnless(HAS_SANDBOX, "no OS sandbox here")
    def test_read_sandbox_allows_no_writes(self):
        r = run_tool(self.ws, "run_command", {"command": "ls && echo x > in.txt"}, sandbox="read")
        self.assertFalse((self.root / "in.txt").exists())
        self.assertTrue(r.display.get("sandbox_blocked"))
        r = run_tool(self.ws, "run_command", {"command": "ls -a"}, sandbox="read")
        self.assertIn(".git", r.content)


@unittest.skipUnless(HAS_SANDBOX, "no OS sandbox here")
class EscalationTest(HubCase):
    def run_blocked(self, decision):
        probe = Path.home() / ".kopernikus_sandbox_probe2"
        probe.unlink(missing_ok=True)
        self.addCleanup(probe.unlink, missing_ok=True)
        (self.ws / "w.py").write_text(f"open({str(probe)!r}, 'w').write('x')\n")
        hub = self.hub([call("run_command", command="python3 w.py"), "Done."])
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "run it")
        self.wait_for(lambda: any(it.get("status") == "approval" for it in s.items))
        tool = next(it for it in s.items if it["type"] == "tool")
        self.assertIn("sandbox", " ".join(tool["reasons"]))
        self.assertFalse(probe.exists())
        hub.approve(s.id, tool["id"], decision)
        self.wait_idle(hub, s.id)
        return s, probe

    def test_declined_escalation_tells_the_model(self):
        s, probe = self.run_blocked("deny")
        self.assertFalse(probe.exists())
        out = [m["content"] for m in s.messages if m["role"] == "tool"][0]
        self.assertIn("sandbox blocked", out)

    def test_allowed_escalation_runs_without_sandbox(self):
        s, probe = self.run_blocked("allow")
        self.assertTrue(probe.exists())


class DeletedChatTest(HubCase):
    def test_deleted_chat_stays_deleted_while_tidying(self):
        hub = self.hub([call("read_file", path="big.txt"), "Read it."],
                       max_context=8192, tidy_delay=0)
        gate, entered = threading.Event(), threading.Event()

        def prewarm(key, messages, tools, thinking=False, effort=None):
            entered.set()
            gate.wait(5)
            return True
        self.engine.prewarm = prewarm
        (self.ws / "big.txt").write_text("\n".join("z" * 70 + str(i) for i in range(300)))
        s = hub.create(str(self.ws))
        s.settings["approval"] = "all"
        hub.send(s.id, "read big.txt")
        self.wait_idle(hub, s.id)
        self.assertTrue(entered.wait(5))
        hub.delete(s.id)
        gate.set()
        self.wait_for(lambda: not hub._tidying)
        self.assertFalse(s.path.exists())
        self.assertNotIn(s.id, [x.id for x in hub.list()] if hasattr(hub, "list") else [])
        self.assertEqual(s.compactions, 0)


class StuckCompactionTest(HubCase):
    def test_summary_works_when_unread_output_is_larger_than_the_window(self):
        from kopernikus.engine import ContextFull

        class Tight(FakeEngine):
            def generate(self, sid, messages, tools, opts, on_text, should_stop):
                n = self._n(messages)
                if n > 8192:
                    raise ContextFull(n, 8192)
                return super().generate(sid, messages, tools, opts, on_text, should_stop)

        hub = self.hub([])
        hub.engine = self.engine = Tight([])
        s = hub.create(str(self.ws))
        hub.cfg["max_context"] = 8192
        msgs = [s.messages[0]]
        for k in range(20):
            msgs += [{"role": "user", "content": f"question {k} " + "q" * 1000},
                     {"role": "assistant", "content": f"answer {k} " + "a" * 1000}]
        msgs += [{"role": "assistant", "content": call("read_file", path="data.csv")},
                 {"role": "tool", "content": "row\n" * 9000, "tool": "read_file",
                  "args": {"path": "data.csv"}}]
        plan = hub._plan_compaction(s, msgs, lambda: False, 0)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["mode"], "summary")
        self.assertLess(plan["after"], 8192)
        self.assertIn("question 19", plan["summary"])     # the fallback summary kept the requests


class StopDuringImageTest(HubCase):
    def setUp(self):
        super().setUp()
        self._old_att = config.ATTACH_DIR
        config.ATTACH_DIR = Path(self.tmp.name) / "attachments"

    def tearDown(self):
        config.ATTACH_DIR = self._old_att
        super().tearDown()

    def test_stop_while_reading_an_image_keeps_every_message(self):
        from kopernikus.engine import Cancelled
        from tests.test_features import PNG
        hub = self.hub(["Answer."])
        started, release = threading.Event(), threading.Event()

        def describe(paths, text="", should_stop=None, priority=0):
            started.set()
            release.wait(5)
            if should_stop and should_stop():
                raise Cancelled()
            return "a picture"
        self.engine.describe_images = describe
        s = hub.create(str(self.ws))
        a = hub.save_attachment(s.id, PNG, "image/png", "one.png")
        hub.send(s.id, "look at this", attachments=[a["id"]])
        self.assertTrue(started.wait(5))
        hub.send(s.id, "and this too", mode="steer")
        hub.stop(s.id)
        release.set()
        self.wait_idle(hub, s.id)
        users = [m["content"] for m in s.messages if m["role"] == "user"]
        self.assertIn("look at this", users[0])
        self.assertIn("stopped before this image was read", users[0])
        self.assertTrue(any("and this too" in u for u in users) or
                        any(q["text"] == "and this too" for q in s.queue))


class SaveOrderTest(HubCase):
    def test_older_state_never_overwrites_newer(self):
        hub = self.hub([])
        s = hub.create(str(self.ws))
        s.title = "new"
        s.save(store.dump({"id": s.id}, {"title": "new"}), version=5)
        s.save(store.dump({"id": s.id}, {"title": "old"}), version=3)
        self.assertEqual(store.read(s.path)["title"], "new")


if __name__ == "__main__":
    unittest.main()
