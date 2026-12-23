"""How each model family writes its thinking and its tool calls, and how a chat goes back
into its chat template.

Kopernikus keeps the model's own output of every step as it was written ("raw") and the
tool results as plain messages. A dialect knows three things about one family:

- how to split its streamed output into thinking, visible text and tool calls (Splitter),
- how to read the tool calls (parse),
- how to hand the chat back to its template (to_template). Qwen gets its raw text back,
  which keeps every prompt an extension of the last one (see engine.py). The others get
  what their templates expect: the text, the thinking and structured tool calls with ids,
  built from the tool messages that follow each step.

The dialect is chosen from the chat template when a model loads (detect). A template that
knows no tool format at all gets the tools described in the system prompt (Prompted).
"""
import json
import re

from . import streamparse

FORCE_TEXT = "\n\nI have thought about this enough; time to act.\n"


# ---------------------------------------------------------------- splitting a stream

class Splitter:
    """Feed decoded pieces; get back [(kind, text)] with kind in thinking|text|tool.

    rules: mode -> [(marker, next mode, keep)]. When a marker appears the text before it
    goes out in the current mode and the mode changes; keep=True leaves the marker at the
    start of the next part (a tool call needs its own opening tag). strip: markers that are
    dropped wherever they appear. Modes in silent send nothing (headers such as harmony's
    "<|start|>assistant"). Text that might be the start of a marker is held back until it
    is decided; at one position the longest marker wins. Once in tool mode, the rest of the
    output is tool calls. sniff_json: a reply that starts with "{" is a tool call (Llama)."""

    def __init__(self, mode, rules, strip=(), silent=(), sniff_json=False):
        self.mode = mode
        self.rules = rules
        self.strip = tuple(strip)
        self.silent = set(silent)
        self.sniff = sniff_json
        self.buf = ""
        self._started = set()
        self._all = sorted({m for r in rules.values() for m, _, _ in r} | set(self.strip), key=len)

    def feed(self, piece: str) -> list:
        self.buf += piece
        out = []
        while True:
            if self.mode == "tool":
                if self.buf:
                    out.append(("tool", self.buf))
                self.buf = ""
                break
            if self.sniff and self.mode == "text":
                rest = self.buf.lstrip()
                if not rest:
                    break
                self.sniff = False
                if rest.startswith(("{", "[{")):
                    self.mode, self.buf = "tool", rest
                    continue
            hit = self._next_marker()
            if hit is None:
                keep = max((_partial(self.buf, m) for m in self._all), default=0)
                self._emit(out, self.buf[:len(self.buf) - keep])
                self.buf = self.buf[len(self.buf) - keep:]
                break
            i, marker, nxt, keep = hit
            rest = self.buf[i:]
            if any(len(m) > len(rest) and m.startswith(rest) for m in self._all):
                self._emit(out, self.buf[:i])      # a longer marker may still start here
                self.buf = rest
                break
            self._emit(out, self.buf[:i])
            if nxt is None:
                self.buf = self.buf[i + len(marker):]
            else:
                self.mode = nxt
                self.buf = self.buf[i:] if keep else self.buf[i + len(marker):]
        return _merge(out)

    def flush(self) -> list:
        out = []
        if self.mode == "tool":
            if self.buf:
                out.append(("tool", self.buf))
        else:
            text = self.buf
            for m in self.strip:
                text = text.replace(m, "")
            self._emit(out, text)
        self.buf = ""
        return out

    def _next_marker(self):
        best = None
        for marker, nxt, keep in [*self.rules.get(self.mode, ()), *((m, None, False) for m in self.strip)]:
            i = self.buf.find(marker)
            if i >= 0 and (best is None or i < best[0] or (i == best[0] and len(marker) > len(best[1]))):
                best = (i, marker, nxt, keep)
        return best

    def _emit(self, out, s):
        if not s or self.mode in self.silent:
            return
        if self.mode not in self._started:
            s = s.lstrip("\n")
            if not s:
                return
            self._started.add(self.mode)
        out.append((self.mode, s))


