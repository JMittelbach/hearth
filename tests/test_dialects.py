"""The chat formats of the model families (dialects.py), the hardware the catalog reads
(hardware.py) and the catalog's choices for a computer (models.py)."""
import json
import random
import unittest
from unittest import mock

from kopernikus import config, dialects, hardware, models
from kopernikus.engine import Engine, model_capabilities
from tests.test_features import FakeEngine, HubCase

TOOLS = [{"type": "function", "function": {"name": "list_dir", "parameters": {
    "type": "object", "properties": {"path": {"type": "string"}, "depth": {"type": "integer"}}}}}]

# name: (the prompt opened a thought, the raw output, the call in it)
SAMPLES = {
    "qwen": (True, "Need to list.\n</think>\n\nI'll look.\n<tool_call>\n<function=list_dir>\n<parameter=path>\n.\n"
                   "</parameter>\n</function>\n</tool_call>", ("list_dir", {"path": "."})),
    "mistral": (False, "[THINK]Need to list.[/THINK]I'll look.[TOOL_CALLS]list_dir[ARGS]{\"path\": \".\"}",
                ("list_dir", {"path": "."})),
    "deepseek": (False, "<think>\nNeed to list.\n</think>\n\nI'll look.<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>"
                        "function<｜tool▁sep｜>list_dir\n```json\n{\"path\": \".\"}\n```<｜tool▁call▁end｜>"
                        "<｜tool▁calls▁end｜>", ("list_dir", {"path": "."})),
    "gemma": (False, "<|channel>thought\nNeed to list.\n<channel|>I'll look.<|tool_call>call:list_dir"
                     "{path:<|\"|>.<|\"|>,depth:2}<tool_call|>", ("list_dir", {"path": ".", "depth": 2})),
    "glm": (True, "Need to list.</think>I'll look.<tool_call>list_dir<arg_key>path</arg_key><arg_value>.</arg_value>"
                  "<arg_key>depth</arg_key><arg_value>2</arg_value></tool_call>", ("list_dir", {"path": ".", "depth": 2})),
    "harmony": (False, "<|channel|>analysis<|message|>Need to list.<|end|><|start|>assistant<|channel|>commentary "
                       "to=functions.list_dir <|constrain|>json<|message|>{\"path\": \".\"}<|call|>",
                ("list_dir", {"path": "."})),
    "inkling": (False, "<|message_model|><|content_thinking|>Need to list.<|end_message|><|message_model|>"
                       "<|content_text|>I'll look.<|end_message|><|message_model|>list_dir<|content_invoke_tool_json|>"
                       "{\"name\":\"list_dir\",\"args\":{\"path\":\".\"}}<|end_message|><|content_model_end_sampling|>",
                ("list_dir", {"path": "."})),
    "llama": (False, "{\"name\": \"list_dir\", \"parameters\": {\"path\": \".\"}}", ("list_dir", {"path": "."})),
    "hermes": (False, "I'll look.\n<tool_call>\n{\"name\": \"list_dir\", \"arguments\": {\"path\": \".\"}}\n</tool_call>",
               ("list_dir", {"path": "."})),
}
TEXT_ONLY = {
    "harmony": "<|channel|>analysis<|message|>Think.<|end|><|start|>assistant<|channel|>final<|message|>"
               "There are two files.<|return|>",
    "inkling": "<|message_model|><|content_thinking|>Think.<|end_message|><|message_model|><|content_text|>"
               "There are two files.<|end_message|><|content_model_end_sampling|>",
    "mistral": "There are two files.</s>",
    "gemma": "<|channel>thought\nThink.\n<channel|>There are two files.<turn|>",
    "llama": "There are two files.",
}


def streamed(d, raw, opened, rng):
    """The parts of raw as the splitter sees it, in random pieces."""
    sp = d.splitter(opened)
    parts = {"thinking": "", "text": "", "tool": ""}
    i = 0
    while i < len(raw):
        k = rng.randint(1, 7)
        for kind, s in sp.feed(raw[i:i + k]):
            parts[kind] += s
        i += k
    for kind, s in sp.flush():
        parts[kind] += s
    return {k: v.strip() for k, v in parts.items()}


