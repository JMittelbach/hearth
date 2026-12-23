"""MLX inference engine.

All MLX work runs on one dedicated thread. Other threads submit jobs and wait.

Cache strategy (see bench/RESULTS.md): for every session we keep a snapshot of the
model cache at the end of the last prompt, taken before generation. The next request
of that session usually starts with exactly those tokens, so only the new part
(the model's own reply plus tool results or the next user message) is processed.
This also works for hybrid models such as Qwen3.5, whose linear-attention state
cannot be rewound.

Three more shortcuts on top of that:
- the live cache: after a step, the cache the model generated with already holds its
  own reply. If the next prompt starts with exactly those tokens (it usually does), it
  is used directly and the reply is not processed a second time.
- the shared prefix: every chat starts with the same system prompt and tool list. That
  part is processed once (ahead of time by warm()) and copied into every new chat.
- warm(): loads the model and prepares the shared prefix while nobody is waiting.

Caches also go to disk (kvstore.py) when they leave memory: when a chat's cache makes
room for others, when the model is unloaded, and when Kopernikus shuts down. A chat
that comes back loads its file instead of reading the whole conversation again.

Jobs run by priority: interactive chats (0) before background agents (1) before
background housekeeping (2), so a chat never waits behind more than the job that is
already running. Housekeeping jobs give way as soon as anything else is queued.
"""
import copy
import gc
import itertools
import json
import logging
import queue
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path

from . import dialects
from .kvstore import MIN_TOKENS, KVStore, base_name

log = logging.getLogger("kopernikus.engine")

# Qwen-style templates drop the <think> block of earlier assistant turns as soon as a
# new user message arrives. That changes the start of the prompt and invalidates the
# cache. Rendering every turn the same way keeps prompts append-only.
_STRIP_CONDITION = "{%- if loop.index0 > ns.last_query_index %}"

# Asked of the model, with the images, before a message with images goes to the chat.
DESCRIBE_PROMPT = """The user attached this image to a message for a coding assistant that cannot see images. Describe it for that assistant: say what kind of image it is (screenshot of an error, UI, diagram, photo, ...), transcribe all visible text exactly (code, error messages, labels), and note anything else that matters for the user's request.

The user's message: {text}"""

# Appended when a thought reaches its budget (reasoning effort low or medium).
FORCE_ANSWER = "\n\nI have thought about this enough; time to act.\n</think>\n\n"
BACKGROUND = 2  # priority of housekeeping jobs

# A small model sometimes falls into a loop and writes the same text until the length
# limit, which takes minutes. When the end of a reply is one piece of text repeated
# LOOP_COPIES times over LOOP_WINDOW characters, the reply is stopped. Tool calls are
# not checked: a file the model writes may well repeat itself.
LOOP_WINDOW = 3000
LOOP_COPIES = 3
TOOL_OPEN, TOOL_CLOSE = "<tool_call>", "</tool_call>"