def _partial(buf: str, marker: str) -> int:
    for n in range(min(len(buf), len(marker) - 1), 0, -1):
        if marker.startswith(buf[-n:]):
            return n
    return 0


def _merge(parts):
    merged = []
    for kind, s in parts:
        if merged and merged[-1][0] == kind:
            merged[-1] = (kind, merged[-1][1] + s)
        else:
            merged.append((kind, s))
    return merged


# ---------------------------------------------------------------- the dialects

class Dialect:
    """One family's way of writing. Subclasses set the markers and the details."""
    name = "base"
    label = ""
    think_open = "<think>"           # written by the model, or at the end of the prompt
    think_close = "</think>"
    tool_open = "<tool_call>"
    tool_close = "</tool_call>"
    native = False                   # the template gets the raw output back
    args_as_string = False           # tool call arguments as a JSON string (DeepSeek)
    thinking_key = "reasoning_content"
    call_text = True                 # a step with tool calls keeps its text (not Gemma)
    one_call = False                 # one tool call per assistant message (Llama)
    efforts = None                   # reasoning levels the template takes, when it decides itself
    strip = ()
    silent = ()
    sniff_json = False
    start = None                     # first mode when the prompt does not open a thought

    # -------- splitting

    def rules(self) -> dict:
        r = {"text": [(self.tool_open, "tool", True)], "thinking": []}
        if self.think_open:
            r["text"].append((self.think_open, "thinking", False))
        if self.think_close:
            r["thinking"].append((self.think_close, "text", False))
        return r

    def splitter(self, opened: bool = False) -> Splitter:
        mode = "thinking" if opened and self.think_close else (self.start or "text")
        return Splitter(mode, self.rules(), self.strip, self.silent, self.sniff_json)

    def opened(self, raw: str) -> bool:
        """The output starts inside a thought: it closes one it did not open."""
        if not self.think_close or self.think_close not in raw:
            return False
        end = raw.find(self.think_close)
        return not self.think_open or self.think_open not in raw[:end]

    def split(self, raw: str, opened: bool | None = None) -> dict:
        """{"thinking", "text", "tool"} of a complete output."""
        sp = self.splitter(self.opened(raw) if opened is None else (opened or self.opened(raw)))
        parts = {"thinking": "", "text": "", "tool": ""}
        for kind, s in sp.feed(raw or "") + sp.flush():
            parts[kind] += s
        parts["text"] = parts["text"].strip()
        parts["thinking"] = parts["thinking"].strip()
        return parts

    def prompt_opens(self, prompt: str) -> bool:
        """The rendered prompt ends inside a thought (the template opened it)."""
        return bool(self.think_open) and prompt.rstrip().endswith(self.think_open.rstrip())

    def strip_thinking(self, raw: str) -> str:
        """The output without its thinking (compaction drops old thoughts first)."""
        if not self.think_close or self.think_close not in (raw or ""):
            return raw
        if self.opened(raw):
            raw = raw.split(self.think_close, 1)[1].lstrip("\n")
        if self.think_open:
            raw = re.sub(re.escape(self.think_open) + r".*?" + re.escape(self.think_close) + r"\s*", "", raw, flags=re.S)
        return raw

    # -------- tool calls

    def parse(self, tool_text: str, tools=None) -> list:
        """[{"name", "arguments"}] or {"name": None, "error"} for a call that cannot be read.
        tools: the tool schemas, for formats that write every value as text (GLM)."""
        return streamparse.parse_tool_calls(tool_text)

    def in_tool_call(self, text: str) -> bool:
        """The output ends inside a tool call (the loop guard leaves those alone)."""
        i = text.rfind(self.tool_open) if self.tool_open else -1
        return i >= 0 and (not self.tool_close or text.rfind(self.tool_close) < i)

    @property
    def force_answer(self):
        """What ends a thought that reached its budget, or None (the template sets the effort)."""
        if self.efforts or not self.think_close:
            return None
        return FORCE_TEXT + self.think_close + "\n\n"

    # -------- the chat for the template

    def template_kwargs(self, thinking: bool) -> dict:
        return {"enable_thinking": bool(thinking)}

    def to_template(self, messages: list, tools=None):
        """(messages, tools) as this family's template wants them."""
        return structured(messages, self), tools


