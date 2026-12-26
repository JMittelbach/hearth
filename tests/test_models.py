"""Model catalog, downloads and the engine's handling of different model families."""
import json
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from kopernikus import agent as agent_mod
from kopernikus import config, models, server
from kopernikus.agents import AgentStore
from kopernikus.engine import Cancelled, Engine, NotDownloaded, model_capabilities
from tests.test_features import FakeEngine

QWEN4_TEMPLATE = """{%- set reasoning_effort = reasoning_effort | default(none) -%}
{%- if reasoning_effort is not none and reasoning_effort not in ('xhigh', 'high', 'low', 'off') -%}
{{- raise_exception('Unexpected reasoning effort') -}}{%- endif -%}<think>"""


def fake_worker(script: str):
    """A download command that runs `script` instead of talking to Hugging Face."""
    code = textwrap.dedent(script)
    return lambda repo: [sys.executable, "-c", code, repo]


class CatalogTest(unittest.TestCase):
    def test_uncensored_models_only_when_asked_for(self):
        unc = [m for m in models.CATALOG if m.get("uncensored")]
        self.assertGreaterEqual(len(unc), 4)
        for short in ("qwen4", "9b", "qwen3.6-35b", "qwen", "27b", "coder"):
            self.assertFalse(models.entry(models.resolve(short, 48.0)).get("uncensored"), short)
        self.assertEqual(models.resolve("qwen4-uncensored", 48.0),
                         "mlx-community/Huihui-Qwen4-35B-A3B-abliterated-oQ3e-mtp")
        self.assertEqual(models.resolve("9b uncensored", 48.0), "vanch007/Huihui-Qwen3.5-9B-abliterated-mlx-4bit")
        self.assertTrue(models.entry(models.resolve("abliterated", 48.0)).get("uncensored"))
        for mem in (8.0, 16.0, 48.0, 128.0):
            self.assertFalse(models.entry(models.recommended(mem)).get("uncensored"), mem)
        view = models.catalog_view(set(), 128.0)
        self.assertTrue(any(m.get("uncensored") for m in view))
        best = models.smarter(view, models.recommended(128.0))
        self.assertFalse(best and models.entry(best).get("uncensored"))

    def test_what_fits_follows_the_memory(self):
        q4_3bit = models.entry("mlx-community/Qwen4-35B-A3B-3bit")
        q4_4bit = models.entry("mlx-community/Qwen4-35B-A3B-4bit")
        self.assertEqual(models.fit(q4_3bit["size_gb"], 48), "fits")
        self.assertEqual(models.fit(q4_4bit["size_gb"], 48), "tight")
        self.assertEqual(models.fit(q4_4bit["size_gb"], 64), "fits")
        self.assertEqual(models.fit(q4_3bit["size_gb"], 16), "too_big")
        self.assertEqual(models.fit(6.0, 0), "unknown")

    def test_recommended_model(self):
        self.assertEqual(models.recommended(48), "mlx-community/Qwen3.5-9B-4bit")
        self.assertEqual(models.recommended(16), "mlx-community/Qwen3.5-9B-4bit")
        self.assertEqual(models.recommended(8), "mlx-community/Qwen3.5-2B-4bit")    # 4B is tight on 8 GB
        self.assertEqual(models.recommended(6), "mlx-community/Qwen3.5-2B-4bit")

    def test_short_names(self):
        self.assertEqual(models.resolve("qwen4", 48), "mlx-community/Qwen4-35B-A3B-3bit")
        self.assertEqual(models.resolve("Qwen4", 128), "mlx-community/Qwen4-35B-A3B-4bit")
        self.assertEqual(models.resolve("9b"), "mlx-community/Qwen3.5-9B-4bit")
        self.assertEqual(models.resolve("qwen3.5", 128), "mlx-community/Qwen3.5-9B-4bit")   # the default
        self.assertEqual(models.resolve("coder", 48), "mlx-community/Qwen3-Coder-30B-A3B-Instruct-4bit")
        self.assertEqual(models.resolve("someone/Any-Model-4bit"), "someone/Any-Model-4bit")
        with self.assertRaises(ValueError):
            models.resolve("no-such-model")

    def test_short_names_match_words_and_display_names_first(self):
        # "4b" is Qwen3.5 4B, not every model whose Hugging Face name ends in 4bit.
        self.assertEqual(models.resolve("4b", 48), "mlx-community/Qwen3.5-4B-4bit")
        self.assertEqual(models.resolve("2b", 48), "mlx-community/Qwen3.5-2B-4bit")
        self.assertEqual(models.resolve("qwen4 4bit", 48), "mlx-community/Qwen4-35B-A3B-4bit")
        self.assertEqual(models.resolve("qwen4-35b-a3b-4bit", 16), "mlx-community/Qwen4-35B-A3B-4bit")
        self.assertEqual(models.resolve("qwen3.6-35b", 48), "mlx-community/Qwen3.6-35B-A3B-4bit")
        self.assertEqual(models.resolve("Qwen3.5 9B", 48), "mlx-community/Qwen3.5-9B-4bit")
        for empty in ("", "   "):
            with self.assertRaises(ValueError):
                models.resolve(empty)

    def test_a_folder_counts_only_when_written_as_a_path(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "qwen4").mkdir()
            cwd = Path.cwd()
            try:
                import os
                os.chdir(d)
                self.assertEqual(models.resolve("qwen4", 48), "mlx-community/Qwen4-35B-A3B-3bit")
                self.assertEqual(models.resolve("./qwen4", 48), "./qwen4")
            finally:
                os.chdir(cwd)

    def test_words_for_people(self):
        self.assertEqual(models.download_line({"total": 6e9, "done": 2.7e9, "pct": 45.0, "speed": 12.3e6,
                                               "eta_s": 270}), "45 % · 2.7 GB of 6.0 GB · 12.3 MB/s · 4 min left")
        self.assertEqual(models.download_line({"total": 25.2e9, "done": 25.2e9, "pct": 100.0, "speed": 3e7,
                                               "eta_s": 0}), "100 % · 25 GB")
        self.assertEqual(models.download_line({"total": 0}), "Starting the download…")
        self.assertEqual(models.download_line(None), "")
        names = [models.display_name(m) for m in models.CATALOG]
        self.assertIn("Qwen3.5 9B", names)
        self.assertIn("Qwen4 35B-A3B 3-bit", names)
        self.assertIn("Qwen4 35B-A3B 4-bit", names)
        view = {m["id"]: m for m in models.catalog_view(set(), 48)}
        self.assertEqual(models.fit_text(view["mlx-community/Qwen3.5-9B-4bit"]), "fits this computer")
        self.assertEqual(models.fit_text(view["mlx-community/Qwen4-35B-A3B-4bit"]),
                         "needs about 37 GB, may be slow here")

    def test_labels(self):
        self.assertEqual(models.label("mlx-community/Qwen4-35B-A3B-3bit"), "Qwen4 35B-A3B")
        self.assertEqual(models.label("someone/Cool-Model-7B-Instruct-4bit"), "Cool Model 7B")


class LocalModelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_model_is_complete_when_every_weight_file_is_there(self):
        (self.dir / "config.json").write_text("{}")
        (self.dir / "model.safetensors.index.json").write_text(json.dumps(
            {"weight_map": {"a": "model-1.safetensors", "b": "model-2.safetensors"}}))
        (self.dir / "model-1.safetensors").write_bytes(b"x")
        self.assertFalse(models.complete(self.dir))
        self.assertIsNone(models.local_path(str(self.dir)))
        (self.dir / "model-2.safetensors").write_bytes(b"x")
        self.assertTrue(models.complete(self.dir))
        self.assertEqual(models.local_path(str(self.dir)), self.dir)

    def test_single_file_models(self):
        (self.dir / "config.json").write_text("{}")
        self.assertFalse(models.complete(self.dir))
        (self.dir / "model.safetensors").write_bytes(b"x")
        self.assertTrue(models.complete(self.dir))

    def test_unknown_names_are_not_local(self):
        self.assertIsNone(models.local_path("not a model name"))


class DownloadsTest(unittest.TestCase):
    def test_progress_and_finish(self):
        d = models.Downloads(fake_worker("""
            import json, time
            print(json.dumps({"total": 1000, "done": 100}), flush=True)
            for n in (300, 600, 1000):
                time.sleep(0.05)
                print(json.dumps({"done": n}), flush=True)
        """))
        finished = []
        d.on_finish = finished.append
        first = d.start("org/model", use=True)
        self.assertEqual(first["state"], "downloading")
        self.assertTrue(d.active())
        job = d.wait("org/model")
        self.assertEqual(job["state"], "done")
        self.assertEqual((job["done"], job["total"], job["pct"]), (1000, 1000, 100.0))
        self.assertTrue(job["use"])
        self.assertEqual(finished[0]["state"], "done")
        self.assertIn("org/model", d.status())
        self.assertFalse(d.active())

    def test_starting_twice_joins_the_running_download(self):
        d = models.Downloads(fake_worker("import time; time.sleep(5)"))
        d.start("org/model")
        again = d.start("org/model", use=True)
        self.assertEqual(again["state"], "downloading")
        self.assertTrue(again["use"])
        d.stop_all()

    def test_cancel_stops_the_process(self):
        d = models.Downloads(fake_worker("""
            import json, time
            print(json.dumps({"total": 1000, "done": 10}), flush=True)
            time.sleep(30)
        """))
        d.start("org/model")
        time.sleep(0.3)
        t0 = time.time()
        self.assertTrue(d.cancel("org/model"))
        job = d.wait("org/model")
        self.assertEqual(job["state"], "cancelled")
        self.assertLess(time.time() - t0, 5)
        self.assertFalse(d.cancel("org/model"))

    def test_errors_are_reported(self):
        d = models.Downloads(fake_worker("""
            import json, sys
            print(json.dumps({"error": "There is no model named org/model on Hugging Face."}), flush=True)
            sys.exit(1)
        """))
        d.start("org/model")
        job = d.wait("org/model")
        self.assertEqual(job["state"], "error")
        self.assertIn("no model named", job["error"])

    def test_a_crash_is_reported_with_its_last_line(self):
        d = models.Downloads(fake_worker("raise SystemExit('disk on fire')"))
        d.start("org/model")
        self.assertEqual(d.wait("org/model")["error"], "disk on fire")

    def test_names_are_checked(self):
        with self.assertRaises(ValueError):
            models.Downloads().start("../../etc")

    def test_friendly_messages_look_at_the_cause(self):
        class RepositoryNotFoundError(Exception):
            pass

        class DryRunError(OSError):
            pass

        try:
            try:
                raise RepositoryNotFoundError("401")
            except RepositoryNotFoundError as inner:
                raise DryRunError("check your connection") from inner
        except DryRunError as e:
            self.assertIn("no model named org/x", models._friendly(e, "org/x"))