def loop_period(text: str) -> int:
    """Length of the piece of text that the end of `text` keeps repeating, else 0."""
    if len(text) < LOOP_WINDOW:
        return 0
    s = text[-LOOP_WINDOW:]
    probe = s[-24:]
    for p in range(1, LOOP_WINDOW // LOOP_COPIES + 1):
        if s[-24 - p:-p] == probe and s[p:] == s[:-p]:
            return p
    return 0


def cut_repeats(text: str, period: int) -> str:
    """`text` with a repeated end reduced to a single copy."""
    i = len(text) - period - 1
    while i >= 0 and text[i] == text[i + period]:
        i -= 1
    return text[:i + 1 + period]


class Cancelled(Exception):
    pass


class NotDownloaded(RuntimeError):
    """The model is not on this computer, and only a message from the user may download it."""

    def __init__(self, model_id: str):
        super().__init__(f"{model_id} is not downloaded yet")
        self.model_id = model_id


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


class VlmText:
    """A model from mlx-vlm behind mlx-lm's model interface, for text generation. Used for
    the newest architectures, which only mlx-vlm runs so far (Qwen4). Positions are passed
    explicitly, so the image state mlx-vlm keeps inside the model never leaks into a chat."""

    def __init__(self, vlm):
        self.vlm = vlm
        self.language_model = vlm.language_model
        self.config = getattr(vlm, "config", None)
        self._fa = getattr(getattr(self.language_model, "model", None), "fa_idx", None)

    def __call__(self, inputs, cache=None, **kwargs):
        import mlx.core as mx
        offset = 0
        if cache:
            c = cache[self._fa] if self._fa is not None else next(
                (x for x in cache if hasattr(x, "offset")), None)
            offset = int(getattr(c, "offset", 0) or 0)
        pos = mx.broadcast_to(mx.arange(offset, offset + inputs.shape[-1])[None], inputs.shape)
        out = self.language_model(inputs, cache=cache, position_ids=pos)
        return getattr(out, "logits", out)

    def make_cache(self):
        return self.language_model.make_cache()

    @property
    def layers(self):
        return self.language_model.layers


class Engine:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.model = self.tok = self.template = None
        self.model_id = None
        self.model_path = None        # local folder of the loaded model
        self.backend = None           # "lm" (mlx-lm) or "vlm" (mlx-vlm, see VlmText)
        self.efforts = None           # reasoning levels the chat template itself knows
        self.downloads = None         # models.Downloads, set by the server
        self._local = {}              # model id -> (checked at, downloaded?)
        self._expect = {}             # model id -> (checked at, what it can do before it loads)
        self.state = "idle"          # idle | downloading | loading | ready | error
        self.error = None
        self.busy = False
        self.current = None           # session whose job is running
        self._caches = OrderedDict()  # session id -> (tokens, cache) at the end of the prompt
        self._live = None             # (session id, tokens, cache) right after the last reply
        self._base = None             # (tokens, cache) of the shared system prompt + tools
        self.kv = KVStore(cfg)        # caches on disk (see kvstore.py)
        self._kv_key = None           # model key of the loaded model's cache files
        self._pending = OrderedDict() # name -> (tokens, cache) waiting to be written to disk
        self._flush_queued = False
        self._on_disk = {}            # name -> the tokens its file holds
        self.can_think = True         # the chat template supports a thinking switch
        self.dialect = dialects.QWEN  # how the model writes thinking and tool calls
        self.opened = False           # the last prompt ended inside a thought
        self._opens = False
        self.sampling = None          # the model's own sampling settings (generation_config.json)
        self.has_vision = False       # the checkpoint ships an image encoder
        self._think_end = None        # token id of </think>
        self._vision = None           # (vision-language model, processor), sharing our weights
        self._im_start = None         # token id of <|im_start|>
        self._system_tok = None       # token id of "system" (follows <|im_start|>)
        self._enc = None              # (text, tokens, cuts) of the last prompt
        self._enc_checks = 0
        self._im_start_ok = True
        self._last_used = time.time()
        self._jobs = queue.PriorityQueue()
        self._seq = itertools.count()
        threading.Thread(target=self._loop, name="engine", daemon=True).start()

    # ------------------------------------------------------------------ public API

    def status(self) -> dict:
        mem = None
        if self.state == "ready":
            import mlx.core as mx
            mem = round(mx.get_active_memory() / 2 ** 30, 1)
        model = self.model_id or self.cfg["model"]
        from . import models
        out = {"state": self.state, "model": model, "label": models.label(model),
               "error": self.error, "busy": self.busy, "memory_gb": mem,
               "cached_sessions": len(self._caches), "shared_prefix": bool(self._base),
               **self.abilities(model),
               "local": self.state == "ready" or self.is_local(model)}
        if self.state == "downloading" and self.downloads is not None:
            out["download"] = self.downloads.get(model)
        return out

    def abilities(self, model_id: str) -> dict:
        """Can the model think, can it look at images? The loaded model knows; for one that is
        not loaded (just after a start, after a switch or an idle unload) its downloaded files
        say it, else the catalog. The flags of the last loaded model would be wrong here."""
        if self.model is not None and self.model_id == model_id:
            return {"thinking": self.can_think, "vision": self.has_vision}
        hit = self._expect.get(model_id)
        if hit and time.time() - hit[0] < 10:
            return hit[1]
        from . import models
        out, path = None, models.local_path(model_id)
        if path is not None:
            try:
                cfg = json.loads((Path(path) / "config.json").read_text())
            except (OSError, ValueError):
                cfg = None
            if isinstance(cfg, dict):
                tmpl = _snapshot_template(path)
                caps = model_capabilities(cfg, tmpl, dialects.detect(tmpl))
                out = {"thinking": caps["thinking"], "vision": caps["vision"] and _vision_runtime()}
        if out is None:
            m = models.entry(model_id) or {}
            out = {"thinking": bool(m.get("thinking", True)), "vision": bool(m.get("vision")) and _vision_runtime()}
        self._expect[model_id] = (time.time(), out)
        return out

    def is_local(self, model_id: str) -> bool:
        """The model is downloaded completely (checked at most every few seconds)."""
        hit = self._local.get(model_id)
        if hit and time.time() - hit[0] < 3:
            return hit[1]
        from . import models
        ok = models.local_path(model_id) is not None
        self._local[model_id] = (time.time(), ok)
        return ok

    def load(self, model_id: str | None = None):
        return self._call(self._load, model_id or self.cfg["model"])

    def load_async(self, model_id: str):
        threading.Thread(target=self._safe_load, args=(model_id,), daemon=True).start()

    def unload(self):
        return self._call(self._unload)

    def drop_session(self, session_id: str):
        """Forget a chat's caches, in memory and on disk. Returns at once."""
        self.kv.forget(session_id)

        def run():
            self._caches.pop(session_id, None)
            self._pending.pop(session_id, None)
            self._on_disk.pop(session_id, None)
            if self._live and self._live[0] == session_id:
                self._live = None
            self.kv.forget(session_id)  # again, in case a write was under way
        self._jobs.put((0, next(self._seq), _Job(run, ())))

    def flush(self, timeout: float = 8.0) -> bool:
        """Write the caches in memory to disk (on shutdown), so chats go on where they
        were after a restart. Waits at most `timeout` seconds."""
        if self._kv_key is None or not self.kv.enabled() or not (
                self._caches or self._pending or self._base):
            return True
        job = _Job(self._persist_all, ())
        self._jobs.put((-1, next(self._seq), job))    # before anything else that waits
        return job.done.wait(timeout)

    def warm(self, messages=None, tools=None, effort=None):
        """Load the model in the background and, given a sample chat (system prompt and
        one user message), process the shared prefix. Returns at once."""
        self._submit(self._warm, messages, tools, effort)

    def prewarm(self, key, messages, tools, thinking=False, effort=None) -> bool:
        """Process the prompt of `messages` (no generation) and keep the cache under
        `key`. A key "<session>~tidy" is picked up by that session's next request.
        Runs only when nothing else is waiting and gives way as soon as something is.
        Returns True when the cache is ready."""
        try:
            return self._call(self._prewarm, key, messages, tools, thinking, effort,
                              priority=BACKGROUND)
        except Cancelled:
            return False

    def describe_images(self, paths, text="", should_stop=None, priority=0) -> str:
        """Let the model look at images and describe them in text (see _describe)."""
        return self._call(self._describe, list(paths), text, should_stop or (lambda: False),
                          priority=priority)

    def others_waiting(self) -> bool:
        """True when a job is queued (background work should give way)."""
        return self._others_waiting()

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
        opts: thinking, effort (the chat's reasoning effort), on_progress, max_tokens,
        temperature, compact_at (raise NeedsCompaction above this prompt size), no_cache,
        priority.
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

    def _submit(self, fn, *args):
        def run():
            try:
                fn(*args)
            except Cancelled:
                pass
            except Exception:  # noqa: BLE001 - housekeeping must never break anything
                log.exception("background job failed")
        self._jobs.put((BACKGROUND, next(self._seq), _Job(run, ())))

    def _others_waiting(self) -> bool:
        return not self._jobs.empty()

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

    def _load(self, model_id: str, download: bool = True, should_stop=None):
        if self.state == "ready" and self.model_id == model_id:
            return
        if not download and not self.is_local(model_id):
            raise NotDownloaded(model_id)
        self._unload()
        self.state, self.error, self.model_id = "loading", None, model_id
        log.info("loading %s", model_id)
        t0 = time.time()
        try:
            path = self._fetch(model_id, should_stop)
            self.state = "loading"
            t0 = time.time()
            self.backend = _backend(path)
            if self.backend == "vlm":
                self.model, self.tok, self._vision = _load_vlm(path)
            else:
                from mlx_lm import load
                self.model, self.tok = load(str(path))
            self.model_path = path
            self._kv_key = KVStore.model_key(model_id, path) if self.backend == "lm" else None
        except Cancelled:
            self.state, self.model_id = "idle", None      # the download goes on by itself
            raise
        except Exception as e:
            self.state, self.error = "error", _load_error(e)
            self.model = self.tok = self._vision = None
            log.exception("loading %s failed", model_id)
            raise
        tmpl = getattr(self.tok, "chat_template", None)
        self.dialect = dialects.detect(tmpl)
        self.template = (tmpl.replace(_STRIP_CONDITION, "{%- if true %}")
                         if isinstance(tmpl, str) and _STRIP_CONDITION in tmpl else None)
        caps = model_capabilities(getattr(self.model, "config", None), tmpl, self.dialect)
        self.can_think, self.efforts = caps["thinking"], caps["efforts"]
        self.sampling = _sampling(path, self.dialect)
        # Images go through mlx-vlm's Qwen path; for the other families it is not tested yet.
        if self.backend == "vlm":
            self.has_vision = self._vision is not None and self.dialect is dialects.QWEN
        else:
            self.has_vision = (self.dialect is dialects.QWEN and (caps["vision"] or _snapshot_has_vision(path))
                               and _vision_runtime())
        vocab = self.tok.get_vocab()
        close = self.dialect.think_close
        self._think_end = vocab.get(close) if close else None
        self._im_start = vocab.get("<|im_start|>")
        ids = self.tok.encode("system", add_special_tokens=False)
        self._system_tok = ids[0] if len(ids) == 1 else None
        self._enc, self._enc_checks, self._im_start_ok = None, 0, True
        self._local[model_id] = (time.time(), True)
        self.state = "ready"
        log.info("loaded %s (%s, %s format) in %.1fs", model_id, "mlx-vlm" if self.backend == "vlm" else "mlx-lm",
                 self.dialect.name, time.time() - t0)

    def _fetch(self, model_id: str, should_stop=None) -> Path:
        """The model's local folder, downloading it first (with progress) if needed. When
        the user stops waiting, the download continues in the background."""
        from . import models
        path = models.local_path(model_id)
        if path is not None:
            return path
        if self.downloads is None:      # no download manager (tests, scripts)
            from huggingface_hub import snapshot_download
            return Path(snapshot_download(model_id, allow_patterns=models.PATTERNS))
        self.state = "downloading"
        log.info("downloading %s", model_id)
        self.downloads.start(model_id)
        while True:
            job = self.downloads.get(model_id) or {"state": "error"}
            if job["state"] != "downloading":
                break
            if should_stop and should_stop():
                raise Cancelled()
            time.sleep(0.2)
        if job.get("state") != "done":
            raise RuntimeError(job.get("error") or "The download was stopped")
        path = models.local_path(model_id)
        if path is None:
            raise RuntimeError("The download finished, but some model files are missing")
        return path

    def _unload(self):
        if self.model is None and self.state != "error":
            return
        import mlx.core as mx
        try:
            self._persist_all()         # chats go on from disk once the model is back
        except Exception:  # noqa: BLE001 - unloading must not fail
            log.exception("could not save the caches")
        self.model = self.tok = self.template = None
        self.model_id = self.model_path = self.backend = self.efforts = self.sampling = None
        self.dialect = dialects.QWEN
        self._vision = None
        self._caches.clear()
        self._pending.clear()
        self._on_disk.clear()
        self._kv_key = None
        self._live = self._base = self._enc = None
        gc.collect()
        mx.clear_cache()
        self.state = "idle"

    def _ensure_model(self, download: bool = False, should_stop=None):
        """Load the model if needed. Only work the user asked for (a message) may download
        it; warming up, counting and tidying never start a download."""
        if self.state != "ready":
            self._load(self.cfg["model"], download=download, should_stop=should_stop)

    # ------------------------------------------------------------------ inference

    def _render(self, messages, tools, thinking, generation=True, effort=None) -> list:
        self._ensure_model()
        d = self.dialect
        msgs, tools = d.to_template(messages, tools)
        kw = {"tools": tools or None, "add_generation_prompt": generation, "tokenize": False,
              **d.template_kwargs(thinking)}
        level = self._native_effort(effort, thinking)
        if level is not None:
            # The template writes the effort into the system block. It stays the chat's
            # effort on every step, so the prompt keeps its start and the cache stays valid.
            kw["reasoning_effort"] = level
            if "enable_thinking" in kw:
                kw["enable_thinking"] = None
        if self.template:
            kw["chat_template"] = self.template
        text = self.tok.apply_chat_template(msgs, **kw)
        if d is dialects.QWEN and level not in (None, "off") and generation and not thinking:
            text += "</think>"          # this step acts without thinking first
        if generation:
            self._opens = d.prompt_opens(text)
        return self._encode(text)

    def _native_effort(self, effort, thinking):
        """The template's own reasoning level for a chat's effort (off, low, medium,
        high), or None when the template has no such levels."""
        levels = self.efforts
        if not levels:
            return None
        effort = effort or ("high" if thinking else "off")
        off = next((x for x in levels if x in ("off", "none", "minimal")), None)
        on = [x for x in levels if x not in ("off", "none", "minimal")]
        if effort == "off" or not on:
            if off:
                return off
            # no level for "off": the thinking switch decides, or else the lowest level
            switch = "enable_thinking" in self.dialect.template_kwargs(False)
            return None if switch or not on else on[0]
        return {"low": on[0], "high": on[-1]}.get(effort, on[len(on) // 2])

    def _encode(self, text: str) -> list:
        """Tokenize a prompt, reusing the tokens of the last prompt up to the last
        <|im_start|> both share. Special tokens split the text, so the part before one
        always tokenizes the same way. Checked against a full encode a few times."""
        marker = "<|im_start|>"
        prev = self._enc
        tokens = None
        if prev is not None and self._im_start is not None and self._im_start_ok:
            ptext, ptoks, cuts = prev
            for cpos, tpos in reversed(cuts):
                if text.startswith(ptext[:cpos]):
                    tokens = ptoks[:tpos] + self.tok.encode(text[cpos:], add_special_tokens=False)
                    break
        full = None
        if tokens is None or self._enc_checks < 3:
            full = self.tok.encode(text, add_special_tokens=False)
            if tokens is not None:
                self._enc_checks += 1
                if tokens != full:
                    log.warning("incremental tokenizing does not match; turned off")
                    self._im_start_ok = False
                    self._enc = None
            tokens = full
        if not self._im_start_ok:
            return tokens
        cuts, cpos, tpos = [], text.find(marker), 0
        for i, t in enumerate(tokens):
            if t == self._im_start:
                if cpos < 0:
                    break
                cuts.append((cpos, i))
                cpos = text.find(marker, cpos + 1)
        self._enc = (text, tokens, cuts)
        return tokens

    def _boundary(self, tokens) -> int:
        """End of the system part: the <|im_start|> of the first message that is not a
        system message (some templates put the tool list and the system prompt into two
        system blocks)."""
        start, system = self._im_start, self._system_tok
        seen = 0
        for i, t in enumerate(tokens):
            if t == start:
                seen += 1
                if seen >= 2 and (system is None or i + 1 >= len(tokens) or tokens[i + 1] != system):
                    return i
        return 0

    def _take_cache(self, session_id, tokens, keep=False):
        """Return (cache, n) where the cache already holds tokens[:n], n < len(tokens).
        keep=True leaves the stored caches untouched (the caller gets a copy)."""
        from mlx_lm.models.cache import (can_trim_prompt_cache, make_prompt_cache,
                                         trim_prompt_cache)
        live = self._live
        if live is not None and live[0] == session_id:
            ltoks = live[1]
            if len(ltoks) < len(tokens) and tokens[:len(ltoks)] == ltoks:
                if keep:
                    return copy.deepcopy(live[2]), len(ltoks)
                self._live = None
                self._caches.pop(session_id, None)
                return live[2], len(ltoks)
        entry = self._caches.get(session_id) if keep else self._caches.pop(session_id, None)
        if entry is not None:
            ctoks, cache = entry
            n = len(ctoks)
            if n < len(tokens) and tokens[:n] == ctoks:
                return (copy.deepcopy(cache) if keep else cache), n
        # a compacted chat: the background tidy already read the new, shorter prompt
        staged = self._caches.get(f"{session_id}~tidy") if session_id else None
        if staged is not None and len(staged[0]) < len(tokens) and \
                tokens[:len(staged[0])] == staged[0]:
            if keep:
                return copy.deepcopy(staged[1]), len(staged[0])
            del self._caches[f"{session_id}~tidy"]
            return staged[1], len(staged[0])
        # left memory a moment ago and still waiting to be written to disk
        pend = self._pending.get(session_id) if session_id else None
        if pend is not None and len(pend[0]) < len(tokens) and tokens[:len(pend[0])] == pend[0]:
            if keep:
                return copy.deepcopy(pend[1]), len(pend[0])
            del self._pending[session_id]
            return pend[1], len(pend[0])
        if entry is not None:
            ctoks, cache = entry
            n = len(ctoks)
            if not keep and can_trim_prompt_cache(cache):
                k = 0
                limit = min(n, len(tokens) - 1)
                while k < limit and ctoks[k] == tokens[k]:
                    k += 1
                if k > 0:
                    trim_prompt_cache(cache, n - k)
                    return cache, k
            log.info("cache miss for session %s", session_id)
        base = self._base
        b = len(base[0]) if base is not None else 0
        if not (b and b < len(tokens) and tokens[:b] == base[0]):
            b = 0
        hit = self._load_saved(session_id, tokens, keep, longer_than=b)
        if hit is not None:
            return hit
        if b:
            return copy.deepcopy(base[1]), b
        return make_prompt_cache(self.model), 0

    # ------------------------------------------------------------------ caches on disk

    def _load_saved(self, name, tokens, keep=False, exact=False, longer_than=0):
        """(cache, n) from the cache file `name` if it holds the start of `tokens`."""
        if not name or "~" in name or self._kv_key is None:
            return None
        try:
            hit = self.kv.load(self._kv_key, name, tokens, exact=exact,
                               longer_than=longer_than, delete_stale=not keep)
        except Exception:  # noqa: BLE001 - a cache file is only a shortcut
            log.exception("could not read the cache file of %s", name)
            return None
        if hit is not None:
            self._on_disk[name] = list(tokens[:hit[1]])
        return hit

    def _queue_save(self, name, entry, force=False):
        """Write a cache that leaves memory to disk soon, in the background. Short chats
        are not worth a file (`force` is for the shared prefix)."""
        if (self._kv_key is None or "~" in name or not self.kv.enabled()
                or (len(entry[0]) < MIN_TOKENS and not force)):
            return
        self._pending[name] = entry
        self._pending.move_to_end(name)
        if not self._flush_queued:
            self._flush_queued = True
            self._submit(self._flush_pending)

    def _flush_pending(self):
        """Background job: write one waiting cache, then queue itself again, so a chat
        that wants the model waits for one write (a fraction of a second) at most."""
        self._flush_queued = False
        if self._pending:
            name, (tokens, cache) = self._pending.popitem(last=False)
            self._persist(name, tokens, cache)
        if self._pending:
            self._flush_queued = True
            self._submit(self._flush_pending)

    def _persist(self, name, tokens, cache):
        if self._kv_key is None:
            return
        saved = self._on_disk.get(name)
        if saved is not None and saved == tokens and self.kv.path(self._kv_key, name).exists():
            return                      # the file already holds exactly this
        try:
            if self.kv.save(self._kv_key, name, tokens, cache):
                self._on_disk[name] = tokens
        except Exception:  # noqa: BLE001 - a cache that is not saved is only slower
            log.exception("could not save the cache of %s", name)

    def _persist_all(self):
        """Write every cache in memory to disk now (before unloading, on shutdown)."""
        if self._kv_key is None or not self.kv.enabled():
            return
        entries = list(self._pending.items()) + list(self._caches.items())
        self._pending.clear()
        for name, (tokens, cache) in entries:
            if "~" not in name and (len(tokens) >= MIN_TOKENS or name.startswith("base-")):
                self._persist(name, tokens, cache)
        if self._base is not None:
            self._persist(base_name(self._base[0]), *self._base)

    def _prefill(self, cache, tokens, should_stop, on_progress, offset=0, total=None):
        import mlx.core as mx
        step = self.cfg.get("prefill_step", 512)
        total = total or offset + len(tokens)
        arr = mx.array(tokens)
        for i in range(0, len(tokens), step):
            if should_stop():
                raise Cancelled()
            self.model(arr[None, i:i + step], cache=cache)
            mx.eval([c.state for c in cache])
            on_progress(offset + min(i + step, len(tokens)), total)
        mx.clear_cache()

    def _ensure_base(self, tokens, should_stop, on_progress, total=None):
        """Process the shared prefix of `tokens` once and keep a copy of it."""
        from mlx_lm.models.cache import make_prompt_cache
        b = self._boundary(tokens)
        if not b or b >= len(tokens) - 1:
            return None, 0
        prefix = tokens[:b]
        if self._base is not None and self._base[0] == prefix:
            return copy.deepcopy(self._base[1]), b
        name = base_name(prefix)
        hit = self._load_saved(name, prefix, exact=True)
        if hit is not None:
            cache = hit[0]
        else:
            cache = make_prompt_cache(self.model)
            self._prefill(cache, prefix, should_stop, on_progress, 0, total)
        self._base = (prefix, copy.deepcopy(cache))
        if hit is None:
            self._queue_save(name, self._base, force=True)
        log.info("shared prefix ready: %d tokens%s", b, " (from disk)" if hit else "")
        return cache, b

    def _warm(self, messages, tools, effort=None):
        if self.state != "ready" and not self.is_local(self.cfg["model"]):
            return                      # never download just because someone may type
        self._ensure_model()
        if messages:
            tokens = self._render(messages, tools, False, effort=effort)
            self._ensure_base(tokens, self._others_waiting, lambda done, total: None)

    def _prewarm(self, key, messages, tools, thinking, effort=None):
        if self.state != "ready" or self._others_waiting():
            return False
        tokens = self._render(messages, tools, thinking, generation=False, effort=effort)
        if len(tokens) < 2:
            return False
        cache, cached = self._take_cache(key, tokens, keep=True)
        self._prefill(cache, tokens[cached:], self._others_waiting, lambda done, total: None)
        self._caches[key] = (tokens, cache)
        self._caches.move_to_end(key)
        self._trim_caches()
        log.info("prewarmed %s: %d tokens (%d were cached)", key, len(tokens), cached)
        return True

    def _trim_caches(self):
        while len(self._caches) > max(1, self.cfg.get("cached_sessions", 3)):
            name, entry = self._caches.popitem(last=False)
            self._queue_save(name, entry)

    def _sampler(self, opts, thinking):
        from mlx_lm.sample_utils import make_sampler
        if opts.get("temperature") is not None:
            return make_sampler(temp=opts["temperature"], top_p=0.9, top_k=20)
        if self.sampling:   # what the model's makers recommend
            s = self.sampling
            return make_sampler(temp=s.get("temperature", 0.7), top_p=s.get("top_p", 0.0),
                                top_k=s.get("top_k", 0), min_p=s.get("min_p", 0.0))
        if thinking:   # Qwen's recommended sampling settings
            return make_sampler(temp=0.6, top_p=0.95, top_k=20)
        return make_sampler(temp=0.7, top_p=0.8, top_k=20)

    def _generate(self, session_id, messages, tools, opts, on_text, should_stop):
        from mlx_lm import stream_generate

        on_progress = opts.get("on_progress") or (lambda done, total: None)
        self._ensure_model(download=True, should_stop=should_stop)
        thinking = bool(opts.get("thinking")) and self._ready_can_think()
        tokens = self._render(messages, tools, thinking, effort=opts.get("effort"))
        self.opened = self._opens       # read by the caller's splitter as the text streams
        limit = self.cfg["max_context"]
        if opts.get("compact_at") and len(tokens) > opts["compact_at"]:
            raise NeedsCompaction(len(tokens))
        if len(tokens) >= limit:
            raise ContextFull(len(tokens), limit)
        no_cache = bool(opts.get("no_cache"))

        t0 = time.perf_counter()
        cache, cached = self._take_cache(session_id, tokens, keep=no_cache)
        if cached == 0 and opts.get("shared_prefix"):
            base, b = self._ensure_base(tokens, should_stop, on_progress, len(tokens) - 1)
            if base is not None:
                cache, cached = base, b
        self._prefill(cache, tokens[cached:-1], should_stop, on_progress, cached, len(tokens) - 1)
        prefill_s = time.perf_counter() - t0

        if not no_cache:
            self._caches[session_id] = (tokens[:-1], copy.deepcopy(cache))
            self._caches.move_to_end(session_id)
            self._trim_caches()

        sampler = self._sampler(opts, thinking)
        max_tokens = min(opts.get("max_tokens") or self.cfg["max_tokens_per_step"],
                         limit - len(tokens))
        force = self.dialect.force_answer
        budget = opts.get("think_budget") if thinking and force and self._think_end is not None else None

        parts, ids = [], []
        ttft, last, stopped, forced, cut = None, None, False, False, False
        t_gen = None
        looped, unchecked = 0, 0
        prompt = tokens[-1:]
        opener = self.dialect.think_open
        while True:
            # Only a thought that is open counts against the budget: one the prompt opened
            # (Qwen), or one the model opens itself (Gemma, GLM, Mistral, ...). A model that
            # answers or calls a tool right away is never cut.
            in_thought = (thinking and not forced and self._think_end not in ids
                          and (self._opens or bool(opener and opener in "".join(parts))))
            watch = thinking and not forced and not in_thought and bool(opener) and self._think_end not in ids
            n_thought = len(ids)
            restart = False
            for resp in stream_generate(self.model, self.tok, prompt,
                                        max_tokens=max_tokens - len(ids), sampler=sampler,
                                        prompt_cache=cache):
                if ttft is None:
                    ttft = time.perf_counter() - t0
                    t_gen = time.perf_counter()
                ids.append(resp.token)
                if resp.text:
                    parts.append(resp.text)
                    on_text(resp.text)
                last = resp
                if should_stop():
                    stopped = True
                    break
                unchecked += 1
                if unchecked >= 32:
                    unchecked = 0
                    text = "".join(parts)
                    if not self.dialect.in_tool_call(text):
                        looped = loop_period(text)
                        if looped:
                            break
                if watch and opener in "".join(parts[-8:]):
                    watch, in_thought, n_thought = False, True, len(ids)
                if in_thought:
                    if resp.token == self._think_end:
                        in_thought = False
                    elif (budget and len(ids) - n_thought >= budget and resp.finish_reason is None
                          and not self.dialect.in_tool_call("".join(parts))):
                        restart = True
                        break
            if not restart or looped:
                break
            # the thought hit its budget: close it and let the model act
            shown = "".join(parts)
            full = self.tok.decode(ids)
            if full.startswith(shown) and len(full) > len(shown):
                parts.append(full[len(shown):])
                on_text(full[len(shown):])
            prompt = self.tok.encode(force, add_special_tokens=False)
            if len(ids) + len(prompt) >= max_tokens:
                cut = True              # no room left to act; ids stay what the cache holds
                break
            forced = True
            parts.append(force)
            on_text(force)
            ids.extend(prompt)          # fed to the model by the next stream_generate

        gen_tokens = len(ids)
        if not no_cache and last is not None and not looped:
            # the cache now also holds the reply; the next step can often continue from it
            self._live = (session_id, tokens + ids, cache)
        gen_s = (time.perf_counter() - t_gen) if t_gen else 0.0
        finish = (None if stopped else "repetition" if looped else "length" if cut
                  else (last.finish_reason if last else None))
        text = "".join(parts)
        if looped:
            log.warning("stopped a reply that kept repeating %d characters", looped)
            text = cut_repeats(text, looped)
        return {
            "text": text,
            "finish_reason": finish,
            "stopped": stopped,
            "opened": self.opened,
            "dialect": self.dialect.name,
            "stats": {
                "prompt_tokens": len(tokens),
                "cached_tokens": cached,
                "new_tokens": len(tokens) - cached,
                "prefill_s": round(prefill_s, 3),
                "ttft_s": round(ttft or 0.0, 3),
                "gen_tokens": gen_tokens,
                "gen_tps": round(gen_tokens / gen_s, 1) if gen_s > 0 else 0.0,
                "context_tokens": len(tokens) + gen_tokens,
                "context_limit": limit,
                "thought_capped": forced or None,
            },
        }

    def _vision_model(self):
        """The checkpoint's image encoder on top of the language model that is already
        loaded: the language weights are shared, so this costs only the encoder's memory
        (about 0.9 GB for Qwen3.5 9B)."""
        if self._vision is None:
            import mlx.core as mx
            from mlx.utils import tree_flatten, tree_unflatten
            from mlx_vlm import load as vlm_load
            vlm, processor = vlm_load(str(self.model_path or self.model_id), lazy=True)
            ours = dict(tree_flatten(self.model.language_model.parameters()))
            theirs = dict(tree_flatten(vlm.language_model.parameters()))
            shared = [(k, v) for k, v in ours.items()
                      if k in theirs and theirs[k].shape == v.shape and theirs[k].dtype == v.dtype]
            if len(shared) != len(theirs):
                raise RuntimeError("the image encoder does not fit this model")
            vlm.language_model.update(tree_unflatten(shared))
            mx.eval(vlm.vision_tower.parameters())
            self._vision = (vlm, processor)
            log.info("image encoder ready (%.1f GB in use)", mx.get_active_memory() / 1e9)
        return self._vision

    def _describe(self, paths, text, should_stop):
        self._ensure_model(download=True, should_stop=should_stop)
        if not self.has_vision:
            raise RuntimeError("This model cannot look at images")
        from mlx_vlm import stream_generate
        from mlx_vlm.prompt_utils import apply_chat_template
        vlm, processor = self._vision_model()
        prompt = apply_chat_template(processor, vlm.config,
                                     DESCRIBE_PROMPT.format(text=text.strip() or "(no text)"),
                                     num_images=len(paths), enable_thinking=False)
        parts = []
        for resp in stream_generate(vlm, processor, prompt, image=paths, max_tokens=800,
                                    temperature=0.0):
            parts.append(resp.text)
            if should_stop():
                raise Cancelled()
        import mlx.core as mx
        mx.clear_cache()
        return "".join(parts).strip()

    def _ready_can_think(self) -> bool:
        self._ensure_model()
        return self.can_think


def model_capabilities(cfg, template, dialect=None) -> dict:
    """What a model can do, read from its config and chat template. efforts: the
    reasoning levels the template itself takes (Qwen4: off, low, high, xhigh), or None;
    a dialect may know them when the template does not list them (gpt-oss, Inkling)."""
    if not isinstance(cfg, dict):
        cfg = getattr(cfg, "__dict__", {}) or {}
    tmpl = template if isinstance(template, str) else ""
    efforts = None
    if "reasoning_effort" in tmpl:
        m = re.search(r"reasoning_effort\s+(?:not\s+)?in\s*[\(\[]([^\)\]]*)[\)\]]", tmpl)
        found = re.findall(r"['\"](\w+)['\"]", m.group(1)) if m else []
        order = ["off", "none", "minimal", "low", "medium", "high", "xhigh", "max"]
        efforts = sorted(set(found), key=lambda x: order.index(x) if x in order else 99) or None
    if efforts is None and dialect is not None and dialect.efforts:
        efforts = list(dialect.efforts)
    marker = getattr(dialect, "think_open", None) if dialect is not None and dialect is not dialects.QWEN else None
    return {"thinking": "enable_thinking" in tmpl or "<think>" in tmpl or bool(efforts)
            or bool(marker and marker in tmpl),
            "vision": "vision_config" in cfg and (dialect is None or dialect is dialects.QWEN),
            "efforts": efforts}


def _sampling(path, dialect) -> dict | None:
    """The sampling the model's makers recommend: the dialect's defaults, then what the
    model's generation_config.json says. None for Qwen, which keeps its tuned settings."""
    if dialect is dialects.QWEN:
        return None
    out = dict(SAMPLING.get(dialect.name, {"temperature": 0.6, "top_p": 0.9}))
    try:
        gen = json.loads((Path(path) / "generation_config.json").read_text())
    except (OSError, ValueError, TypeError):
        gen = {}
    for key in ("temperature", "top_p", "top_k", "min_p"):
        v = gen.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[key] = v
    return out


# Recommended sampling of each family (their model cards), used when the checkpoint has none.
SAMPLING = {
    "mistral": {"temperature": 0.15},
    "deepseek": {"temperature": 0.6, "top_p": 0.95},
    "gemma": {"temperature": 1.0, "top_p": 0.95, "top_k": 64},
    "harmony": {"temperature": 1.0},
    "inkling": {"temperature": 1.0},
    "glm": {"temperature": 1.0, "top_p": 0.95},
    "llama": {"temperature": 0.6, "top_p": 0.9},
    "hermes": {"temperature": 0.6, "top_p": 0.9},
    "prompted": {"temperature": 0.6, "top_p": 0.9},
}


def _vision_runtime() -> bool:
    """mlx-vlm is installed (install.sh adds it without its optional dependencies)."""
    import importlib.util
    return importlib.util.find_spec("mlx_vlm") is not None


def _snapshot_template(path) -> str:
    """The chat template of a downloaded model, without loading its tokenizer."""
    try:
        jinja = Path(path) / "chat_template.jinja"
        if jinja.exists():
            return jinja.read_text()
        tmpl = json.loads((Path(path) / "tokenizer_config.json").read_text()).get("chat_template") or ""
        return tmpl if isinstance(tmpl, str) else json.dumps(tmpl)
    except (OSError, ValueError, AttributeError):
        return ""


def _snapshot_has_vision(path) -> bool:
    try:
        return "vision_config" in json.loads((Path(path) / "config.json").read_text())
    except Exception:  # noqa: BLE001 - unknown means no
        return False


def _backend(path) -> str:
    """"lm" when mlx-lm knows the architecture, "vlm" for the newest ones that only
    mlx-vlm runs so far (Qwen4). Raises when neither does."""
    cfg = json.loads((Path(path) / "config.json").read_text())
    try:
        from mlx_lm.utils import _get_classes
        _get_classes(cfg)
        return "lm"
    except Exception:  # noqa: BLE001 - try mlx-vlm next
        pass
    if _vision_runtime():
        try:
            from mlx_vlm.utils import get_model_and_args
            get_model_and_args(cfg)
            return "vlm"
        except Exception:  # noqa: BLE001 - reported below
            pass
    kind = cfg.get("model_type") or "this kind of"
    raise RuntimeError(f"The installed MLX cannot run {kind} models yet. "
                       "Run `kop update` to get a newer one, or pick another model.")


def _load_vlm(path):
    """(VlmText model, mlx-lm tokenizer, (vision model, processor) or None)."""
    from mlx_lm.utils import load_tokenizer
    from mlx_vlm import load as vlm_load
    vlm, processor = vlm_load(str(path))
    tok = load_tokenizer(Path(path))
    vision = (vlm, processor) if getattr(vlm, "vision_tower", None) is not None else None
    return VlmText(vlm), tok, vision


def _load_error(e: Exception) -> str:
    text = str(e)
    if isinstance(e, RuntimeError) and text:
        return text
    if "out of memory" in text.lower() or "insufficient memory" in text.lower():
        return "Not enough memory for this model. Pick a smaller one."
    return f"{type(e).__name__}: {text}"