class SplitTest(unittest.TestCase):
    def test_every_family_splits_thinking_text_and_calls_in_any_pieces(self):
        rng = random.Random(7)
        for name, (opened, raw, (fn, args)) in SAMPLES.items():
            d = dialects.BY_NAME[name]
            whole = d.split(raw, opened)
            with self.subTest(name):
                self.assertEqual(d.parse(whole["tool"], TOOLS), [{"name": fn, "arguments": args}])
                if name not in ("llama", "hermes"):
                    self.assertEqual(whole["thinking"], "Need to list.")
                self.assertEqual(whole["text"], "" if name in ("llama", "harmony") else "I'll look.")
                for _ in range(25):
                    parts = streamed(d, raw, opened, rng)
                    self.assertEqual((parts["thinking"], parts["text"]), (whole["thinking"], whole["text"]))
                    self.assertEqual(d.parse(parts["tool"], TOOLS), [{"name": fn, "arguments": args}])

    def test_answers_without_calls(self):
        for name, raw in TEXT_ONLY.items():
            with self.subTest(name):
                parts = dialects.BY_NAME[name].split(raw, False)
                self.assertEqual(parts["text"], "There are two files.")
                self.assertEqual(parts["tool"], "")

    def test_a_call_that_cannot_be_read_is_reported(self):
        calls = dialects.MISTRAL.parse("list_dir[ARGS]{not json")
        self.assertEqual(len(calls), 1)
        self.assertIsNone(calls[0]["name"])
        self.assertIn("error", calls[0])

    def test_glm_keeps_text_values_as_text(self):
        tools = [{"type": "function", "function": {"name": "write_file", "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}, "line": {"type": "integer"}}}}}]
        raw = ("<tool_call>write_file<arg_key>path</arg_key><arg_value>007</arg_value><arg_key>content</arg_key>"
               "<arg_value>\nx = 1\n</arg_value><arg_key>line</arg_key><arg_value>3</arg_value></tool_call>")
        call = dialects.GLM.parse(raw, tools)[0]
        self.assertEqual(call["arguments"], {"path": "007", "content": "\nx = 1\n", "line": 3})


class LlamaJsonTest(unittest.TestCase):
    def test_json_the_user_asked_for_is_text(self):
        from kopernikus import dialects
        L = dialects.LLAMA
        pkg = '{"name": "my-pkg", "version": "1.0"}'
        self.assertEqual(L.split(pkg), {"thinking": "", "text": pkg, "tool": ""})
        self.assertEqual(L.split('{"a": 1} and more')["tool"], "")
        call = '{"name": "read_file", "parameters": {"path": "a.py"}}'
        self.assertEqual(L.parse(L.split(call)["tool"]), [{"name": "read_file", "arguments": {"path": "a.py"}}])
        self.assertTrue(L.split("<|python_tag|>" + call)["tool"])


class DetectTest(unittest.TestCase):
    def test_templates_are_recognised(self):
        cases = {
            "<|start|>assistant<|channel|>analysis<|message|>{{ x }}<|end|> to=functions.{{ n }}<|call|>": "harmony",
            "<|message_model|>{{ n }}<|content_invoke_tool_json|>": "inkling",
            "<|tool_call>call:{{ n }}<tool_call|>": "gemma",
            "[AVAILABLE_TOOLS]{{ t }}[/AVAILABLE_TOOLS][TOOL_CALLS]": "mistral",
            "<｜tool▁calls▁begin｜>": "deepseek",
            "<tool_call>{{ n }}<arg_key>k</arg_key>": "glm",
            "<|im_start|>assistant\n<tool_call>": "qwen",
            "<|start_of_role|>assistant<|end_of_role|><tool_call>": "hermes",
            "<|start_header_id|>ipython<|end_header_id|>{{ 'parameters' }}": "llama",
            "{{ messages }}": "prompted",
        }
        for template, name in cases.items():
            with self.subTest(name):
                self.assertEqual(dialects.detect(template).name, name)
        self.assertIs(dialects.detect(None), dialects.PROMPTED)

    def test_capabilities_know_the_efforts_and_thinking_of_a_family(self):
        caps = model_capabilities({"vision_config": {}}, "<|channel|>analysis", dialects.HARMONY)
        self.assertEqual(caps["efforts"], ["low", "medium", "high"])
        self.assertTrue(caps["thinking"])
        self.assertFalse(caps["vision"])               # images: Qwen only so far
        gemma = model_capabilities({"vision_config": {}}, "<|channel>thought <|tool_call>", dialects.GEMMA)
        self.assertTrue(gemma["thinking"])
        self.assertFalse(gemma["vision"])
        self.assertTrue(model_capabilities({"vision_config": {}}, "<think>", dialects.QWEN)["vision"])


HISTORY = [
    {"role": "system", "content": "You are Kopernikus."},
    {"role": "user", "content": "What is here?"},
    {"role": "assistant", "content": "Need to look.\n</think>\n\nI'll look.\n<tool_call>\n<function=list_dir>\n"
                                     "<parameter=path>\n.\n</parameter>\n</function>\n</tool_call>"},
    {"role": "tool", "tool": "list_dir", "args": {"path": "."}, "content": "app.py"},
    {"role": "tool", "tool": "read_file", "args": {"path": "app.py"}, "content": "x = 1"},
    {"role": "assistant", "content": "There is app.py.", "dialect": "mistral"},
    {"role": "user", "content": "Thanks."},
    {"role": "user", "content": "One more thing."},
]


class TemplateHistoryTest(unittest.TestCase):
    def test_steps_become_calls_with_ids_linked_to_their_results(self):
        msgs, tools = dialects.MISTRAL.to_template(HISTORY, TOOLS)
        self.assertIs(tools, TOOLS)
        step = msgs[2]
        self.assertEqual(step["role"], "assistant")
        self.assertEqual(step["content"], "I'll look.")
        self.assertEqual([c["function"]["name"] for c in step["tool_calls"]], ["list_dir", "read_file"])
        ids = [c["id"] for c in step["tool_calls"]]
        self.assertTrue(all(len(i) == 9 and i.isalnum() for i in ids))    # Mistral wants 9 letters or digits
        self.assertEqual([m.get("tool_call_id") for m in msgs[3:5]], ids)
        self.assertEqual(step["tool_calls"][0]["function"]["arguments"], {"path": "."})
        self.assertEqual(msgs[-1], {"role": "user", "content": "Thanks.\n\nOne more thing."})

    def test_family_rules(self):
        deepseek = dialects.DEEPSEEK.to_template(HISTORY, TOOLS)[0]
        self.assertEqual(json.loads(deepseek[2]["tool_calls"][0]["function"]["arguments"]), {"path": "."})
        gemma = dialects.GEMMA.to_template(HISTORY, TOOLS)[0]
        self.assertEqual(gemma[2]["content"], "")                         # text would end Gemma's turn
        harmony = dialects.HARMONY.to_template(HISTORY, TOOLS)[0]
        steps = [m for m in harmony if m["role"] == "assistant" and m.get("tool_calls")]
        self.assertEqual([len(m["tool_calls"]) for m in steps], [1, 1])  # one call per message
        self.assertEqual(steps[0]["content"], "")
        self.assertIn("I'll look.", steps[0]["thinking"])
        prompted, none = dialects.PROMPTED.to_template(HISTORY, TOOLS)
        self.assertIsNone(none)
        self.assertIn("# Tools", prompted[0]["content"])
        self.assertTrue(any(m["role"] == "user" and "<tool_response>" in m["content"] for m in prompted))

    def test_qwen_keeps_its_own_steps_as_written(self):
        msgs, _ = dialects.QWEN.to_template(HISTORY, TOOLS)
        self.assertEqual(msgs[2]["content"], HISTORY[2]["content"])


class Tok:
    """A tokenizer that records what the engine asks the template for."""

    def __init__(self, text="<prompt>"):
        self.seen, self.text = [], text

    def apply_chat_template(self, messages, **kw):
        self.seen.append((messages, kw))
        return self.text

    def encode(self, text, add_special_tokens=False):
        return list(text)


class EngineRenderTest(unittest.TestCase):
    def engine(self, dialect, efforts=None, text="<prompt>"):
        e = Engine(dict(config.DEFAULTS))
        e.tok, e.model, e.state = Tok(text), object(), "ready"
        e.dialect, e.efforts = dialect, efforts
        return e

    def test_gpt_oss_gets_its_reasoning_effort(self):
        e = self.engine(dialects.HARMONY, ["low", "medium", "high"])
        e._render([{"role": "user", "content": "hi"}], TOOLS, True, effort="high")
        msgs, kw = e.tok.seen[-1]
        self.assertEqual(kw["reasoning_effort"], "high")
        self.assertNotIn("enable_thinking", kw)
        e._render([{"role": "user", "content": "hi"}], TOOLS, False, effort="off")
        self.assertEqual(e.tok.seen[-1][1]["reasoning_effort"], "low")     # gpt-oss cannot turn it off

    def test_mistral_gets_structured_steps_and_no_qwen_switches(self):
        e = self.engine(dialects.MISTRAL)
        e._render(HISTORY, TOOLS, False)
        msgs, kw = e.tok.seen[-1]
        self.assertNotIn("enable_thinking", kw)
        self.assertTrue(any(m.get("tool_calls") for m in msgs))

    def test_a_prompt_that_opens_a_thought_is_noticed(self):
        e = self.engine(dialects.GLM, text="<|assistant|><think>")
        e._render([{"role": "user", "content": "hi"}], None, True)
        self.assertTrue(e._opens)
        e = self.engine(dialects.MISTRAL, text="[INST]hi[/INST]")
        e._render([{"role": "user", "content": "hi"}], None, True)
        self.assertFalse(e._opens)


class DialectEngine(FakeEngine):
    """The fake engine, answering as a Mistral model does."""
    dialect = dialects.MISTRAL
    opened = False

    def generate(self, sid, messages, tools, opts, on_text, should_stop):
        res = super().generate(sid, messages, tools, opts, on_text, should_stop)
        return {**res, "dialect": "mistral", "opened": False}


class AgentDialectTest(HubCase):
    def test_the_agent_runs_the_calls_of_another_family(self):
        from kopernikus import agent as agent_mod
        from kopernikus.agents import AgentStore
        from pathlib import Path
        self.engine = DialectEngine(["I'll read it.[TOOL_CALLS]read_file[ARGS]{\"path\": \"app.py\"}</s>",
                                     "add() subtracts.</s>"])
        hub = agent_mod.Hub(self.engine, self.cfg, AgentStore(Path(self.tmp.name) / "agents.json"))
        s = hub.create(str(self.ws))
        hub.send(s.id, "What does app.py do?")
        self.wait_idle(hub, s.id)
        tools = [it for it in s.items if it["type"] == "tool"]
        self.assertEqual([(t["name"], t["status"]) for t in tools], [("read_file", "done")])
        self.assertEqual(self.texts(s, "assistant")[-1], "add() subtracts.")
        step = next(m for m in s.messages if m["role"] == "assistant")
        self.assertEqual(step.get("dialect"), "mistral")
        result = self.engine.calls[1]["messages"][-1]
        self.assertEqual(result["role"], "tool")
        self.assertIn("return a - b", result["content"])


# ---------------------------------------------------------------- hardware and catalog

M5_PRO = {"system": "macOS", "os": "macOS 26.5", "arch": "arm64", "chip": "Apple M5 Pro", "gpu": "20-core GPU",
          "gpu_cores": 20, "backend": "metal", "memory_gb": 48.0, "model_gb": 37.4, "bandwidth_gbs": 307,
          "unified": True, "supported": True, "note": None, "summary": "Apple M5 Pro"}


def fake_run(outputs):
    def run(cmd):
        key = " ".join(cmd)
        for k, v in outputs.items():
            if key.startswith(k):
                return v
        return None
    return run


class HardwareTest(unittest.TestCase):
    def tearDown(self):
        hardware.info(refresh=True)          # back to this computer

    def detect(self, platform, run=None, read=None, budget=None, backend="cuda"):
        with mock.patch.object(hardware.sys, "platform", platform), \
                mock.patch.object(hardware, "_run", side_effect=fake_run(run or {})), \
                mock.patch.object(hardware, "_read", side_effect=lambda p: (read or {}).get(p)), \
                mock.patch.object(hardware, "_metal_budget", return_value=budget), \
                mock.patch.object(hardware, "_mlx_backend", return_value=backend), \
                mock.patch.object(hardware.platform, "machine", return_value="arm64" if platform == "darwin" else "x86_64"):
            return hardware.info(refresh=True)

    def test_a_mac_with_apple_silicon(self):
        hw = self.detect("darwin", {"sysctl -n machdep.cpu.brand_string": "Apple M4 Max\n",
                                    "sysctl -n hw.memsize": str(64 * 2 ** 30),
                                    "sysctl -n sysctl.proc_translated": "0",
                                    "ioreg": '"gpu-core-count" = 40\n'}, budget=int(48 * 2 ** 30))
        self.assertEqual((hw["chip"], hw["gpu_cores"], hw["backend"]), ("Apple M4 Max", 40, "metal"))
        self.assertEqual((hw["memory_gb"], hw["model_gb"], hw["bandwidth_gbs"]), (64.0, 48.0, 546))
        self.assertTrue(hw["supported"])
        self.assertEqual(hw["summary"], "Apple M4 Max · 40-core GPU · 64 GB memory, 48 GB of it for models")

    def test_an_intel_mac_is_not_supported(self):
        hw = self.detect("darwin", {"sysctl -n machdep.cpu.brand_string": "Intel(R) Core(TM) i7",
                                    "sysctl -n hw.memsize": str(16 * 2 ** 30)})
        self.assertFalse(hw["supported"])
        self.assertIn("Apple silicon", hw["note"])

    def test_linux_with_an_nvidia_card(self):
        hw = self.detect("linux", {"nvidia-smi": "NVIDIA GeForce RTX 4070 Ti SUPER, 16376\n"},
                         {"/proc/meminfo": "MemTotal:       65536000 kB\n",
                          "/etc/os-release": 'PRETTY_NAME="Ubuntu 24.04 LTS"\n',
                          "/proc/cpuinfo": "model name\t: AMD Ryzen 9 7950X\n"})
        self.assertEqual((hw["backend"], hw["bandwidth_gbs"], hw["os"]), ("cuda", 672, "Ubuntu 24.04 LTS"))
        self.assertAlmostEqual(hw["model_gb"], 14.7, places=1)              # 92 % of the card's 16 GB
        self.assertIn("with 15 GB for models", hw["summary"])

    def test_linux_on_the_processor(self):
        hw = self.detect("linux", {}, {"/proc/meminfo": "MemTotal:       33554432 kB\n"}, backend="cpu")
        self.assertEqual((hw["backend"], hw["bandwidth_gbs"]), ("cpu", 60))
        self.assertAlmostEqual(hw["model_gb"], 19.2, places=1)
        self.assertIn("processor", hw["note"])

    def test_one_memory_for_processor_and_gpu(self):
        hw = self.detect("linux", {"nvidia-smi": "NVIDIA GB10, [N/A]\n"}, {"/proc/meminfo": "MemTotal: 125829120 kB\n"})
        self.assertTrue(hw["unified"])
        self.assertEqual(hw["bandwidth_gbs"], 273)
        self.assertAlmostEqual(hw["model_gb"], 96.0, places=1)

    def test_bandwidth_tables(self):
        self.assertEqual(hardware.apple_bandwidth("Apple M4 Max", 32), 410)
        self.assertEqual(hardware.apple_bandwidth("Apple M1"), 68)
        self.assertEqual(hardware.apple_bandwidth("Apple M7 Pro"), 307)    # newer than the table: as the newest Pro
        self.assertIsNone(hardware.apple_bandwidth("Intel Core i7"))
        self.assertEqual(hardware.nvidia_bandwidth("NVIDIA GeForce RTX 4070"), 504)
        self.assertEqual(hardware.nvidia_bandwidth("NVIDIA L40S"), 864)
        self.assertEqual(hardware.nvidia_bandwidth("NVIDIA L4"), 300)
        self.assertIsNone(hardware.nvidia_bandwidth("Some GPU"))


class CatalogChoiceTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(models.hardware, "info", return_value=dict(M5_PRO))
        p.start()
        self.addCleanup(p.stop)

    def entry(self, name):
        return next(m for m in models.CATALOG if models.display_name(m) == name)

    def test_the_catalog_is_well_formed(self):
        ids = [m["id"] for m in models.CATALOG]
        self.assertEqual(len(ids), len(set(ids)))
        names = [models.display_name(m) for m in models.CATALOG]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(sum(1 for m in models.CATALOG if m.get("default")), 1)
        for m in models.CATALOG:
            with self.subTest(m["id"]):
                self.assertIn(m["family"], models.FAMILIES)
                self.assertTrue(models.REPO_RE.match(m["id"]))
                self.assertLessEqual(m["active_b"], m["params_b"])
                self.assertIn(m["tools"], ("good", "basic"))
                self.assertTrue(set(m["needs"]) <= set(models.RUNTIMES))
                self.assertTrue(m["text"].endswith("."))
                if m["vision"]:
                    self.assertEqual(m["family"], "qwen")
        self.assertGreaterEqual(len({m["family"] for m in models.CATALOG}), 8)

    def test_speed_follows_the_part_of_the_model_that_works_on_each_word(self):
        moe, dense = self.entry("Qwen3.6 35B-A3B"), self.entry("Qwen3.6 27B")
        self.assertGreater(models.speed(moe), 3 * models.speed(dense))
        self.assertEqual(models.speed_word(models.speed(self.entry("Qwen3.5 9B"))), "fast")
        self.assertEqual(models.speed_word(models.speed(self.entry("Llama 3.3 70B"))), "slow")
        self.assertIsNone(models.speed(moe, {"bandwidth_gbs": None}))
        self.assertEqual([models.speed_word(x) for x in (None, 5, 12, 25)], [None, "slow", "ok", "fast"])

    def test_fit_uses_the_memory_a_model_may_use(self):
        self.assertEqual(models.budget_for(), 37.4)
        self.assertEqual(models.budget_for(48), 37.4)          # this computer
        self.assertEqual(models.budget_for(16), 10.7)          # another one: two thirds below 36 GB
        self.assertEqual(models.budget_for(128), 96.0)
        self.assertEqual(models.fit(25.2), "fits")
        self.assertEqual(models.fit(32.2), "tight")
        self.assertEqual(models.fit(39.7), "too_big")
        self.assertEqual(models.fit(32.2, budget_gb=48.0), "fits")
        self.assertEqual(models.fit(6.0, budget_gb=0), "unknown")

    def test_short_names_of_families(self):
        self.assertEqual(models.resolve("mistral"), "mlx-community/Devstral-Small-2-24B-Instruct-2512-4bit")
        self.assertEqual(models.resolve("gemma"), "mlx-community/gemma-4-26b-a4b-it-4bit")   # not the slow 31B
        self.assertEqual(models.resolve("deepseek"), "mlx-community/DeepSeek-R1-0528-Qwen3-8B-4bit")
        self.assertEqual(models.resolve("inkling"), "lmstudio-community/Inkling-2-Mini-MLX-4bit")
        self.assertEqual(models.resolve("gpt-oss"), "mlx-community/gpt-oss-20b-MXFP4-Q8")
        self.assertEqual(models.resolve("google"), "mlx-community/gemma-4-26b-a4b-it-4bit")
        self.assertEqual(models.resolve("4b"), "mlx-community/Qwen3.5-4B-4bit")     # Qwen before Nemotron
        self.assertEqual(models.resolve("llama", 16), "mlx-community/Meta-Llama-3.1-8B-Instruct-4bit")
        self.assertEqual(models.resolve("mistral small"), "mlx-community/Mistral-Small-4-119B-2603-4bit")

    def test_picks_for_this_computer(self):
        with mock.patch.object(models, "missing", return_value=[]):
            o = models.overview(set())
        self.assertEqual(o["recommended"], "mlx-community/Qwen3.5-9B-4bit")
        self.assertEqual(o["smarter"], "mlx-community/Qwen4-35B-A3B-3bit")
        self.assertEqual(o["hardware"]["chip"], "Apple M5 Pro")
        self.assertEqual([f["id"] for f in o["families"]], list(models.FAMILIES))
        view = {m["id"]: m for m in o["catalog"]}
        self.assertEqual(view["mlx-community/Qwen3.5-9B-4bit"]["speed"], "fast")
        small = [dict(m, fit="too_big") if m["size_gb"] > 6 else m for m in o["catalog"]]
        self.assertIsNone(models.smarter(small, "mlx-community/Qwen3.5-9B-4bit"))

    def test_models_that_need_more_software_say_so(self):
        real = models.importlib.util.find_spec
        with mock.patch.object(models.importlib.util, "find_spec",
                               side_effect=lambda n: None if n == "mlx_audio" else real(n)):
            view = {m["id"]: m for m in models.catalog_view(set())}
        self.assertTrue(view["lmstudio-community/Inkling-2-Mini-MLX-4bit"]["update"])
        self.assertFalse(view["mlx-community/Qwen3.5-9B-4bit"]["update"])

    def test_a_computer_that_cannot_run_models(self):
        with mock.patch.object(models.hardware, "info", return_value=dict(M5_PRO, supported=False, bandwidth_gbs=None)):
            view = models.catalog_view(set())
        self.assertTrue(all(m["fit"] == "unknown" and m["speed"] is None for m in view))


if __name__ == "__main__":
    unittest.main()