class AbilitiesTest(unittest.TestCase):
    """The status says what the chosen model can do even before it is loaded."""

    def snapshot(self, cfg, template):
        d = Path(tempfile.mkdtemp())
        (d / "config.json").write_text(json.dumps(cfg))
        (d / "tokenizer_config.json").write_text(json.dumps({"chat_template": template}))
        return d

    def test_before_loading_the_files_or_the_catalog_answer(self):
        from unittest import mock
        from kopernikus import engine as engine_mod
        qwen = self.snapshot({"vision_config": {}}, "<|im_start|>{{ enable_thinking }}<think><tool_call>")
        plain = self.snapshot({}, "[INST]{{ messages }}[/INST][TOOL_CALLS]")
        paths = {"org/qwen-vl": qwen, "org/text": plain}
        with mock.patch.object(models, "local_path", side_effect=paths.get), \
                mock.patch.object(engine_mod, "_vision_runtime", return_value=True):
            e = Engine(dict(config.DEFAULTS))
            e.has_vision, e.can_think = False, True          # as just after a start
            self.assertEqual(e.abilities("org/qwen-vl"), {"thinking": True, "vision": True})
            self.assertEqual(e.abilities("org/text"), {"thinking": False, "vision": False})
            self.assertTrue(e.abilities("mlx-community/Qwen3.5-9B-4bit")["vision"])     # not here: the catalog
            self.assertFalse(e.abilities("org/nothing-known")["vision"])
            e.has_vision = True                               # the last loaded model, now unloaded
            e.cfg["model"] = "org/text"
            self.assertFalse(e.status()["vision"])
            e.model, e.model_id, e.has_vision, e.can_think = object(), "org/text", True, True
            self.assertEqual(e.abilities("org/text"), {"thinking": True, "vision": True})   # loaded: it knows
        with mock.patch.object(models, "local_path", side_effect=paths.get), \
                mock.patch.object(engine_mod, "_vision_runtime", return_value=False):
            self.assertFalse(Engine(dict(config.DEFAULTS)).abilities("org/qwen-vl")["vision"])   # no mlx-vlm


