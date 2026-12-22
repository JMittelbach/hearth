"""MLX inference engine.

All MLX work runs on one dedicated thread. Other threads submit jobs and wait.

Cache strategy (see bench/RESULTS.md): for every session we keep a snapshot of the
model cache at the end of the last prompt, taken before generation. The next request
of that session usually starts with exactly those tokens, so only the new part
(the model's own reply plus tool results or the next user message) is processed.
This also works for hybrid models such as Qwen3.5, whose linear-attention state
cannot be rewound.

Jobs run by priority: interactive chats (0) before background agents (1), so a chat
never waits behind more than the agent step that is already running.
"""
import copy
import gc
import itertools
import logging
import queue
import threading
import time
from collections import OrderedDict

log = logging.getLogger("hearth.engine")

# Qwen-style templates drop the <think> block of earlier assistant turns as soon as a
# new user message arrives. That changes the start of the prompt and invalidates the
# cache. Rendering every turn the same way keeps prompts append-only.
_STRIP_CONDITION = "{%- if loop.index0 > ns.last_query_index %}"


class Cancelled(Exception):
    pass


class ContextFull(Exception):
    def __init__(self, tokens: int, limit: int):
        super().__init__(f"Context full: {tokens:,} of {limit:,} tokens")
        self.tokens, self.limit = tokens, limit


class NeedsCompaction(Exception):
    """The prompt is above the compaction threshold; nothing was processed."""

    def __init__(self, tokens: int):
        super().__init__(f"{tokens:,} tokens")
        self.tokens = tokens


class _Job:
    def __init__(self, fn, args, owner=None):
        self.fn, self.args, self.owner = fn, args, owner
        self.done = threading.Event()
        self.result = self.exc = None


