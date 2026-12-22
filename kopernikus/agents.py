"""Agents: saved tasks that work on their own, on demand or on a schedule.

An agent is a name, a project folder and instructions. Running it starts a chat of
kind "agent" that works without a human in the loop (by default in full-auto mode;
guarded actions such as deleting files still wait for approval). Runs are ordinary
sessions, so they can be opened, read and continued like any chat.
"""
import json
import os
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from . import config

SCHEDULE_TYPES = ("manual", "interval", "daily")


def _clean_schedule(s) -> dict:
    s = s if isinstance(s, dict) else {}
    kind = s.get("type", "manual")
    if kind not in SCHEDULE_TYPES:
        raise ValueError("schedule.type must be manual, interval or daily")
    out = {"type": kind}
    if kind == "interval":
        hours = s.get("hours", 24)
        if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not 1 <= hours <= 24 * 7:
            raise ValueError("schedule.hours must be between 1 and 168")
        out["hours"] = int(hours)
    if kind == "daily":
        at = str(s.get("at", "09:00"))
        try:
            hh, mm = (int(x) for x in at.split(":"))
            assert 0 <= hh < 24 and 0 <= mm < 60
        except (ValueError, AssertionError):
            raise ValueError("schedule.at must be a time like 09:00") from None
        out["at"] = f"{hh:02d}:{mm:02d}"
        out["days"] = "weekdays" if s.get("days") == "weekdays" else "all"
    return out


def clean(data: dict, partial: bool = False) -> dict:
    """Validate agent fields coming from the UI."""
    out = {}
    if not partial or "name" in data:
        name = " ".join(str(data.get("name", "")).split())
        if not name:
            raise ValueError("Give the agent a name")
        out["name"] = name[:80]
    if not partial or "instructions" in data:
        text = str(data.get("instructions", "")).strip()
        if not text:
            raise ValueError("Describe what the agent should do")
        out["instructions"] = text[:20000]
    if not partial or "workspace" in data:
        ws = Path(str(data.get("workspace", ""))).expanduser()
        if not data.get("workspace") or not ws.is_dir():
            raise ValueError(f"Folder not found: {data.get('workspace', '')}")
        out["workspace"] = str(ws.resolve())
    if not partial or "mode" in data:
        mode = data.get("mode", "all")
        if mode not in ("ask", "edits", "all"):
            raise ValueError("mode must be ask, edits or all")
        out["mode"] = mode
    if not partial or "effort" in data or "thinking" in data:
        effort = data.get("effort")
        if effort is None:
            effort = "high" if data.get("thinking") else "off"
        if effort not in ("off", "low", "medium", "high"):
            raise ValueError("effort must be off, low, medium or high")
        out["effort"] = effort
    if not partial or "max_steps" in data:
        n = data.get("max_steps", 80)
        if isinstance(n, bool) or not isinstance(n, int) or not 5 <= n <= 500:
            raise ValueError("max_steps must be between 5 and 500")
        out["max_steps"] = n
    if not partial or "schedule" in data:
        out["schedule"] = _clean_schedule(data.get("schedule"))
    if "enabled" in data:
        out["enabled"] = bool(data["enabled"])
    return out


def _last_slot(sched: dict, now: datetime):
    """The latest scheduled time at or before now (daily schedules)."""
    hh, mm = (int(x) for x in sched["at"].split(":"))
    t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if t > now:
        t -= timedelta(days=1)
    while sched.get("days") == "weekdays" and t.weekday() >= 5:
        t -= timedelta(days=1)
    return t


def _next_slot(sched: dict, now: datetime):
    hh, mm = (int(x) for x in sched["at"].split(":"))
    t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if t <= now:
        t += timedelta(days=1)
    while sched.get("days") == "weekdays" and t.weekday() >= 5:
        t += timedelta(days=1)
    return t


def is_due(agent: dict, now: float | None = None) -> bool:
    sched = agent.get("schedule") or {"type": "manual"}
    if sched["type"] == "manual" or not agent.get("enabled", True):
        return False
    now = now or time.time()
    since = max(agent.get("last_run_at") or 0, agent.get("scheduled_at") or agent.get("created", 0))
    if sched["type"] == "interval":
        return now >= since + sched["hours"] * 3600
    slot = _last_slot(sched, datetime.fromtimestamp(now)).timestamp()
    return slot > since


def next_run(agent: dict, now: float | None = None):
    """When the agent runs next (epoch seconds), or None."""
    sched = agent.get("schedule") or {"type": "manual"}
    if sched["type"] == "manual" or not agent.get("enabled", True):
        return None
    now = now or time.time()
    if is_due(agent, now):
        return now
    if sched["type"] == "interval":
        since = max(agent.get("last_run_at") or 0, agent.get("scheduled_at") or agent.get("created", 0))
        return since + sched["hours"] * 3600
    return _next_slot(sched, datetime.fromtimestamp(now)).timestamp()


class AgentStore:
    def __init__(self, path: Path | None = None):
        self.path = path or config.AGENTS_FILE
        self._lock = threading.Lock()
        self._agents = self._read()

    def _read(self) -> list:
        try:
            data = json.loads(self.path.read_text())
            return [a for a in data.get("agents", []) if isinstance(a, dict) and a.get("id")]
        except (OSError, ValueError):
            return []

    def _write(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"agents": self._agents}, ensure_ascii=False, indent=1))
        os.replace(tmp, self.path)

    def _view(self, a: dict) -> dict:
        out = dict(a)
        out["next_run_at"] = next_run(a)
        return out

    def list(self) -> list:
        with self._lock:
            return [self._view(a) for a in self._agents]

    def get(self, agent_id: str) -> dict:
        with self._lock:
            for a in self._agents:
                if a["id"] == agent_id:
                    return self._view(a)
        raise KeyError(agent_id)

    def create(self, data: dict) -> dict:
        fields = clean(data)
        now = round(time.time(), 3)
        agent = {"id": uuid.uuid4().hex[:10], "created": now, "updated": now, "enabled": True,
                 "scheduled_at": now, "last_run_at": None, "last_run_id": None,
                 "last_status": None, **fields}
        with self._lock:
            self._agents.append(agent)
            self._write()
        return self._view(agent)

    def update(self, agent_id: str, data: dict) -> dict:
        fields = clean(data, partial=True)
        with self._lock:
            for a in self._agents:
                if a["id"] == agent_id:
                    if "schedule" in fields and fields["schedule"] != a.get("schedule") or \
                            fields.get("enabled") and not a.get("enabled", True):
                        a["scheduled_at"] = round(time.time(), 3)   # no catch-up for old slots
                    a.update(fields)
                    a["updated"] = round(time.time(), 3)
                    self._write()
                    return self._view(a)
        raise KeyError(agent_id)

    def delete(self, agent_id: str):
        with self._lock:
            before = len(self._agents)
            self._agents = [a for a in self._agents if a["id"] != agent_id]
            if len(self._agents) == before:
                raise KeyError(agent_id)
            self._write()

    def record(self, agent_id: str, **fields):
        """Store run bookkeeping (last_run_at, last_run_id, last_status)."""
        with self._lock:
            for a in self._agents:
                if a["id"] == agent_id:
                    a.update(fields)
                    self._write()
                    return