def structured(messages: list, d: Dialect) -> list:
    """The chat with the steps of the model as text, thinking and tool calls with ids, and
    each tool result linked to its call. The calls come from the tool messages that follow
    a step: they are what was really run, also when the model wrote one badly."""
    out = []
    i, n = 0, len(messages)
    while i < n:
        m = messages[i]
        role = m.get("role")
        if role == "assistant":
            j = i + 1
            while j < n and messages[j].get("role") == "tool":
                j += 1
            out.extend(_step(messages[i:j], i, d))
            i = j
            continue
        content = m.get("content")
        if role == "tool":                 # a result without a step before it
            out.append({"role": "user", "content": f"Tool result:\n{content}"})
        elif role == "system" and out:     # only the first message may be a system message
            out.append({"role": "user", "content": content})
        else:
            out.append({"role": role, "content": content})
        i += 1
    return _merge_users(out)


def _step(group: list, index: int, d: Dialect) -> list:
    m, results = group[0], group[1:]
    parts = for_message(m).split(m.get("content") or "")
    text, thinking = parts["text"], parts["thinking"]
    calls = []
    for k, t in enumerate(results):
        args = t.get("args") if isinstance(t.get("args"), dict) else {}
        calls.append({"id": f"c{index:06d}{k:02d}"[-9:], "type": "function",
                      "function": {"name": t.get("tool") or "unknown_tool",
                                   "arguments": json.dumps(args, ensure_ascii=False) if d.args_as_string else args}})
    if not calls:
        msg = {"role": "assistant", "content": text}
        if thinking:
            msg[d.thinking_key] = thinking
        return [msg]
    pieces = [calls[k:k + 1] for k in range(len(calls))] if d.one_call else [calls]
    out, first = [], True
    for chunk in pieces:
        msg = {"role": "assistant", "content": text if (first and d.call_text) else "", "tool_calls": chunk}
        if first and thinking:
            msg[d.thinking_key] = thinking
        out.append(msg)
        for c in chunk:
            k = calls.index(c)
            out.append({"role": "tool", "tool_call_id": c["id"], "name": c["function"]["name"],
                        "content": results[k].get("content") or ""})
        first = False
    return out


def _merge_users(msgs: list) -> list:
    """Templates that insist on alternating turns get one user message, not two in a row."""
    out = []
    for m in msgs:
        if out and m["role"] == "user" and out[-1]["role"] == "user" \
                and isinstance(m.get("content"), str) and isinstance(out[-1].get("content"), str):
            out[-1] = {**out[-1], "content": out[-1]["content"] + "\n\n" + m["content"]}
        else:
            out.append(m)
    return out


class Qwen(Dialect):
    """Qwen and other ChatML models (Nemotron): <think>, <tool_call> with XML or JSON."""
    name, label = "qwen", "Qwen"
    native = True

    def splitter(self, opened=False):
        return Splitter("thinking" if opened else "text",
                        {"thinking": [("</think>", "text", False)],
                         "text": [("<tool_call>", "tool", True), ("<think>", "thinking", False)]})

    def to_template(self, messages, tools=None):
        out = []
        i, n = 0, len(messages)
        while i < n:
            m = messages[i]
            if m.get("role") == "assistant" and m.get("dialect") not in (None, self.name):
                j = i + 1                  # written by another model: rebuilt from its parts
                while j < n and messages[j].get("role") == "tool":
                    j += 1
                for x in _step(messages[i:j], i, self):
                    out.append({k: v for k, v in x.items() if k in ("role", "content", "tool_calls", "reasoning_content")})
                i = j
                continue
            out.append({k: v for k, v in m.items() if k in ("role", "content", "tool_calls")})
            i += 1
        return out, tools