class ThinkBudgetTest(unittest.TestCase):
    """The thinking budget cuts only a thought, never an answer or a tool call."""

    def run_engine(self, dialect, opens, script, budget=5):
        from types import SimpleNamespace as NS
        from unittest import mock
        from kopernikus import dialects
        vocab = {dialect.think_close: 900}

        class Tok:
            def decode(self, ids):
                return "".join(texts.get(i, "") for i in ids)

            def encode(self, text, add_special_tokens=False):
                ids = [800 + k for k in range(len(text.split()))]
                for i, w in zip(ids, text.split()):
                    texts[i] = w
                return ids

        texts = {}
        runs = []

        def fake_stream(model, tok, prompt, max_tokens, sampler, prompt_cache):
            words = script[len(runs)]
            runs.append(prompt)
            for k, w in enumerate(words):
                tid = vocab.get(w, 1000 + len(texts))
                texts[tid] = w
                yield NS(token=tid, text=w, finish_reason="stop" if k == len(words) - 1 else None)

        e = Engine(dict(config.DEFAULTS))
        e.dialect, e._opens, e._think_end = dialect, opens, 900
        e.tok, e.model = Tok(), object()
        e._ensure_model = lambda **k: None
        e._ready_can_think = lambda: True
        e._render = lambda *a, **k: [1, 2, 3]
        e._take_cache = lambda *a, **k: ([], 0)
        e._prefill = lambda *a, **k: None
        e._sampler = lambda *a: None
        with mock.patch("mlx_lm.stream_generate", fake_stream):
            res = e._generate("s", [], None, {"thinking": True, "think_budget": budget, "no_cache": True},
                              lambda t: None, lambda: False)
        return res, len(runs)

    def test_a_tool_call_or_answer_without_a_thought_is_never_cut(self):
        from kopernikus import dialects
        g = dialects.GEMMA
        call = [g.tool_open, "call:write_file{"] + ["word"] * 20 + ["}", g.tool_close]
        res, runs = self.run_engine(g, False, [call])
        self.assertEqual(runs, 1)
        self.assertNotIn("thought about this enough", res["text"])
        res, runs = self.run_engine(g, False, [["plain"] * 20])
        self.assertEqual(runs, 1)

    def test_a_long_thought_is_closed(self):
        from kopernikus import dialects
        g = dialects.GEMMA
        res, runs = self.run_engine(g, False, [[g.think_open] + ["hmm"] * 20, ["done"]])
        self.assertEqual(runs, 2)                           # the model opened it itself
        q = dialects.QWEN
        res, runs = self.run_engine(q, True, [["hmm"] * 20, ["done"]])
        self.assertEqual(runs, 2)                           # the prompt opened it (Qwen)


