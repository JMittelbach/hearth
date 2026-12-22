"""HTTP server: web UI, JSON API and a server-sent event stream per session.

Only listens on 127.0.0.1. Every request must carry a local Host header (protects
against DNS rebinding) and, if it has an Origin, it must be this server or a VS Code
webview (protects against other websites in the browser driving the agent).
"""
import hmac
import json
import logging
import re
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__, config, explorer, gitops, models, platform_util, sandbox
from .agent import Busy, Hub, NotFound
from .engine import Engine, model_capabilities
from .streamparse import split_output

log = logging.getLogger("kopernikus.server")
WEB = Path(__file__).parent / "web"

ROUTES = [
    ("GET", r"/api/status", "status"),
    ("GET", r"/api/config", "get_config"),
    ("PATCH", r"/api/config", "set_config"),
    ("GET", r"/api/models", "models"),
    ("POST", r"/api/models/load", "load_model"),
    ("POST", r"/api/models/unload", "unload_model"),
    ("POST", r"/api/models/download", "download_model"),
    ("POST", r"/api/models/cancel", "cancel_download"),
    ("POST", r"/api/models/delete", "delete_model"),
    ("POST", r"/api/warm", "warm"),
    ("GET", r"/api/fs", "fs"),
    ("GET", r"/api/projects", "projects"),
    ("GET", r"/api/files", "files"),
    ("POST", r"/api/files", "create_file"),
    ("GET", r"/api/file", "file"),
    ("POST", r"/api/open", "open_path"),
    ("GET", r"/api/git", "git_status"),
    ("GET", r"/api/git/diff", "git_diff"),
    ("POST", r"/api/git/commit", "git_commit"),
    ("POST", r"/api/git/suggest", "git_suggest"),
    ("POST", r"/api/git/(push|pull|init|switch)", "git_action"),
    ("GET", r"/api/agents", "list_agents"),
    ("POST", r"/api/agents", "create_agent"),
    ("PATCH", r"/api/agents/(\w+)", "update_agent"),
    ("DELETE", r"/api/agents/(\w+)", "delete_agent"),
    ("POST", r"/api/agents/(\w+)/run", "run_agent"),
    ("GET", r"/api/sessions", "list_sessions"),
    ("POST", r"/api/sessions", "create_session"),
    ("GET", r"/api/sessions/(\w+)", "get_session"),
    ("PATCH", r"/api/sessions/(\w+)", "update_session"),
    ("DELETE", r"/api/sessions/(\w+)", "delete_session"),
    ("POST", r"/api/sessions/(\w+)/messages", "send"),
    ("POST", r"/api/sessions/(\w+)/queue/(\w+)", "queue_action"),
    ("POST", r"/api/sessions/(\w+)/stop", "stop"),
    ("POST", r"/api/sessions/(\w+)/approve", "approve"),
    ("POST", r"/api/sessions/(\w+)/compact", "compact"),
    ("GET", r"/api/sessions/(\w+)/events", "events"),
    ("POST", r"/api/sessions/(\w+)/attachments", "attach"),
    ("GET", r"/api/sessions/(\w+)/attachments/(\w+)", "attachment"),
]
ROUTES = [(m, re.compile(p + r"/?$"), h) for m, p, h in ROUTES]

COMMIT_PROMPT = """Write a git commit message for the changes below.

Rules: the first line is in the imperative mood ("Add", "Fix", "Update"), at most 72 characters, with no period at the end. If the change needs explaining, add a blank line and a short body wrapped at 72 characters. Write only the message, without quotes or code fences.

{changes}"""


_models_cache = {"at": 0.0, "models": []}


def _home_path(p: Path) -> str:
    """A path as the user would type it: ~/.cache/... instead of /Users/name/.cache/..."""
    try:
        return "~/" + str(Path(p).relative_to(Path.home()))
    except ValueError:
        return str(p)


def _template_of(snapshot: Path) -> str:
    try:
        jinja = snapshot / "chat_template.jinja"
        if jinja.exists():
            return jinja.read_text()
        tc = json.loads((snapshot / "tokenizer_config.json").read_text())
        tmpl = tc.get("chat_template") or ""
        return tmpl if isinstance(tmpl, str) else json.dumps(tmpl)
    except (OSError, ValueError):
        return ""


