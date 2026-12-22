#!/usr/bin/env python3
"""Kopernikus step-0 benchmark: MLX (in-process) vs. Ollama on the same model.

Tests
  prefill  cold prompt processing at several prompt lengths (time to first token)
  decode   generation speed for a long answer from a short prompt
  agent    a coding-agent session: large initial context (system prompt, tool
           definitions, pasted files), then N tool rounds that each append a
           tool result. Measures time to first token per turn and total time.
           MLX runs twice:
             naive   re-process the whole prompt every turn (stateless server)
             cached  keep a snapshot of the cache at the end of each prompt and
                     process only what is new (what Kopernikus will do)

Usage
  .venv/bin/python bench/agent_bench.py --engine ollama
  .venv/bin/python bench/agent_bench.py --engine mlx
  .venv/bin/python bench/report.py
"""
import argparse
import copy
import json
import platform
import subprocess
import sysconfig
import time
import urllib.request
import uuid
from pathlib import Path

RESULTS = Path(__file__).parent / "results"
STDLIB = Path(sysconfig.get_paths()["stdlib"])
OLLAMA = "http://127.0.0.1:11434"

# Sizes are in characters of Python source; report.py shows the real token counts.
PREFILL_CHARS = [14_000, 56_000, 112_000]  # roughly 4k / 16k / 32k tokens
AGENT_CTX_CHARS = 84_000                   # roughly 24k tokens of pasted files
TOOL_RESULT_CHARS = 9_000                  # roughly 2.5k tokens per tool result
AGENT_ROUNDS = 5
AGENT_MAX_TOKENS = 160
DECODE_MAX_TOKENS = 512
NUM_CTX = 65_536

SYSTEM = """You are a coding agent working inside the user's repository on their Mac.
You can read files, search the code, edit files and run shell commands through the
tools listed below. Work in small, verifiable steps:
1. Understand the task and the relevant code before changing anything.
2. Prefer reading the specific lines you need over reading whole files.
3. When you edit, make the smallest change that solves the problem, and keep the
   existing style of the file.
4. After an edit, run the relevant tests or commands to check the result.
5. Never run destructive commands (deleting files, force-pushing, rewriting
   history) without asking the user first.
Answer concisely. When you call a tool, say in one sentence why you call it."""

TOOLS = [
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Read a text file from the repository, optionally a line range.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Path relative to the repository root."},
            "start_line": {"type": "integer"}, "end_line": {"type": "integer"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "grep",
        "description": "Search the repository with a regular expression.",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string"}, "path": {"type": "string"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "edit_file",
        "description": "Replace an exact text snippet in a file.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "old_text": {"type": "string"},
            "new_text": {"type": "string"}},
            "required": ["path", "old_text", "new_text"]}}},
    {"type": "function", "function": {
        "name": "run_command",
        "description": "Run a shell command in the repository and return its output.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"}}, "required": ["command"]}}},
]

DECODE_PROMPT = ("Write a complete Python module that implements a thread-safe LRU cache "
                 "with per-entry time-to-live, a small command-line interface and unit "
                 "tests. Include docstrings. Output only the code.")


# --------------------------------------------------------------------------- corpus

def build_corpus() -> str:
    pkgs = ["asyncio", "email", "http", "json", "logging", "concurrent", "importlib",
            "urllib", "xml", "unittest", "multiprocessing", "sqlite3", "wsgiref"]
    files = sorted(STDLIB.glob("*.py"))
    for pkg in pkgs:
        files += sorted(p for p in (STDLIB / pkg).rglob("*.py") if "test" not in p.parts)
    parts = []
    for p in files:
        parts.append(f"### {p.relative_to(STDLIB)}\n```python\n"
                     f"{p.read_text(errors='replace')}\n```\n\n")
    return "".join(parts)


CORPUS = build_corpus()


def segment(offset: int, nchars: int) -> str:
    assert offset + nchars <= len(CORPUS), "corpus too small"
    return CORPUS[offset:offset + nchars]