class EffortTest(unittest.TestCase):
    def test_template_levels_are_found(self):
        caps = model_capabilities({}, QWEN4_TEMPLATE)
        self.assertEqual(caps["efforts"], ["off", "low", "high", "xhigh"])
        self.assertTrue(caps["thinking"])
        other = model_capabilities({}, "{% if reasoning_effort in ['low', 'medium', 'high'] %}{% endif %}")
        self.assertEqual(other["efforts"], ["low", "medium", "high"])
        self.assertIsNone(model_capabilities({}, "{{ enable_thinking }}")["efforts"])

    def test_kopernikus_efforts_map_to_the_templates_levels(self):
        e = Engine(dict(config.DEFAULTS))
        e.efforts = ["off", "low", "high", "xhigh"]
        self.assertEqual([e._native_effort(x, True) for x in ("off", "low", "medium", "high")],
                         ["off", "low", "high", "xhigh"])
        self.assertEqual(e._native_effort(None, False), "off")
        self.assertEqual(e._native_effort(None, True), "xhigh")
        e.efforts = ["low", "medium", "high"]
        self.assertIsNone(e._native_effort("off", False))       # falls back to enable_thinking
        self.assertEqual(e._native_effort("medium", True), "medium")
        e.efforts = None
        self.assertIsNone(e._native_effort("high", True))

    def test_the_effort_stays_in_the_prompt_on_steps_without_thinking(self):
        seen = []

        class Tok:
            def apply_chat_template(self, messages, **kw):
                seen.append(kw)
                return "<s>" + kw.get("reasoning_effort", "-") + "|<think>"

            def encode(self, text, add_special_tokens=False):
                return list(text)

        e = Engine(dict(config.DEFAULTS))
        e.tok, e.model, e.state = Tok(), object(), "ready"
        e.efforts = ["off", "low", "high", "xhigh"]
        msgs = [{"role": "user", "content": "hi"}]
        thinking = "".join(e._render(msgs, None, True, effort="low"))
        acting = "".join(e._render(msgs, None, False, effort="low"))
        tidy = "".join(e._render(msgs, None, False, generation=False, effort="low"))
        self.assertEqual(thinking, "<s>low|<think>")
        self.assertEqual(acting, "<s>low|<think></think>")
        self.assertEqual(tidy, "<s>low|<think>")
        self.assertTrue(all(kw["enable_thinking"] is None for kw in seen))
        e.efforts = None
        e._render(msgs, None, True)
        self.assertIs(seen[-1]["enable_thinking"], True)
        self.assertNotIn("reasoning_effort", seen[-1])

    def test_shared_prefix_ends_before_the_first_message_that_is_not_system(self):
        e = Engine(dict(config.DEFAULTS))
        S, SYS, USER = 1, 2, 3
        e._im_start, e._system_tok = S, SYS
        two_blocks = [S, SYS, 9, 9, S, SYS, 8, 8, S, USER, 7]
        self.assertEqual(e._boundary(two_blocks), 8)
        self.assertEqual(e._boundary([S, SYS, 9, S, USER, 7]), 3)
        e._system_tok = None
        self.assertEqual(e._boundary(two_blocks), 4)


