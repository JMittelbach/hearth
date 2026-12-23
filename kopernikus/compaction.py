"""Keeping long chats inside the model's context window.

A local model reads a prompt at roughly 800 tokens/s and writes at roughly 35 tokens/s,
and its cache only helps while the conversation grows at the end. Any change to earlier
messages means reading the whole prompt again. So Kopernikus compacts rarely (at 80% of the
window by default) and cuts deep (to about a third), in tiers, cheapest and most
faithful first:

  1. Clear stale tool output. File contents, search results and command output of earlier
     steps are replaced by a one-line note; the conversation itself (requests, answers,
     decisions) stays word for word, and the agent can simply re-read a file. Outputs
     that were superseded go first (a file read again or edited later, a command run
     again), then the oldest. The most recent outputs are always kept. Old reasoning
     (<think> blocks) is dropped too, as Qwen's own chat template does.
  2. Summarize. If clearing is not enough, the model writes a structured summary. It is
     generated on top of the existing cache, so it costs only the summary's own tokens.
     The summary replaces everything except the latest request and the most recent steps.
  3. Trim. As a last resort, the largest remaining outputs are cut to their head and tail.
"""
import json
import re

from . import dialects

STUB = "[Output removed to save context: {call}. Run the tool again if you need it.]"
KEEP_SMALL = 80          # tool outputs up to this many tokens are never worth clearing

SUMMARY_PROMPT = """Your context window is almost full. The conversation so far will be replaced by the summary you write now. After that you will only see your summary, the user's latest request and your most recent steps, so write it for yourself, to continue the work without asking the user anything again.

Use exactly these sections:

## Goal
What the user wants overall, in one or two sentences.

## User instructions
Requirements, preferences and decisions the user stated. Quote them where wording matters.

## Done so far
What you did and found. Name every file you changed and how.

## Key facts
File paths, function names, commands, error messages and how they were fixed: everything you would otherwise have to look up again.

## Open work
What is left, in order.

## Next step
The very next thing to do.

Be specific and concise, at most 600 words. Do not call any tools now."""

WRAPPER = """[This chat was compacted to stay within the context window. Summary of the conversation so far:]

{summary}

[End of summary. {omitted}The user's latest request:]

{request}"""


# ---------------------------------------------------------------------- helpers

def strip_think(content: str) -> str:
    """Drop the reasoning part of a raw assistant output."""
    if "</think>" in content:
        content = content.split("</think>", 1)[1].lstrip("\n")
    return re.sub(r"<think>.*?</think>\s*", "", content, flags=re.S)


def calls_of(raw: str, dialect=None) -> list:
    """Tool calls in a raw assistant output, in order."""
    d = dialect or dialects.QWEN
    parts = d.split(raw)
    return d.parse(parts["tool"]) if parts["tool"] else []


def annotate(messages: list) -> dict:
    """Map index of each tool message -> (tool name, args)."""
    out, pending = {}, []
    for i, m in enumerate(messages):
        if m["role"] == "assistant":
            pending = calls_of(m.get("content") or "", dialects.for_message(m))
        elif m["role"] == "tool":
            if m.get("tool"):
                out[i] = (m["tool"], m.get("args") or {})
                if pending:
                    pending.pop(0)
            elif pending:
                c = pending.pop(0)
                out[i] = (c.get("name") or "tool", c.get("arguments") or {})
            else:
                out[i] = ("tool", {})
    return out


def describe(name: str, args: dict) -> str:
    keys = {"read_file": ("path", "start_line", "end_line"), "grep": ("pattern", "path"),
            "list_dir": ("path",), "find_files": ("pattern",), "run_command": ("command",),
            "edit_file": ("path",), "write_file": ("path",)}.get(name)
    shown = {k: args[k] for k in (keys or args.keys()) if k in args}
    text = json.dumps(shown, ensure_ascii=False)
    return f"{name} {text[:160]}{'…' if len(text) > 160 else ''}"


def _same_target(name, args, later_name, later_args) -> bool:
    if name == "read_file":
        path = args.get("path")
        if later_name in ("edit_file", "write_file") and later_args.get("path") == path:
            return True     # the file changed afterwards: the old content is stale
        return later_name == "read_file" and later_args.get("path") == path and (
            later_args.get("start_line") == args.get("start_line") or
            not later_args.get("start_line") and not later_args.get("end_line"))
    if name in ("run_command", "grep", "list_dir", "find_files"):
        return later_name == name and later_args == args
    return False


def unseen(messages: list) -> list:
    """Indices of tool results the model has not read yet (everything after its last
    message). They are never cleared: the model asked for them and would otherwise
    answer without the data. Only trimming may shorten them."""
    last = max((i for i, m in enumerate(messages) if m["role"] == "assistant"), default=0)
    return [i for i in range(last + 1, len(messages)) if messages[i]["role"] == "tool"]


def last_user_index(messages: list) -> int:
    for i in range(len(messages) - 1, -1, -1):
        if messages[i]["role"] == "user":
            return i
    return 0


# ---------------------------------------------------------------------- tier 1