def prefill_messages(nchars: int, i: int) -> list:
    return [
        {"role": "system", "content": f"[session {uuid.uuid4().hex}]\n{SYSTEM}"},
        {"role": "user", "content": segment(200_000 * i, nchars)
         + "\n\nSummarize the code above in one sentence."},
    ]


def agent_initial_messages() -> list:
    ctx = segment(1_000_000, AGENT_CTX_CHARS)
    return [
        {"role": "system", "content": f"[session {uuid.uuid4().hex}]\n{SYSTEM}"},
        {"role": "user", "content":
            "I am working on this Python code base. The files I have open are pasted "
            f"below.\n\n{ctx}\n\nTask: review this code for thread-safety problems. "
            "Use the tools to inspect any further files you need, then summarize what "
            "you found and propose minimal fixes."},
    ]


def tool_result(i: int) -> str:
    return "```\n" + segment(2_000_000 + i * TOOL_RESULT_CHARS, TOOL_RESULT_CHARS) + "\n```"


# --------------------------------------------------------------------------- ollama

class OllamaEngine:
    def __init__(self, model: str):
        self.model = model

    def chat(self, messages, max_tokens, tools=None, keep_alive="15m"):
        body = {"model": self.model, "messages": messages, "stream": True,
                "think": False, "keep_alive": keep_alive,
                "options": {"num_ctx": NUM_CTX, "temperature": 0, "seed": 0,
                            "num_predict": max_tokens, "presence_penalty": 0}}
        if tools:
            body["tools"] = tools
        req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        t0 = time.perf_counter()
        ttft_client, content, tool_calls, final = None, [], [], None
        with urllib.request.urlopen(req, timeout=3600) as r:
            for line in r:
                if not line.strip():
                    continue
                ev = json.loads(line)
                if "error" in ev:
                    raise RuntimeError(ev["error"])
                msg = ev.get("message") or {}
                if ttft_client is None and (msg.get("content") or msg.get("tool_calls")):
                    ttft_client = time.perf_counter() - t0
                if msg.get("content"):
                    content.append(msg["content"])
                if msg.get("tool_calls"):
                    tool_calls.extend(msg["tool_calls"])
                if ev.get("done"):
                    final = ev
        wall = time.perf_counter() - t0
        ns = 1e9
        pe_n, pe_s = final.get("prompt_eval_count", 0), final.get("prompt_eval_duration", 0) / ns
        ev_n, ev_s = final.get("eval_count", 0), final.get("eval_duration", 0) / ns
        assistant = {"role": "assistant", "content": "".join(content)}
        if tool_calls:
            assistant["tool_calls"] = tool_calls
        return {
            "prefill_tokens": pe_n, "prefill_s": pe_s,
            "ttft_s": pe_s + (ev_s / ev_n if ev_n else 0.0),
            "ttft_client_s": ttft_client,
            "gen_tokens": ev_n, "gen_tps": ev_n / ev_s if ev_s else 0.0,
            "load_s": final.get("load_duration", 0) / ns, "wall_s": wall,
        }, assistant

    def warmup(self):
        self.chat([{"role": "user", "content": "Hi"}], 4)

    def unload(self):
        body = json.dumps({"model": self.model, "keep_alive": 0}).encode()
        urllib.request.urlopen(urllib.request.Request(
            OLLAMA + "/api/generate", data=body,
            headers={"Content-Type": "application/json"}), timeout=120).read()

    def info(self):
        ps = json.loads(urllib.request.urlopen(OLLAMA + "/api/ps").read())
        ver = json.loads(urllib.request.urlopen(OLLAMA + "/api/version").read())
        return {"version": ver.get("version"), "ps": ps.get("models")}