def local_models(max_age: float = 30.0) -> list:
    """MLX models in the Hugging Face cache (the scan is cached for a few seconds)."""
    if time.time() - _models_cache["at"] < max_age:
        return _models_cache["models"]
    _models_cache.update(at=time.time(), models=_scan_models())
    return _models_cache["models"]


def _scan_models() -> list:
    try:
        from huggingface_hub import scan_cache_dir
        info = scan_cache_dir()
    except Exception:  # noqa: BLE001 - no cache yet
        return []
    out = []
    for repo in info.repos:
        if repo.repo_type != "model" or not repo.revisions:
            continue
        rev = max(repo.revisions, key=lambda r: r.last_modified)
        files = {f.file_name for f in rev.files}
        if "config.json" not in files or not any(f.endswith(".safetensors") for f in files):
            continue
        if not models.complete(rev.snapshot_path):     # a download that is still running or stopped
            continue
        try:
            cfg = json.loads((rev.snapshot_path / "config.json").read_text())
        except (OSError, ValueError):
            continue
        if not ("quantization" in cfg or repo.repo_id.startswith("mlx-community/")):
            continue
        q = cfg.get("quantization") or {}
        caps = model_capabilities(cfg, _template_of(rev.snapshot_path))
        out.append({"id": repo.repo_id, "size_gb": round(repo.size_on_disk / 1e9, 1),
                    "bits": q.get("bits"), "type": cfg.get("model_type"), **caps})
    return sorted(out, key=lambda m: m["id"].lower())