class Hermes(Dialect):
    """<tool_call>{json}</tool_call> without ChatML (IBM Granite and others)."""
    name, label = "hermes", "Hermes"


class Glm(Dialect):
    """Z.ai GLM: <tool_call>name<arg_key>k</arg_key><arg_value>v</arg_value></tool_call>."""
    name, label = "glm", "GLM"

    def parse(self, tool_text, tools=None):
        calls = []
        for body in re.findall(r"<tool_call>(.*?)(?:</tool_call>|\Z)", tool_text, re.S):
            body = body.strip()
            if not body:
                continue
            if body.startswith("{"):
                calls.extend(streamparse.parse_tool_calls(f"<tool_call>{body}</tool_call>"))
                continue
            name = body.split("<arg_key>", 1)[0].strip()
            text_args = _string_params(name, tools)
            args = {k.strip(): (v if k.strip() in text_args else _value(v)) for k, v in
                    re.findall(r"<arg_key>(.*?)</arg_key>\s*<arg_value>(.*?)(?:</arg_value>|\Z)", body, re.S)}
            calls.append({"name": name, "arguments": args} if name else _bad())
        return calls


class Mistral(Dialect):
    """Mistral, Ministral, Devstral, Magistral: [THINK]…[/THINK], [TOOL_CALLS]name[ARGS]{…}."""
    name, label = "mistral", "Mistral"
    think_open, think_close = "[THINK]", "[/THINK]"
    tool_open, tool_close = "[TOOL_CALLS]", None
    strip = ("</s>",)

    def parse(self, tool_text, tools=None):
        calls = []
        for seg in tool_text.split("[TOOL_CALLS]"):
            seg = seg.replace("</s>", "").strip()
            if not seg:
                continue
            if seg.startswith("["):        # the older form: [{"name": …, "arguments": …}]
                try:
                    items = json.loads(seg)
                    calls.extend(_call(x.get("name"), x.get("arguments")) for x in items)
                except (ValueError, AttributeError, TypeError):
                    calls.append(_bad())
                continue
            dec, pos = json.JSONDecoder(), 0
            found = False
            for m in re.finditer(r"([\w.-]+)\s*(?:\[CALL_ID\][\w-]*)?\s*\[ARGS\]\s*", seg):
                if m.start() < pos:
                    continue
                try:
                    args, pos = dec.raw_decode(seg, m.end())
                except ValueError:
                    calls.append(_bad())
                    found = True
                    break
                calls.append(_call(m.group(1), args))
                found = True
            if not found:
                calls.append(_bad())
        return calls

    def template_kwargs(self, thinking):
        return {}


class DeepSeek(Dialect):
    """DeepSeek R1 and its distilled models: <think>, <｜tool▁calls▁begin｜>…"""
    name, label = "deepseek", "DeepSeek"
    tool_open, tool_close = "<｜tool▁calls▁begin｜>", "<｜tool▁calls▁end｜>"
    args_as_string = True
    strip = ("<｜end▁of▁sentence｜>",)

    def parse(self, tool_text, tools=None):
        calls = []
        for body in re.findall(r"<｜tool▁call▁begin｜>(.*?)(?:<｜tool▁call▁end｜>|\Z)", tool_text, re.S):
            name, _, args = body.partition("<｜tool▁sep｜>")
            if name.strip() == "function":         # R1: function<｜tool▁sep｜>name\n```json\n{…}\n```
                name, _, args = args.partition("\n")
            args = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", args)
            try:
                calls.append(_call(name.strip(), json.loads(args) if args.strip() else {}))
            except ValueError:
                calls.append(_bad())
        return calls or ([_bad()] if tool_text.strip() else [])