def run_ollama(model: str) -> dict:
    eng = OllamaEngine(model)
    eng.warmup()
    out = {"engine": "ollama", "model": model, "prefill": [], "agent": {}}
    for i, n in enumerate(PREFILL_CHARS):
        m, _ = eng.chat(prefill_messages(n, i), 1)
        m["chars"] = n
        out["prefill"].append(m)
        print(f"prefill {n:>7} chars: {m['prefill_tokens']:>6} tok "
              f"{m['prefill_s']:6.2f}s  ({m['prefill_tokens'] / m['prefill_s']:.0f} tok/s)")
    m, _ = eng.chat([{"role": "user", "content": DECODE_PROMPT}], DECODE_MAX_TOKENS)
    out["decode"] = m
    print(f"decode: {m['gen_tokens']} tok at {m['gen_tps']:.1f} tok/s")

    messages, turns = agent_initial_messages(), []
    t0 = time.perf_counter()
    for r in range(AGENT_ROUNDS + 1):
        m, assistant = eng.chat(messages, AGENT_MAX_TOKENS, tools=TOOLS)
        m["turn"] = r
        turns.append(m)
        print(f"agent turn {r}: prompt {m['prefill_tokens']:>6} tok, "
              f"ttft {m['ttft_s']:6.2f}s, gen {m['gen_tokens']} tok")
        if r == AGENT_ROUNDS:
            break
        messages += [assistant, {"role": "tool", "content": tool_result(r)}]
    out["agent"]["ollama"] = {"turns": turns, "session_s": time.perf_counter() - t0}
    out["info"] = eng.info()
    eng.unload()
    return out


# --------------------------------------------------------------------------- mlx

class MLXEngine:
    def __init__(self, repo: str, prefill_step: int):
        import mlx.core as mx
        from mlx_lm import load, stream_generate
        from mlx_lm.models.cache import make_prompt_cache
        from mlx_lm.sample_utils import make_sampler
        self.mx, self.stream_generate, self.make_prompt_cache = mx, stream_generate, make_prompt_cache
        t0 = time.perf_counter()
        self.model, self.tok = load(repo)
        self.load_s = time.perf_counter() - t0
        self.sampler = make_sampler(temp=0.0)
        self.step = prefill_step

    def render(self, messages, tools=None) -> list:
        text = self.tok.apply_chat_template(messages, tools=tools, add_generation_prompt=True,
                                            tokenize=False, enable_thinking=False)
        return self.tok.encode(text, add_special_tokens=False)

    def _prefill(self, cache, tokens):
        mx = self.mx
        arr = mx.array(tokens)
        for i in range(0, len(tokens), self.step):
            self.model(arr[None, i:i + self.step], cache=cache)
            mx.eval([c.state for c in cache])
        mx.clear_cache()

    def run(self, tokens, max_tokens, cache=None, cached_len=0, snapshot=False):
        """`cache` already holds tokens[:cached_len]. Process tokens[cached_len:-1],
        optionally snapshot the cache, then generate starting from the last token."""
        t0 = time.perf_counter()
        if cache is None:
            cache, cached_len = self.make_prompt_cache(self.model), 0
        self._prefill(cache, tokens[cached_len:-1])
        prefill_s = time.perf_counter() - t0
        snap, snap_s = None, 0.0
        if snapshot:
            t1 = time.perf_counter()
            snap = copy.deepcopy(cache)
            snap_s = time.perf_counter() - t1
        ttft, text, last = None, [], None
        for resp in self.stream_generate(self.model, self.tok, tokens[-1:],
                                         max_tokens=max_tokens, sampler=self.sampler,
                                         prompt_cache=cache):
            if ttft is None:
                ttft = time.perf_counter() - t0
            text.append(resp.text)
            last = resp
        return {
            "prompt_tokens": len(tokens),
            "prefill_tokens": len(tokens) - cached_len, "prefill_s": prefill_s,
            "snapshot_s": snap_s, "ttft_s": ttft,
            "gen_tokens": last.generation_tokens, "gen_tps": last.generation_tps,
            "peak_mem_gb": last.peak_memory, "wall_s": time.perf_counter() - t0,
        }, snap, "".join(text)


