"""Split streamed model output into thinking, visible text and tool calls.

Qwen-style output looks like
    reasoning ...</think>          (only with thinking enabled)
    visible answer ...
    <tool_call>
    <function=read_file>
    <parameter=path>
    src/app.py
    </parameter>
    </function>
    </tool_call>
"""
import json
import re

THINK_END = "</think>"
TOOL_START = "<tool_call>"


class StreamSplitter:
    """Feed decoded pieces; get back [(kind, text)] with kind in thinking|text|tool.
    Text that might be the start of a tag is held back until it is decided."""

    def __init__(self, thinking: bool):
        self.mode = "thinking" if thinking else "text"
        self.buf = ""
        self._text_started = False

    def feed(self, piece: str) -> list:
        self.buf += piece
        out = []
        while True:
            if self.mode == "tool":
                if self.buf:
                    out.append(("tool", self.buf))
                self.buf = ""
                break
            tag = THINK_END if self.mode == "thinking" else TOOL_START
            i = self.buf.find(tag)
            if i >= 0:
                self._emit(out, self.buf[:i])
                if self.mode == "thinking":
                    self.buf = self.buf[i + len(tag):]
                    self.mode = "text"
                else:
                    self.buf = self.buf[i:]
                    self.mode = "tool"
                continue
            keep = _partial_suffix(self.buf, tag)
            self._emit(out, self.buf[:len(self.buf) - keep])
            self.buf = self.buf[len(self.buf) - keep:]
            break
        return _merge(out)

    def flush(self) -> list:
        out = []
        if self.mode == "tool":
            if self.buf:
                out.append(("tool", self.buf))
        else:
            self._emit(out, self.buf)
        self.buf = ""
        return out

    def _emit(self, out, s):
        if not s:
            return
        if self.mode == "text" and not self._text_started:
            s = s.lstrip("\n")
            if not s:
                return
            self._text_started = True
        out.append((self.mode, s))


def _partial_suffix(buf: str, tag: str) -> int:
    for n in range(min(len(buf), len(tag) - 1), 0, -1):
        if tag.startswith(buf[-n:]):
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


def split_output(raw: str, thinking: bool) -> dict:
    """Split a complete output into {"thinking", "text", "tool"} strings."""
    sp = StreamSplitter(thinking or (THINK_END in raw))
    parts = {"thinking": "", "text": "", "tool": ""}
    for kind, s in sp.feed(raw) + sp.flush():
        parts[kind] += s
    parts["text"] = parts["text"].rstrip()
    parts["thinking"] = parts["thinking"].strip()
    return parts


_TOOL_RE = re.compile(r"<tool_call>(.*?)(?:</tool_call>|\Z)", re.S)
_FUNC_RE = re.compile(r"<function=([^>\s]+)>(.*?)(?:</function>|\Z)", re.S)
_PARAM_RE = re.compile(r"<parameter=([^>\s]+)>(.*?)</parameter>", re.S)


def parse_tool_calls(tool_text: str) -> list:
    """Parse the tool part of an output. Supports Qwen3.5's XML format and the
    JSON format of older Qwen models. Each call: {"name", "arguments"} or
    {"name": None, "error"}."""
    calls = []
    for m in _TOOL_RE.finditer(tool_text):
        body = m.group(1).strip()
        if not body:
            continue
        f = _FUNC_RE.search(body)
        if f:
            args = {}
            for p in _PARAM_RE.finditer(f.group(2)):
                v = p.group(2)
                if v.startswith("\n"):
                    v = v[1:]
                if v.endswith("\n"):
                    v = v[:-1]
                args[p.group(1)] = v
            calls.append({"name": f.group(1), "arguments": args})
            continue
        try:
            j = json.loads(body)
            args = j.get("arguments") or {}
            if isinstance(args, str):
                args = json.loads(args)
            calls.append({"name": j["name"], "arguments": args})
        except (ValueError, KeyError, TypeError):
            calls.append({"name": None, "arguments": {},
                          "error": "Could not parse the tool call"})
    return calls