class Gemma(Dialect):
    """Google Gemma 4: <|channel>thought…<channel|>, <|tool_call>call:name{…}<tool_call|>."""
    name, label = "gemma", "Gemma"
    think_open, think_close = "<|channel>thought", "<channel|>"
    tool_open, tool_close = "<|tool_call>", "<tool_call|>"
    call_text = False         # text in a step with calls would end the model's turn
    strip = ("<turn|>",)

    def prompt_opens(self, prompt):
        return False          # the model opens its thought itself

    def parse(self, tool_text, tools=None):
        calls = []
        for body in re.findall(r"<\|tool_call>(.*?)(?:<tool_call\|>|\Z)", tool_text, re.S):
            m = re.match(r"\s*call:([\w.-]+)\s*(\{.*\})\s*$", body, re.S)
            if not m:
                calls.append(_bad())
                continue
            try:
                calls.append(_call(m.group(1), json.loads(gemma_args_to_json(m.group(2)))))
            except ValueError:
                calls.append(_bad())
        return calls


def gemma_args_to_json(text: str) -> str:
    """Gemma 4 writes {path:<|"|>a.py<|"|>,n:2}: bare keys and <|"|> around strings."""
    strings = []

    def keep(m):
        strings.append(m.group(1))
        return f"\x00{len(strings) - 1}\x00"

    text = re.sub(r'<\|"\|>(.*?)<\|"\|>', keep, text, flags=re.S)
    text = re.sub(r"(?<=[{,])\s*([A-Za-z_][\w-]*)\s*:", r'"\1":', text)
    for k, s in enumerate(strings):
        text = text.replace(f"\x00{k}\x00", json.dumps(s))
    return text


class Harmony(Dialect):
    """OpenAI gpt-oss: channels analysis (thinking), final, and commentary to=functions.name."""
    name, label = "harmony", "gpt-oss"
    think_open, think_close = "<|channel|>analysis<|message|>", "<|end|>"
    tool_open, tool_close = "to=functions.", "<|call|>"
    thinking_key = "thinking"
    one_call = True           # the template shows only the first call of a step
    efforts = ("low", "medium", "high")
    start = "header"
    silent = ("header",)

    def rules(self):
        ends = [("<|end|>", "header", False), ("<|return|>", "header", False),
                ("<|call|>", "header", False), ("<|start|>assistant", "header", False)]
        return {"header": [("<|channel|>analysis<|message|>", "thinking", False),
                           ("<|channel|>final<|message|>", "text", False),
                           ("<|channel|>commentary<|message|>", "text", False),
                           ("<|channel|>commentary to=", "tool", True),
                           ("to=functions.", "tool", True)],
                "thinking": ends, "text": ends}

    def splitter(self, opened=False):
        return Splitter("header", self.rules(), (), self.silent)

    def opened(self, raw):
        return False

    def prompt_opens(self, prompt):
        return False

    def parse(self, tool_text, tools=None):
        calls = []
        for m in re.finditer(r"to=functions\.([\w.-]+)(.*?)<\|message\|>(.*?)(?:<\|call\|>|<\|end\|>|\Z)",
                             tool_text, re.S):
            try:
                body = m.group(3).strip()
                calls.append(_call(m.group(1), json.loads(body) if body else {}))
            except ValueError:
                calls.append(_bad())
        return calls or ([_bad()] if tool_text.strip() else [])

    def in_tool_call(self, text):
        i = text.rfind("to=functions.")
        return i >= 0 and text.rfind("<|call|>") < i

    def template_kwargs(self, thinking):
        return {}

    def to_template(self, messages, tools=None):
        out = []
        for m in structured(messages, self):
            if m.get("role") == "assistant" and m.get("tool_calls"):
                # the template takes the step's analysis from one field, not both
                note = "\n\n".join(x for x in (m.pop("thinking", ""), m.get("content") or "") if x)
                m["content"] = ""
                if note:
                    m["thinking"] = note
            out.append(m)
        return out, tools