def agent_mlx(eng: MLXEngine, cached: bool) -> dict:
    messages, turns = agent_initial_messages(), []
    snap, snap_tokens = None, []
    t0 = time.perf_counter()
    for r in range(AGENT_ROUNDS + 1):
        tokens = eng.render(messages, TOOLS)
        hit = None
        if cached and snap is not None:
            hit = tokens[:len(snap_tokens)] == snap_tokens
        if hit:
            m, new_snap, text = eng.run(tokens, AGENT_MAX_TOKENS, snap, len(snap_tokens),
                                        snapshot=True)
        else:
            m, new_snap, text = eng.run(tokens, AGENT_MAX_TOKENS, snapshot=cached)
        snap, snap_tokens = new_snap, tokens[:-1]
        m.update(turn=r, cache_hit=hit)
        turns.append(m)
        print(f"  turn {r}: prompt {m['prompt_tokens']:>6} tok, processed "
              f"{m['prefill_tokens']:>6}, ttft {m['ttft_s']:6.2f}s, gen {m['gen_tokens']} tok"
              + ("" if hit is None else f", cache {'hit' if hit else 'MISS'}"))
        if r == AGENT_ROUNDS:
            break
        messages += [{"role": "assistant", "content": text},
                     {"role": "tool", "content": tool_result(r)}]
    return {"turns": turns, "session_s": time.perf_counter() - t0}


def run_mlx(repo: str, prefill_step: int) -> dict:
    import mlx.core as mx
    eng = MLXEngine(repo, prefill_step)
    eng.run(eng.render([{"role": "user", "content": "Hi"}]), 4)  # warm-up
    out = {"engine": "mlx", "model": repo, "prefill_step": prefill_step,
           "load_s": eng.load_s, "prefill": [], "agent": {}}
    for i, n in enumerate(PREFILL_CHARS):
        m, _, _ = eng.run(eng.render(prefill_messages(n, i)), 1)
        m["chars"] = n
        out["prefill"].append(m)
        print(f"prefill {n:>7} chars: {m['prefill_tokens']:>6} tok "
              f"{m['prefill_s']:6.2f}s  ({m['prefill_tokens'] / m['prefill_s']:.0f} tok/s)")
    m, _, _ = eng.run(eng.render([{"role": "user", "content": DECODE_PROMPT}]), DECODE_MAX_TOKENS)
    out["decode"] = m
    print(f"decode: {m['gen_tokens']} tok at {m['gen_tps']:.1f} tok/s")
    for mode in ("naive", "cached"):
        print(f"agent ({mode})")
        out["agent"][mode] = agent_mlx(eng, cached=(mode == "cached"))
    out["info"] = {"mlx": mx.__version__, "peak_mem_gb": mx.get_peak_memory() / 1e9}
    return out


# --------------------------------------------------------------------------- main

def machine() -> dict:
    sh = lambda c: subprocess.run(c, shell=True, capture_output=True, text=True).stdout.strip()
    return {"chip": sh("sysctl -n machdep.cpu.brand_string"),
            "ram_gb": int(sh("sysctl -n hw.memsize")) // 2**30,
            "macos": platform.mac_ver()[0]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", choices=["mlx", "ollama"], required=True)
    ap.add_argument("--mlx-model", default="mlx-community/Qwen3.5-9B-4bit")
    ap.add_argument("--ollama-model", default="qwen3.5:9b")
    ap.add_argument("--prefill-step", type=int, default=2048)
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    out = run_mlx(a.mlx_model, a.prefill_step) if a.engine == "mlx" else run_ollama(a.ollama_model)
    out["machine"] = machine()
    out["timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{a.engine}{('_' + a.tag) if a.tag else ''}.json"
    path.write_text(json.dumps(out, indent=2))
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