class Engine:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.model = self.tok = self.template = None
        self.model_id = None
        self.state = "idle"          # idle | loading | ready | error
        self.error = None
        self.busy = False
        self.current = None           # session whose job is running
        self._caches = OrderedDict()  # session id -> (tokens, cache)
        self._last_used = time.time()
        self._jobs = queue.PriorityQueue()
        self._seq = itertools.count()
        threading.Thread(target=self._loop, name="engine", daemon=True).start()

    # ------------------------------------------------------------------ public API

    def status(self) -> dict:
        mem = None
        if self.state == "ready":
            import mlx.core as mx
            mem = round(mx.get_active_memory() / 1e9, 1)
        return {"state": self.state, "model": self.model_id or self.cfg["model"],
                "error": self.error, "busy": self.busy, "memory_gb": mem,
                "cached_sessions": len(self._caches)}

    def load(self, model_id: str | None = None):
        return self._call(self._load, model_id or self.cfg["model"])

    def load_async(self, model_id: str):
        threading.Thread(target=self._safe_load, args=(model_id,), daemon=True).start()

    def unload(self):
        return self._call(self._unload)

    def drop_session(self, session_id: str):
        return self._call(lambda: self._caches.pop(session_id, None) and None)

    def count_tokens(self, messages, tools, thinking, priority=0) -> int:
        return self._call(lambda: len(self._render(messages, tools, thinking)), priority=priority)

    def count_texts(self, texts, priority=0) -> list:
        """Token counts of plain strings (for planning compaction)."""
        def run():
            self._ensure_model()
            return [len(self.tok.encode(t or "", add_special_tokens=False)) for t in texts]
        return self._call(run, priority=priority)

    def generate(self, session_id, messages, tools, opts, on_text, should_stop) -> dict:
        """Run one model step. `on_text(str)` is called for every decoded piece.
        opts: thinking, on_progress, max_tokens, temperature, compact_at (raise
        NeedsCompaction above this prompt size), no_cache, priority.
        Returns {"text", "finish_reason", "stopped", "stats"}."""
        return self._call(self._generate, session_id, messages, tools, opts, on_text,
                          should_stop, priority=opts.get("priority", 0), owner=session_id)

    def waiting_for(self, session_id) -> bool:
        """True while another session's job holds the model."""
        return self.busy and self.current not in (None, session_id)

    # ------------------------------------------------------------------ worker

    def _call(self, fn, *args, priority=0, owner=None):
        job = _Job(fn, args, owner)
        self._jobs.put((priority, next(self._seq), job))
        job.done.wait()
        if job.exc is not None:
            raise job.exc
        return job.result

    def _loop(self):
        while True:
            try:
                _, _, job = self._jobs.get(timeout=30)
            except queue.Empty:
                self._idle_check()
                continue
            self.busy, self.current = True, job.owner
            try:
                job.result = job.fn(*job.args)
            except BaseException as e:  # noqa: BLE001 - passed to the caller
                job.exc = e
            finally:
                self.busy, self.current = False, None
                self._last_used = time.time()
                job.done.set()

    def _idle_check(self):
        idle_min = self.cfg.get("idle_unload_minutes") or 0
        if self.state == "ready" and idle_min and time.time() - self._last_used > idle_min * 60:
            log.info("unloading %s after %d idle minutes", self.model_id, idle_min)
            self._unload()

    def _safe_load(self, model_id):
        try:
            self.load(model_id)
        except Exception:  # noqa: BLE001 - state and error are set by _load
            pass

    def _load(self, model_id: str):
        if self.state == "ready" and self.model_id == model_id:
            return
        self._unload()
        self.state, self.error, self.model_id = "loading", None, model_id
        log.info("loading %s", model_id)
        t0 = time.time()
        try:
            from mlx_lm import load
            self.model, self.tok = load(model_id)
        except Exception as e:
            self.state, self.error = "error", f"{type(e).__name__}: {e}"
            self.model = self.tok = None
            log.exception("loading %s failed", model_id)
            raise
        tmpl = getattr(self.tok, "chat_template", None)
        self.template = (tmpl.replace(_STRIP_CONDITION, "{%- if true %}")
                         if isinstance(tmpl, str) and _STRIP_CONDITION in tmpl else None)
        self.state = "ready"
        log.info("loaded %s in %.1fs", model_id, time.time() - t0)

    def _unload(self):
        if self.model is None and self.state != "error":
            return
        import mlx.core as mx
        self.model = self.tok = self.template = None
        self._caches.clear()
        gc.collect()
        mx.clear_cache()
        self.state = "idle"

    def _ensure_model(self):
        if self.state != "ready":
            self._load(self.cfg["model"])

    # ------------------------------------------------------------------ inference

    def _render(self, messages, tools, thinking) -> list:
        self._ensure_model()
        kw = {"tools": tools or None, "add_generation_prompt": True, "tokenize": False,
              "enable_thinking": bool(thinking)}
        if self.template:
            kw["chat_template"] = self.template
        clean = [{k: v for k, v in m.items() if k in ("role", "content", "tool_calls")}
                 for m in messages]
        text = self.tok.apply_chat_template(clean, **kw)
        return self.tok.encode(text, add_special_tokens=False)

    def _take_cache(self, session_id, tokens):
        """Return (cache, n) where cache already holds tokens[:n]."""
        from mlx_lm.models.cache import (can_trim_prompt_cache, make_prompt_cache,
                                         trim_prompt_cache)
        entry = self._caches.pop(session_id, None)
        if entry is not None:
            ctoks, cache = entry
            n = len(ctoks)
            if n < len(tokens) and tokens[:n] == ctoks:
                return cache, n
            if can_trim_prompt_cache(cache):
                k = 0
                limit = min(n, len(tokens) - 1)
                while k < limit and ctoks[k] == tokens[k]:
                    k += 1
                if k > 0:
                    trim_prompt_cache(cache, n - k)
                    return cache, k
            log.info("cache miss for session %s", session_id)
        return make_prompt_cache(self.model), 0

    def _prefill(self, cache, tokens, should_stop, on_progress):
        import mlx.core as mx
        step = self.cfg.get("prefill_step", 512)
        arr = mx.array(tokens)
        for i in range(0, len(tokens), step):
            if should_stop():
                raise Cancelled()
            self.model(arr[None, i:i + step], cache=cache)
            mx.eval([c.state for c in cache])
            on_progress(min(i + step, len(tokens)), len(tokens))
        mx.clear_cache()

    def _generate(self, session_id, messages, tools, opts, on_text, should_stop):
        from mlx_lm import stream_generate
        from mlx_lm.sample_utils import make_sampler

        on_progress = opts.get("on_progress") or (lambda done, total: None)
        tokens = self._render(messages, tools, opts.get("thinking"))
        limit = self.cfg["max_context"]
        if opts.get("compact_at") and len(tokens) > opts["compact_at"]:
            raise NeedsCompaction(len(tokens))
        if len(tokens) >= limit:
            raise ContextFull(len(tokens), limit)

        t0 = time.perf_counter()
        cache, cached = self._take_cache(session_id, tokens)
        self._prefill(cache, tokens[cached:-1], should_stop, on_progress)
        prefill_s = time.perf_counter() - t0

        if not opts.get("no_cache"):
            self._caches[session_id] = (tokens[:-1], copy.deepcopy(cache))
            while len(self._caches) > max(1, self.cfg.get("cached_sessions", 3)):
                self._caches.popitem(last=False)

        if opts.get("temperature") is not None:
            sampler = make_sampler(temp=opts["temperature"], top_p=0.9, top_k=20)
        elif opts.get("thinking"):   # Qwen's recommended sampling settings
            sampler = make_sampler(temp=0.6, top_p=0.95, top_k=20)
        else:
            sampler = make_sampler(temp=0.7, top_p=0.8, top_k=20)
        max_tokens = min(opts.get("max_tokens") or self.cfg["max_tokens_per_step"],
                         limit - len(tokens))

        parts, ttft, last, stopped = [], None, None, False
        for resp in stream_generate(self.model, self.tok, tokens[-1:], max_tokens=max_tokens,
                                    sampler=sampler, prompt_cache=cache):
            if ttft is None:
                ttft = time.perf_counter() - t0
            if resp.text:
                parts.append(resp.text)
                on_text(resp.text)
            last = resp
            if should_stop():
                stopped = True
                break
        gen_tokens = last.generation_tokens if last else 0
        return {
            "text": "".join(parts),
            "finish_reason": None if stopped else (last.finish_reason if last else None),
            "stopped": stopped,
            "stats": {
                "prompt_tokens": len(tokens),
                "cached_tokens": cached,
                "new_tokens": len(tokens) - cached,
                "prefill_s": round(prefill_s, 3),
                "ttft_s": round(ttft or 0.0, 3),
                "gen_tokens": gen_tokens,
                "gen_tps": round(last.generation_tps, 1) if last else 0.0,
                "context_tokens": len(tokens) + gen_tokens,
                "context_limit": limit,
            },
        }