def clear_outputs(messages: list, count, total: int, target: int, keep_recent: int):
    """Return (new_messages, new_total, cleared). `count(text)` gives a token estimate,
    `total` is the current prompt size; clearing stops once it is below `target`."""
    msgs = [dict(m) for m in messages]
    cleared = 0
    last_user = last_user_index(msgs)

    # old reasoning first: cheap to lose, and Qwen's template drops it anyway
    for i in range(1, last_user):
        m = msgs[i]
        d = dialects.for_message(m)
        if m["role"] == "assistant" and d.think_close and d.think_close in (m.get("content") or ""):
            new = strip_think(m["content"]) if d is dialects.QWEN else d.strip_thinking(m["content"])
            total -= count(m["content"]) - count(new)
            m["content"] = new

    info = annotate(msgs)
    tool_idx = [i for i in range(len(msgs)) if msgs[i]["role"] == "tool"]
    cost = {i: count(msgs[i]["content"]) for i in tool_idx}

    protected, budget = set(unseen(msgs)), keep_recent
    for i in reversed(tool_idx):
        if i in protected:
            continue
        if cost[i] > budget:
            break
        protected.add(i)
        budget -= cost[i]

    def superseded(i):
        name, args = info.get(i, ("tool", {}))
        return any(_same_target(name, args, *info.get(j, ("tool", {}))) for j in tool_idx if j > i)

    candidates = [i for i in tool_idx if i not in protected and cost[i] > KEEP_SMALL
                  and not msgs[i]["content"].startswith("[Output removed")]
    order = [i for i in candidates if superseded(i)] + [i for i in candidates if not superseded(i)]
    for i in order:
        if total <= target:
            break
        name, args = info.get(i, ("tool", {}))
        content = msgs[i]["content"]
        if name in ("edit_file", "write_file"):
            stub = content.split("\n", 1)[0] + " [diff removed to save context]"
        else:
            stub = STUB.format(call=describe(name, args))
        total -= cost[i] - count(stub)
        msgs[i]["content"] = stub
        cleared += 1
    return msgs, total, cleared


# ---------------------------------------------------------------------- tier 2

def fallback_summary(messages: list) -> str:
    """A summary built without the model, if it fails to write one."""
    requests, files, last = [], [], ""
    info = annotate(messages)
    for i, m in enumerate(messages):
        if m["role"] == "user" and not m.get("compact"):
            t = " ".join((m.get("text") or m["content"]).split())   # without the environment
            requests.append("- " + (t[:300] + "…" if len(t) > 300 else t))
        elif m["role"] == "user" and m.get("summary"):
            requests.append("- (earlier summary) " + " ".join(m["summary"].split())[:600])
        elif m["role"] == "tool" and info.get(i, ("",))[0] in ("edit_file", "write_file"):
            p = info[i][1].get("path")
            if p and p not in files:
                files.append(p)
        elif m["role"] == "assistant":
            text = dialects.for_message(m).split(m.get("content") or "")["text"]
            if text.strip():
                last = text.strip()
    out = "## User requests\n" + ("\n".join(requests[-12:]) or "- (none)")
    out += "\n\n## Files changed\n" + ("\n".join(f"- {f}" for f in files) or "- (none)")
    if last:
        out += "\n\n## Your last answer\n" + (last[:1500] + "…" if len(last) > 1500 else last)
    return out


def clean_summary(res) -> str:
    """The summary text from a model output (an Engine.generate result, or its raw text),
    without reasoning or tool calls."""
    if isinstance(res, str):
        res = {"text": res}
    return dialects.split_result(res)["text"].strip()


def rebuild(messages: list, summary: str, count, keep_tail: int) -> list:
    """System prompt + summary with the latest request + the most recent steps."""
    system = messages[0]
    li = last_user_index(messages)
    # Tool results the model has not read yet, right before the last user message ("continue"
    # after a pause, or a message sent while the tools ran), must survive: count that message
    # as one of the steps and take the request from the user message before it.
    last_step = max((k for k, m in enumerate(messages) if m["role"] == "assistant"), default=0)
    j = li - 1
    while j > 0 and messages[j]["role"] == "tool":
        j -= 1
    if 0 < j < li - 1 and j == last_step:
        li = last_user_index(messages[:j])
    last = messages[li] if li > 0 else {"role": "user", "content": ""}
    request = last.get("request") if last.get("compact") else last.get("text", last.get("content", ""))
    env = next((m["env"] for m in messages if m.get("env")), None)
    after = messages[li + 1:] if li > 0 else messages[1:]
    # the model's last step and the tool results it has not read yet always stay
    last = max((k for k, m in enumerate(after) if m["role"] == "assistant"), default=None)
    forced = after[last:] if last is not None and last < len(after) - 1 else []
    rest = after[:len(after) - len(forced)]
    tail, budget = [], keep_tail - sum(count(m.get("content") or "") + 4 for m in forced)
    for m in reversed(rest):
        c = count(m.get("content") or "") + 4
        if c > budget:
            break
        tail.insert(0, m)
        budget -= c
    while tail and tail[0]["role"] != "assistant":
        tail.pop(0)
    tail += forced
    omitted = len(after) - len(tail)
    note = (f"Your first {omitted} steps on this request are included in the summary. "
            if omitted and tail else "")
    wrapper = {"role": "user", "compact": True, "summary": summary, "request": request,
               "content": WRAPPER.format(summary=summary.strip(), omitted=note,
                                         request=request or "(see summary)")}
    if env:  # the environment always stays at the start of the conversation
        wrapper["env"] = env
        wrapper["content"] = f"{env}\n\n{wrapper['content']}"
    return [system, wrapper] + [dict(m) for m in tail]


# ---------------------------------------------------------------------- tier 3

def trim_largest(messages: list, count, total: int, target: int, head: int = 1500):
    """Cut the largest tool outputs to head and tail until below target."""
    msgs = [dict(m) for m in messages]
    order = sorted((i for i, m in enumerate(msgs) if m["role"] == "tool"),
                   key=lambda i: -len(msgs[i]["content"]))
    for i in order:
        if total <= target:
            break
        c = msgs[i]["content"]
        if len(c) <= 2 * head + 200:
            continue
        new = c[:head] + f"\n\n... ({len(c) - 2 * head:,} characters removed to save context) ...\n\n" + c[-head:]
        total -= count(c) - count(new)
        msgs[i]["content"] = new
    return msgs, total