class Inkling(Dialect):
    """Thinking Machines Inkling 2: messages <|message_model|><|content_…|>…<|end_message|>."""
    name, label = "inkling", "Inkling"
    think_open, think_close = "<|message_model|><|content_thinking|>", "<|end_message|>"
    tool_open, tool_close = "<|content_invoke_tool_json|>", "<|end_message|>"
    efforts = ("none", "low", "medium", "high", "max")
    start = "header"
    silent = ("header",)
    strip = ("<|content_model_end_sampling|>",)

    def rules(self):
        end = [("<|end_message|>", "header", False)]
        return {"header": [("<|message_model|><|content_thinking|>", "thinking", False),
                           ("<|message_model|><|content_text|>", "text", False),
                           ("<|message_model|>", "tool", True)],
                "thinking": end, "text": end}

    def splitter(self, opened=False):
        return Splitter("header", self.rules(), self.strip, self.silent)

    def opened(self, raw):
        return False

    def prompt_opens(self, prompt):
        return False

    def parse(self, tool_text, tools=None):
        calls = []
        for m in re.finditer(r"<\|message_model\|>([^<]*)<\|content_invoke_tool_json\|>(.*?)(?:<\|end_message\|>|\Z)",
                             tool_text, re.S):
            try:
                body = json.loads(m.group(2))
                args = body.get("args", body.get("arguments", {})) if isinstance(body, dict) else None
                calls.append(_call((body.get("name") if isinstance(body, dict) else None) or m.group(1).strip(), args))
            except ValueError:
                calls.append(_bad())
        return calls or ([_bad()] if tool_text.strip() else [])

    def in_tool_call(self, text):
        i = text.rfind("<|content_invoke_tool_json|>")
        return i >= 0 and text.rfind("<|end_message|>") < i

    def template_kwargs(self, thinking):
        return {}


class Llama(Dialect):
    """Meta Llama 3: a tool call is the whole reply, {"name": …, "parameters": {…}}."""
    name, label = "llama", "Llama"
    think_open = think_close = None
    tool_open, tool_close = "<|python_tag|>", None
    one_call = True
    sniff_json = True
    strip = ("<|eot_id|>", "<|eom_id|>")

    def parse(self, tool_text, tools=None):
        text = tool_text.replace("<|python_tag|>", "").strip()
        calls, dec, pos = [], json.JSONDecoder(), 0
        while pos < len(text):
            while pos < len(text) and text[pos] in " \n\t;,":
                pos += 1
            if pos >= len(text):
                break
            try:
                obj, pos = dec.raw_decode(text, pos)
            except ValueError:
                calls.append(_bad())
                break
            for x in obj if isinstance(obj, list) else [obj]:
                if isinstance(x, dict):
                    calls.append(_call(x.get("name"), x.get("parameters", x.get("arguments", {}))))
                else:
                    calls.append(_bad())
        return calls

    def in_tool_call(self, text):
        return text.lstrip().startswith(("{", "<|python_tag|>"))

    def split(self, raw, opened=None):
        # A reply that starts with "{" may just be JSON the user asked for (a package.json):
        # it is a call only when it looks like one.
        parts = super().split(raw, opened)
        tool = parts["tool"]
        if tool and "<|python_tag|>" not in tool and not _looks_like_call(tool):
            parts["text"] = "\n\n".join(x for x in (parts["text"], tool.strip()) if x)
            parts["tool"] = ""
        return parts

    def template_kwargs(self, thinking):
        return {}


def _looks_like_call(text: str) -> bool:
    """{"name": "...", "parameters"/"arguments": {...}} (or a list of those)?"""
    try:
        obj, _ = json.JSONDecoder().raw_decode(text.strip())
    except ValueError:
        return False
    first = obj[0] if isinstance(obj, list) and obj else obj
    return (isinstance(first, dict) and isinstance(first.get("name"), str)
            and isinstance(first.get("parameters", first.get("arguments")), dict))