class Handler(BaseHTTPRequestHandler):
    server_version = f"Kopernikus/{__version__}"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------------ plumbing

    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    @property
    def hub(self) -> Hub:
        return self.server.hub

    def _allowed(self, preflight=False) -> bool:
        """Only this machine: the Host must be local (no DNS rebinding), and a browser page
        must be the service's own. VS Code webviews have random origins, so they must also
        send the per-install token, which only the Kopernikus extension can read."""
        port = self.server.server_port
        if self.headers.get("Host", "") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return False
        origin = self.headers.get("Origin")
        if origin is None or origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
            return True
        if not origin.startswith("vscode-webview://"):
            return False
        if preflight:
            return True
        given = self.headers.get("X-Kopernikus-Token") or \
            parse_qs(urlparse(self.path).query).get("token", [""])[-1]
        return bool(given) and hmac.compare_digest(given, self.server.token)

    def _cors(self):
        origin = self.headers.get("Origin") or ""
        if origin.startswith("vscode-webview://"):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def _send(self, code: int, body: bytes, ctype: str, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in (extra or {}):
            self.send_header("Cache-Control", "no-store")
        self._cors()
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data, code=200):
        self._send(code, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 5_000_000:
            raise ValueError("Request too large")
        if not n:
            return {}
        data = json.loads(self.rfile.read(n))
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
        return data

    def _dispatch(self, method):
        if not self._allowed():
            return self._json({"error": "forbidden"}, 403)
        url = urlparse(self.path)
        self.query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        if method == "GET" and not url.path.startswith("/api/"):
            return self._static(url.path)
        for m, rx, name in ROUTES:
            match = rx.match(url.path)
            if match and m == method:
                try:
                    return getattr(self, "h_" + name)(*match.groups())
                except NotFound as e:
                    return self._json({"error": f"Not found: {e}"}, 404)
                except Busy as e:
                    return self._json({"error": str(e)}, 409)
                except gitops.GitError as e:
                    return self._json({"error": str(e)}, 400)
                except KeyError as e:
                    return self._json({"error": f"Not found: {e.args[0] if e.args else ''}"}, 404)
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                except (BrokenPipeError, ConnectionResetError):
                    return None
                except Exception as e:  # noqa: BLE001
                    log.exception("request failed")
                    return self._json({"error": f"{type(e).__name__}: {e}"}, 500)
        return self._json({"error": "unknown route"}, 404)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def do_OPTIONS(self):
        if not self._allowed(preflight=True):
            return self._json({"error": "forbidden"}, 403)
        self.send_response(204)
        self._cors()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Kopernikus-Token, X-Filename")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _static(self, path):
        name = "index.html" if path in ("/", "/index.html") else path.removeprefix("/static/")
        if not re.fullmatch(r"[\w.-]+", name) or not (WEB / name).is_file():
            return self._json({"error": "not found"}, 404)
        ctype = {".html": "text/html", ".js": "text/javascript", ".css": "text/css",
                 ".svg": "image/svg+xml", ".png": "image/png"}.get(Path(name).suffix,
                                                                   "application/octet-stream")
        extra = {"X-Frame-Options": "DENY", "Content-Security-Policy": "frame-ancestors 'none'",
                 "X-Content-Type-Options": "nosniff"}
        self._send(200, (WEB / name).read_bytes(), ctype + "; charset=utf-8", extra)

    def _warm(self):
        if self.server.engine.state in ("idle", "ready"):
            self.hub.warm()

    def _project(self, root: str | None) -> str:
        """A folder Kopernikus works in (has chats or agents)."""
        root = str(Path(root or "").expanduser().resolve()) if root else ""
        if not root or root not in self.hub.workspaces():
            raise ValueError("Unknown project. Open it in a chat first.")
        return root

    # ------------------------------------------------------------------ status and settings

    def h_status(self):
        # sandbox: the kind this system offers; the "sandbox" setting says whether it is used.
        self._json({"version": __version__, "engine": self.server.engine.status(),
                    "system": platform_util.system_name(), "sandbox": sandbox.kind(),
                    "downloads": self.server.downloads.status()})

    def h_get_config(self):
        self._json(config.public(self.server.cfg))

    def h_set_config(self):
        body = self._body()
        cfg = self.server.cfg
        clean = {k: config.validate(k, v) for k, v in body.items()}
        cfg.update(clean)
        config.save(cfg)
        self._json(config.public(cfg))

    def h_models(self):
        """Downloaded models, the catalog with what fits this computer, and downloads."""
        installed = local_models(max_age=0 if self.query.get("fresh") else 30.0)
        mem = models.memory_gb()
        self._json({"models": installed, "current": self.server.engine.status()["model"],
                    "catalog": models.catalog_view({m["id"] for m in installed}, mem),
                    "recommended": models.recommended(mem), "downloads": self.server.downloads.status(),
                    "memory_gb": mem, "free_gb": models.free_disk_gb(), "cache": _home_path(models.hub_cache())})

    def h_load_model(self):
        """Switch models. One that is not downloaded yet is downloaded first, then used."""
        model = config.validate("model", self._body().get("model"))
        if models.local_path(model) is None and models.REPO_RE.match(model):
            job = self.server.downloads.start(model, use=True)
            self._json({"ok": True, "downloading": True, "download": job})
            return
        self.server.cfg["model"] = model
        config.save(self.server.cfg)
        self.server.engine.load_async(model)
        self.hub.warm()
        self._json({"ok": True})

    def h_download_model(self):
        b = self._body()
        model = models.resolve(str(b.get("model") or ""))
        if models.local_path(model) is not None:
            raise ValueError(f"{models.label(model)} is already downloaded")
        self._json({"ok": True, "download": self.server.downloads.start(model, use=bool(b.get("use")))})

    def h_cancel_download(self):
        model = str(self._body().get("model") or "")
        if not self.server.downloads.cancel(model):
            raise ValueError("No download of this model is running")
        self._json({"ok": True})

    def h_delete_model(self):
        model = str(self._body().get("model") or "")
        eng = self.server.engine
        if model in (eng.model_id, self.server.cfg.get("model")):
            raise ValueError("This model is in use. Switch to another model first.")
        self.server.downloads.cancel(model)
        freed = models.delete(model)
        _models_cache["at"] = 0.0
        self._json({"ok": True, "freed_gb": freed})

    def h_warm(self):
        """The user is about to type: get the model ready."""
        self.hub.warm()
        self._json({"ok": True, "engine": self.server.engine.status()})

    def h_unload_model(self):
        self.server.engine.unload()
        self._json({"ok": True})

    # ------------------------------------------------------------------ folders and files

    def h_fs(self):
        p = Path(self.query.get("path") or Path.home()).expanduser()
        if not p.is_dir():
            raise ValueError(f"Not a folder: {p}")
        p = p.resolve()
        hidden = self.query.get("hidden") == "1"
        try:
            dirs = sorted((e.name for e in p.iterdir()
                           if e.is_dir() and (hidden or not e.name.startswith("."))),
                          key=str.lower)
        except PermissionError:
            dirs = []
        self._json({"path": str(p), "parent": str(p.parent) if p.parent != p else None,
                    "home": str(Path.home()), "dirs": dirs, "recent": self.hub.workspaces()[:8]})

    def h_projects(self):
        out = []
        for ws in self.hub.workspaces():
            out.append({"path": ws, "name": Path(ws).name or ws, "exists": Path(ws).is_dir(),
                        "branch": gitops.current_branch(ws) if Path(ws).is_dir() else None})
        self._json({"projects": out})

    def h_files(self):
        root = self._project(self.query.get("root"))
        self._json(explorer.list_dir(root, self.query.get("path") or "", fresh=bool(self.query.get("fresh"))))

    def h_create_file(self):
        b = self._body()
        root = self._project(b.get("root"))
        self._json(explorer.create(root, str(b.get("path") or ""), bool(b.get("dir"))), 201)

    def h_file(self):
        root = self._project(self.query.get("root"))
        self._json(explorer.read_file(root, self.query.get("path") or ""))

    def h_open_path(self):
        b = self._body()
        root = self._project(b.get("root"))
        target = explorer.confine(root, b.get("path") or "")
        app = b.get("app")
        if app == "finder":
            opened = platform_util.open_path(target, reveal=True)
        elif app == "vscode":
            opened = platform_util.open_in_vscode(target)
        else:
            raise ValueError("app must be finder or vscode")
        if not opened:
            raise ValueError("Could not open it")
        self._json({"ok": True})

    # ------------------------------------------------------------------ git

    def h_git_status(self):
        root = self._project(self.query.get("root"))
        st = gitops.status(root)
        if st["repo"]:
            st["branches"] = gitops.branches(root)
            st["log"] = gitops.log(root)
        self._json(st)

    def h_git_diff(self):
        root = self._project(self.query.get("root"))
        self._json({"diff": gitops.diff(root, self.query.get("path") or None)})

    def h_git_commit(self):
        b = self._body()
        root = self._project(b.get("root"))
        paths = b.get("paths")
        if paths is not None and (not isinstance(paths, list) or not all(isinstance(p, str) for p in paths)):
            raise ValueError("paths must be a list of file paths")
        res = gitops.commit(root, b.get("message", ""), paths or None)
        explorer.forget(root)
        self._json(res)

    def h_git_suggest(self):
        root = self._project(self._body().get("root"))
        changes = gitops.changes_for_message(root)
        res = self.server.engine.generate(
            "git-" + uuid.uuid4().hex[:8], [{"role": "user", "content": COMMIT_PROMPT.format(changes=changes)}],
            None, {"thinking": False, "max_tokens": 300, "temperature": 0.3, "no_cache": True},
            lambda piece: None, lambda: False)
        msg = gitops.clean_message(split_output(res["text"], "</think>" in res["text"])["text"])
        if not msg:
            raise ValueError("The model did not write a message. Try again.")
        self._json({"message": msg})

    def h_git_action(self, action):
        b = self._body()
        root = self._project(b.get("root"))
        if action == "push":
            msg = gitops.push(root)
        elif action == "pull":
            msg = gitops.pull(root)
        elif action == "init":
            msg = gitops.init(root)
        else:
            msg = gitops.switch(root, b.get("branch", ""), bool(b.get("create")))
        explorer.forget(root)
        self._json({"ok": True, "message": msg})

    # ------------------------------------------------------------------ agents

    def h_list_agents(self):
        runs = [m for m in self.hub.list_sessions() if m["kind"] == "agent"]
        self._json({"agents": self.hub.agents.list(), "runs": runs})

    def h_create_agent(self):
        self._json(self.hub.agents.create(self._body()), 201)

    def h_update_agent(self, agent_id):
        self._json(self.hub.agents.update(agent_id, self._body()))

    def h_delete_agent(self, agent_id):
        self.hub.agents.delete(agent_id)
        self._json({"ok": True})

    def h_run_agent(self, agent_id):
        s = self.hub.run_agent(agent_id)
        self._warm()
        self._json(s.meta(), 201)

    # ------------------------------------------------------------------ sessions

    def h_list_sessions(self):
        ws = self.query.get("workspace")
        kind = self.query.get("kind")
        items = self.hub.list_sessions()
        if ws:
            items = [m for m in items if m["workspace"] == ws]
        if kind:
            items = [m for m in items if m["kind"] == kind]
        self._json({"sessions": items})

    def h_create_session(self):
        s = self.hub.create(self._body().get("workspace", ""))
        self._warm()
        self._json(s.meta(), 201)

    def h_get_session(self, sid):
        self._json(self.hub.snapshot(sid))

    def h_update_session(self, sid):
        body = self._body()
        s = self.hub.update(sid, title=body.get("title"), settings=body.get("settings"))
        self._json(s.meta())

    def h_delete_session(self, sid):
        self.hub.delete(sid)
        self._json({"ok": True})

    def h_send(self, sid):
        b = self._body()
        mode = b.get("mode", "auto")
        if mode not in ("auto", "queue", "steer"):
            raise ValueError("mode must be auto, queue or steer")
        atts = b.get("attachments") or []
        if not isinstance(atts, list) or not all(isinstance(a, str) for a in atts):
            raise ValueError("attachments must be a list of ids")
        self._json(self.hub.send(sid, b.get("text", ""), mode, atts), 202)

    def h_attach(self, sid):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 20_000_000:
            raise ValueError("The image is larger than 20 MB")
        data = self.rfile.read(n) if n else b""
        name = unquote(self.headers.get("X-Filename") or "")
        self._json(self.hub.save_attachment(sid, data, self.headers.get("Content-Type", ""), name), 201)

    def h_attachment(self, sid, aid):
        p = self.hub.attachment_path(sid, aid)
        ctype = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif",
                 "webp": "image/webp"}[p.suffix[1:]]
        self._send(200, p.read_bytes(), ctype, {"Cache-Control": "private, max-age=86400"})

    def h_queue_action(self, sid, qid):
        self._json(self.hub.queue_action(sid, qid, self._body().get("action", "")))

    def h_stop(self, sid):
        self.hub.stop(sid)
        self._json({"ok": True})

    def h_approve(self, sid):
        b = self._body()
        if not b.get("item_id"):
            raise ValueError("item_id is missing")
        self.hub.approve(sid, b["item_id"], b.get("decision", ""))
        self._json({"ok": True})

    def h_compact(self, sid):
        self.hub.compact(sid)
        self._json({"ok": True}, 202)

    def h_events(self, sid):
        snap = self.hub.snapshot(sid)
        self._warm()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self._cors()
        self.end_headers()
        self.close_connection = True

        def send(ev):
            self.wfile.write(b"data: " + json.dumps(ev, ensure_ascii=False).encode() + b"\n\n")

        send({"type": "sync", **snap})
        self.wfile.flush()
        seq = snap["seq"]
        while True:
            events, latest = self.hub.wait_events(sid, seq, 15)
            if events is None:
                snap = self.hub.snapshot(sid)
                send({"type": "sync", **snap})
                seq = snap["seq"]
            elif not events:
                self.wfile.write(b": ping\n\n")
            else:
                for ev in events:
                    send(ev)
                seq = latest
            self.wfile.flush()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.token = config.token()
        self.engine = Engine(cfg)
        self.downloads = models.Downloads()
        self.downloads.on_finish = self._download_finished
        self.engine.downloads = self.downloads
        self.hub = Hub(self.engine, cfg)
        super().__init__((cfg["host"], cfg["port"]), Handler)
        self.hub.start_scheduler()

    def _download_finished(self, job):
        _models_cache["at"] = 0.0
        if job["state"] == "done" and job.get("use"):
            self.cfg["model"] = job["repo"]
            config.save(self.cfg)
            self.engine.load_async(job["repo"])
            self.hub.warm()

    def server_close(self):
        self.downloads.stop_all()
        super().server_close()


def serve(cfg: dict):
    srv = Server(cfg)
    log.info("Kopernikus %s on http://%s:%d", __version__, cfg["host"], cfg["port"])
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