class PullTest(unittest.TestCase):
    """kop pull and kop models, without the network."""

    def setUp(self):
        from unittest import mock
        self.mock = mock
        self.home = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(config, "HOME", Path(self.home.name)),
                        mock.patch.object(config, "CONFIG_FILE", Path(self.home.name) / "config.json"),
                        mock.patch("kopernikus.cli._running", return_value=False)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.home.cleanup()

    def pull(self, name, use=False, yes=False, mem=48.0, local=None):
        import argparse
        import io
        from contextlib import redirect_stdout
        from kopernikus import cli
        fetched = []

        def fake_download(repo, emit):
            fetched.append(repo)
            emit({"total": 2_000_000_000, "done": 0})
            emit({"done": 1_000_000_000})
            emit({"done": 2_000_000_000})
            return "/tmp/x"

        cfg = dict(config.DEFAULTS)
        out = io.StringIO()
        m = self.mock
        with m.patch.object(models, "memory_gb", return_value=mem), \
                m.patch.object(models, "download", side_effect=fake_download), \
                m.patch.object(models, "local_path", return_value=local), \
                m.patch("sys.stdin", io.StringIO("")), redirect_stdout(out):
            try:
                cli.cmd_pull(argparse.Namespace(model=name, use=use, yes=yes), cfg)
                code = 0
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), fetched, cfg

    def test_pull_by_short_name_and_use_it(self):
        code, out, fetched, cfg = self.pull("4b", use=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(fetched, ["mlx-community/Qwen3.5-4B-4bit"])
        self.assertIn("Downloading Qwen3.5 4B (mlx-community/Qwen3.5-4B-4bit, 3.1 GB)", out)
        self.assertIn("50 % · 1.0 GB of 2.0 GB", out)
        self.assertIn("Qwen3.5 4B is downloaded.", out)
        self.assertEqual(json.loads(config.CONFIG_FILE.read_text())["model"], "mlx-community/Qwen3.5-4B-4bit")

    def test_too_big_needs_yes_without_a_terminal(self):
        code, out, fetched, _ = self.pull("qwen4 4bit", mem=16.0)
        self.assertIn("Add --yes", str(code))
        self.assertEqual(fetched, [])
        code, out, fetched, _ = self.pull("qwen4 4bit", mem=16.0, yes=True)
        self.assertEqual(code, 0)
        self.assertEqual(fetched, ["mlx-community/Qwen4-35B-A3B-4bit"])

    def test_nothing_to_do_when_it_is_there(self):
        code, out, fetched, _ = self.pull("9b", local=Path("/tmp"))
        self.assertEqual(fetched, [])
        self.assertIn("Qwen3.5 9B is already downloaded.", out)

    def test_unknown_names_are_explained(self):
        code, out, fetched, _ = self.pull("no-such-model")
        self.assertIn("Unknown model 'no-such-model'", str(code))


class StubDownloads:
    def __init__(self, state="downloading", error=None):
        self.state, self.error = state, error
        self.started, self.cancelled = [], []

    def start(self, repo, use=False):
        self.started.append(repo)
        return {"repo": repo, "state": "downloading"}

    def get(self, repo):
        return {"repo": repo, "state": self.state, "error": self.error} if self.started else None

    def cancel(self, repo):
        self.cancelled.append(repo)
        return True


class EngineDownloadTest(unittest.TestCase):
    def engine(self, downloads):
        e = Engine(dict(config.DEFAULTS, model="org/not-on-this-computer"))
        e.downloads = downloads
        return e

    def test_after_unloading_the_configured_model_is_reported(self):
        e = self.engine(StubDownloads())
        e.model_id, e.model, e.state = "org/old-model", object(), "ready"
        e._unload()
        self.assertIsNone(e.model_id)
        self.assertEqual(e.status()["model"], "org/not-on-this-computer")

    def test_warming_up_never_downloads(self):
        d = StubDownloads()
        e = self.engine(d)
        e._warm([{"role": "user", "content": "hi"}], None)
        with self.assertRaises(NotDownloaded):
            e._ensure_model()
        self.assertEqual(d.started, [])
        self.assertEqual(e.state, "idle")
        self.assertFalse(e.status()["local"])

    def test_stopping_a_message_leaves_the_download_running(self):
        d = StubDownloads()
        e = self.engine(d)
        with self.assertRaises(Cancelled):
            e._ensure_model(download=True, should_stop=lambda: True)
        self.assertEqual(d.started, ["org/not-on-this-computer"])
        self.assertEqual(d.cancelled, [])
        self.assertEqual(e.state, "idle")

    def test_a_failed_download_explains_itself(self):
        d = StubDownloads(state="error", error="There is no model named org/x on Hugging Face.")
        e = self.engine(d)
        with self.assertRaises(RuntimeError):
            e._ensure_model(download=True)
        self.assertEqual(e.state, "error")
        self.assertEqual(e.error, "There is no model named org/x on Hugging Face.")


class ModelsApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self._old = (config.HOME, config.SESSIONS_DIR, config.ATTACH_DIR, config.CONFIG_FILE)
        config.HOME, config.SESSIONS_DIR, config.ATTACH_DIR = base, base / "sessions", base / "att"
        config.CONFIG_FILE = base / "config.json"      # never the real settings
        engine = FakeEngine([])
        engine.model_id = "mlx-community/Qwen3.5-9B-4bit"
        engine.status = lambda: {"state": "ready", "model": engine.model_id}
        cfg = dict(config.DEFAULTS, notify=False, auto_title=False, model=engine.model_id)

        class Srv(server.Server):
            def __init__(self):
                self.cfg = cfg
                self.token = config.token()
                self.engine = engine
                self.downloads = models.Downloads(fake_worker("import time; time.sleep(30)"))
                self.hub = agent_mod.Hub(engine, cfg, AgentStore(base / "agents.json"))
                server.ThreadingHTTPServer.__init__(self, ("127.0.0.1", 0), server.Handler)

        self.srv = Srv()
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.downloads.stop_all()
        self.srv.shutdown()
        self.srv.server_close()
        config.HOME, config.SESSIONS_DIR, config.ATTACH_DIR, config.CONFIG_FILE = self._old
        self.tmp.cleanup()

    def call(self, method, path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_port}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_catalog_and_computer(self):
        code, data = self.call("GET", "/api/models")
        self.assertEqual(code, 200)
        self.assertEqual(len(data["catalog"]), len(models.CATALOG))
        self.assertTrue(all("fit" in m and "installed" in m for m in data["catalog"]))
        self.assertGreater(data["memory_gb"], 0)
        self.assertTrue(data["cache"].startswith(("~/", "/")))
        self.assertIn("downloads", self.call("GET", "/api/status")[1])

    def test_memory_meter_only_when_it_is_on(self):
        self.assertIsNone(self.call("GET", "/api/status")[1]["memory"])
        code, cfg = self.call("PATCH", "/api/config", {"show_memory": True})
        self.assertEqual((code, cfg["show_memory"]), (200, True))
        m = self.call("GET", "/api/status")[1]["memory"]
        self.assertGreater(m["total_gb"], 0)
        self.assertTrue(0 < m["used_gb"] <= m["total_gb"])
        self.assertTrue(0 <= m["app_gb"] < m["total_gb"])      # this small test process
        self.assertEqual(self.call("PATCH", "/api/config", {"show_memory": "yes"})[0], 400)

    def test_download_cancel_and_guards(self):
        code, data = self.call("POST", "/api/models/download", {"model": "qwen4"})
        self.assertEqual(code, 200)
        repo = data["download"]["repo"]
        self.assertTrue(repo.startswith("mlx-community/Qwen4-35B-A3B"))
        self.assertEqual(self.call("GET", "/api/status")[1]["downloads"][repo]["state"], "downloading")
        self.assertEqual(self.call("POST", "/api/models/cancel", {"model": repo})[0], 200)
        self.assertEqual(self.call("POST", "/api/models/cancel", {"model": repo})[0], 400)
        code, data = self.call("POST", "/api/models/download", {"model": "no-such-model"})
        self.assertEqual(code, 400)
        self.assertIn("Unknown model", data["error"])
        code, data = self.call("POST", "/api/models/delete", {"model": "mlx-community/Qwen3.5-9B-4bit"})
        self.assertEqual(code, 400)
        self.assertIn("in use", data["error"])

    def test_switching_to_a_missing_model_downloads_it_first(self):
        code, data = self.call("POST", "/api/models/load", {"model": "someone/Not-Here-4bit"})
        self.assertEqual(code, 200)
        self.assertTrue(data["downloading"])
        self.assertTrue(data["download"]["use"])
        self.assertEqual(self.srv.cfg["model"], "mlx-community/Qwen3.5-9B-4bit")   # switches when done


if __name__ == "__main__":
    unittest.main()