class Prompted(Dialect):
    """A template that knows no tools: they are described in the system prompt, and the
    model writes <tool_call>{"name": …, "arguments": {…}}</tool_call> as text."""
    name, label = "prompted", "plain"
    native = True

    def to_template(self, messages, tools=None):
        out = []
        for m in messages:
            role, content = m.get("role"), m.get("content") or ""
            if role == "system" and not out and tools:
                content = content + "\n\n" + tool_prompt(tools)
            if role == "tool":
                role, content = "user", f"<tool_response>\n{content}\n</tool_response>"
            elif role == "system" and out:
                role = "user"
            out.append({"role": role, "content": content})
        return _merge_users(out), None


def tool_prompt(tools) -> str:
    lines = ["# Tools", "",
             "You can use these tools. To use one, reply with exactly this and nothing after it:",
             "<tool_call>", '{"name": "<tool name>", "arguments": {<the arguments as JSON>}}', "</tool_call>",
             "", "The result comes back in <tool_response></tool_response>. The tools:"]
    for t in tools or []:
        f = t.get("function", t)
        lines.append(json.dumps({"name": f.get("name"), "description": f.get("description", ""),
                                 "parameters": f.get("parameters", {})}, ensure_ascii=False))
    return "\n".join(lines)


def _call(name, args) -> dict:
    if not isinstance(name, str) or not name.strip():
        return _bad()
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except ValueError:
            return _bad()
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return _bad()
    return {"name": name.strip(), "arguments": args}


def _bad() -> dict:
    return {"name": None, "arguments": {}, "error": "Could not parse the tool call"}


def _value(v: str):
    """A value written as text: JSON when it is JSON (numbers, true, lists), else the text."""
    s = v.strip()
    if s[:1] in "{[" or s in ("true", "false", "null") or re.fullmatch(r"-?\d+(\.\d+)?", s):
        try:
            return json.loads(s)
        except ValueError:
            pass
    return v


def _string_params(name, tools) -> set:
    """The parameters of a tool that take text, so "42" or "true" stays text there."""
    for t in tools or []:
        f = t.get("function", t)
        if f.get("name") == name:
            props = (f.get("parameters") or {}).get("properties") or {}
            return {k for k, v in props.items() if isinstance(v, dict) and v.get("type") == "string"}
    return set()


# ---------------------------------------------------------------- choosing one

QWEN, HERMES, GLM, MISTRAL, DEEPSEEK, GEMMA, HARMONY, INKLING, LLAMA, PROMPTED = (
    Qwen(), Hermes(), Glm(), Mistral(), DeepSeek(), Gemma(), Harmony(), Inkling(), Llama(), Prompted())
BY_NAME = {d.name: d for d in (QWEN, HERMES, GLM, MISTRAL, DEEPSEEK, GEMMA, HARMONY, INKLING, LLAMA, PROMPTED)}


def detect(template) -> Dialect:
    """The dialect of a chat template (its text)."""
    t = template if isinstance(template, str) else ""
    if "<|channel|>" in t and ("<|call|>" in t or "to=functions" in t):
        return HARMONY
    if "<|content_invoke_tool_json|>" in t:
        return INKLING
    if "<|tool_call>" in t and "<tool_call|>" in t:
        return GEMMA
    if "[TOOL_CALLS]" in t:
        return MISTRAL
    if "tool▁calls▁begin" in t:
        return DEEPSEEK
    if "<arg_key>" in t:
        return GLM
    if "<tool_call>" in t:
        return QWEN if "<|im_start|>" in t else HERMES
    if "<|python_tag|>" in t or ("<|start_header_id|>" in t and "parameters" in t):
        return LLAMA
    return PROMPTED


def split_result(res: dict) -> dict:
    """The parts of an Engine.generate result, read in the dialect that wrote it."""
    d = BY_NAME.get(res.get("dialect") or "qwen", QWEN)
    return d.split(res.get("text") or "", res.get("opened"))


def for_message(m: dict) -> Dialect:
    """The dialect that wrote a stored step (steps without one are Qwen's, as before)."""
    return BY_NAME.get(m.get("dialect") or "qwen", QWEN)
