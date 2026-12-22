"""HTTP and server-sent events for the terminal UI (standard library only)."""
import http.client
import json
import os
import threading
from urllib.parse import quote, urlparse


class ApiError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def base_url(cfg: dict) -> str:
    """Where the Kopernikus service listens: $KOPERNIKUS_URL, else host and port from the config."""
    env = os.environ.get("KOPERNIKUS_URL", "").strip().rstrip("/")
    if env:
        return env if "://" in env else "http://" + env
    host = cfg.get("host") or "127.0.0.1"
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{cfg.get('port', 7878)}"


def is_local(url: str) -> bool:
    return (urlparse(url).hostname or "") in ("127.0.0.1", "localhost", "::1")


class Api:
    """Small JSON client. Every call opens its own connection, so it is safe from any thread."""

    def __init__(self, url: str, timeout: float = 30.0):
        u = urlparse(url)
        self.url = url.rstrip("/")
        self.host = u.hostname or "127.0.0.1"
        self.port = u.port or 80
        self.timeout = timeout

    def _conn(self, timeout):
        return http.client.HTTPConnection(self.host, self.port, timeout=timeout)

    def request(self, method: str, path: str, body=None, timeout=None, raw: bytes | None = None,
                headers=None):
        hdrs = {"Accept": "application/json"}
        data = None
        if raw is not None:
            data = raw
        elif body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        hdrs.update(headers or {})
        conn = self._conn(self.timeout if timeout is None else timeout)
        try:
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            payload = resp.read()
        except (OSError, http.client.HTTPException) as e:
            raise ApiError(f"Kopernikus is not reachable at {self.url} ({e.__class__.__name__})") from e
        finally:
            conn.close()
        try:
            out = json.loads(payload) if payload else {}
        except ValueError:
            out = {"error": payload[:200].decode(errors="replace")}
        if resp.status >= 400:
            msg = out.get("error") if isinstance(out, dict) else None
            raise ApiError(msg or f"HTTP {resp.status}", resp.status)
        return out

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body if body is not None else {}, **kw)

    def patch(self, path, body, **kw):
        return self.request("PATCH", path, body, **kw)

    def delete(self, path, **kw):
        return self.request("DELETE", path, **kw)

    # -- helpers used by the UI

    def sessions(self, workspace: str):
        return self.get(f"/api/sessions?workspace={quote(workspace)}&kind=chat")["sessions"]

    def upload(self, sid: str, data: bytes, filename: str, ctype: str = "image/png") -> dict:
        return self.request("POST", f"/api/sessions/{sid}/attachments", raw=data, timeout=60,
                            headers={"Content-Type": ctype, "X-Filename": quote(filename)})


def parse_sse(lines):
    """Turn the lines of an event stream into JSON events (blank line ends an event)."""
    data = []
    for line in lines:
        line = line.rstrip("\r\n")
        if not line:
            if data:
                try:
                    yield json.loads("\n".join(data))
                except ValueError:
                    pass
                data = []
        elif line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
        # comments (": ping") and other fields are ignored


class EventStream:
    """Follows /api/sessions/<id>/events in a thread and reconnects when the connection drops.

    on_event(ev) gets every event; on_state(state) gets "connected" | "reconnecting"."""

    def __init__(self, api: Api, sid: str, on_event, on_state=None):
        self.api, self.sid = api, sid
        self.on_event, self.on_state = on_event, on_state or (lambda s: None)
        self._stop = threading.Event()
        self._conn = None
        self.thread = threading.Thread(target=self._loop, daemon=True, name=f"sse-{sid}")

    def start(self):
        self.thread.start()
        return self

    def close(self):
        self._stop.set()
        conn = self._conn
        if conn is not None:
            try:
                if conn.sock is not None:
                    conn.sock.shutdown(2)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass

    def _loop(self):
        delay = 0.3
        while not self._stop.is_set():
            try:
                conn = self.api._conn(45)   # the server pings every 15 s
                self._conn = conn
                conn.request("GET", f"/api/sessions/{self.sid}/events",
                             headers={"Accept": "text/event-stream"})
                resp = conn.getresponse()
                if resp.status != 200:
                    resp.read()
                    if resp.status == 404:
                        self.on_state("gone")
                        return
                    raise OSError(f"HTTP {resp.status}")
                self.on_state("connected")
                delay = 0.3
                lines = (ln.decode("utf-8", "replace") for ln in iter(resp.readline, b""))
                for ev in parse_sse(lines):
                    if self._stop.is_set():
                        return
                    self.on_event(ev)
                if self._stop.is_set():
                    return
                raise OSError("stream ended")
            except (OSError, http.client.HTTPException, ValueError, AttributeError):
                if self._stop.is_set():
                    return
                self.on_state("reconnecting")
                self._stop.wait(delay)
                delay = min(delay * 2, 3.0)
            finally:
                try:
                    self._conn and self._conn.close()
                except OSError:
                    pass
