"""UltronCLI local server - stdlib HTTP + SSE, zero dependencies.

Serves the chat UI (static/) and a small JSON API:

  GET    /api/status          version, provider state, UData path
  GET    /api/config          masked config (keys never leave the machine)
  POST   /api/config          merge settings (incl. API keys) -> UData/config.json
  POST   /api/config/test     ping the selected provider
  GET    /api/chats           list conversations
  GET    /api/chats/<id>      one conversation
  DELETE /api/chats/<id>      delete conversation
  POST   /api/chat            SSE stream: message -> tokens/tools/done
  POST   /api/stop            cancel a running turn
  POST   /api/upload?name=    raw body -> UData/inbox/<file>
  GET    /api/skills          learned skills
  GET    /api/builds          TaskBolt projects
"""

from __future__ import annotations

import json
import mimetypes
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

from ultroncli import __version__
from ultroncli.config import (ensure_udata, get_config, load_config, masked_config,
                              now_stamp, save_config, slugify, udata_path)
from ultroncli.core import agent as agent_mod
from ultroncli.core import providers
from ultroncli.core.agent import Agent

STATIC_DIR = Path(__file__).resolve().parent / "static"


class UltronHandler(BaseHTTPRequestHandler):
    server_version = f"UltronCLI/{__version__}"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------------ util
    def log_message(self, fmt, *args):  # quiet default access log
        pass

    def _json(self, data: Any, code: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, msg: str, code: int = 400) -> None:
        self._json({"error": msg}, code)

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        if length > 50_000_000:
            return b""
        return self.rfile.read(length)

    def _read_json(self) -> Dict[str, Any]:
        raw = self._read_body()
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    # --------------------------------------------------------------- routing
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/status":
                return self._json(self._status())
            if path == "/api/config":
                return self._json(masked_config(load_config()))
            if path == "/api/chats":
                return self._json({"chats": agent_mod.list_chats()})
            m = re.fullmatch(r"/api/chats/([\w-]+)", path)
            if m:
                chat = agent_mod.load_chat(m.group(1))
                if not chat:
                    return self._error("not found", 404)
                return self._json(chat)
            if path == "/api/skills":
                from ultroncli.skills.store import SkillStore
                store = SkillStore()
                return self._json({
                    "skills": [s.to_dict() for s in store.load_all()],
                    "stats": store.stats(),
                })
            if path == "/api/builds":
                from ultroncli.modules import builder
                return self._json({"builds": builder.list_builds()})
            if path == "/api/providers":
                return self._json({"providers": providers.describe_providers()})
            return self._serve_static(path)
        except BrokenPipeError:
            pass
        except Exception as e:
            try:
                self._error(str(e), 500)
            except Exception:
                pass

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/config":
                data = self._read_json()
                cfg = load_config()
                cfg = _merge(cfg, data)
                save_config(cfg)
                return self._json({"ok": True, "config": masked_config(cfg)})
            if path == "/api/config/test":
                data = self._read_json()
                name = data.get("provider") or get_config().get("provider", "gemini")
                return self._json(providers.test_provider(name))
            if path == "/api/upload":
                return self._upload(parsed)
            if path == "/api/stop":
                data = self._read_json()
                agent_mod.cancel_run(str(data.get("run_key", "")))
                return self._json({"ok": True})
            if path == "/api/chat":
                return self._chat()
            return self._error("not found", 404)
        except BrokenPipeError:
            pass
        except Exception as e:
            try:
                self._error(str(e), 500)
            except Exception:
                pass

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        m = re.fullmatch(r"/api/chats/([\w-]+)", parsed.path)
        if m:
            ok = agent_mod.delete_chat(m.group(1))
            return self._json({"ok": ok})
        self._error("not found", 404)

    # -------------------------------------------------------------- handlers
    def _status(self) -> Dict[str, Any]:
        cfg = load_config()
        return {
            "version": __version__,
            "app": "UltronCLI",
            "provider": cfg.get("provider"),
            "provider_ready": _provider_ready(cfg),
            "udata": str(udata_path("_").parent),
            "skills": _count_skills(),
            "platform": __import__("platform").platform(),
            "learning": cfg.get("learning", {}),
        }

    def _upload(self, parsed) -> None:
        qs = parse_qs(parsed.query)
        name = (qs.get("name") or ["upload.bin"])[0]
        safe = f"{now_stamp()}-{slugify(name, 60)}"
        # keep the real extension
        if "." in name:
            safe += "." + name.rsplit(".", 1)[-1].lower()[:12]
        body = self._read_body()
        if not body:
            return self._error("empty upload")
        path = udata_path("inbox", safe)
        path.write_bytes(body)
        return self._json({"ok": True, "path": str(path),
                           "name": path.name, "bytes": len(body)})

    def _chat(self) -> None:
        data = self._read_json()
        message = str(data.get("message") or "").strip()
        if not message:
            return self._error("empty message")
        chat_id = str(data.get("chat_id") or "") or \
            f"chat-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        provider_override = data.get("provider")

        chat = agent_mod.load_chat(chat_id) or {"id": chat_id, "messages": []}
        messages = list(chat.get("messages", []))
        messages.append({"role": "user", "content": message})

        # SSE response - frame as read-until-close so the client can detect EOF
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        def send(obj: Dict[str, Any]) -> None:
            payload = json.dumps(obj, ensure_ascii=False)
            self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
            self.wfile.flush()

        run_key = chat_id
        send({"type": "start", "chat_id": chat_id})

        ag = Agent(provider=provider_override)
        result: Dict[str, Any] = {}
        try:
            # run the agent in this thread; events stream straight to the client
            result = ag.run(messages, emit=send, run_key=run_key)
        except Exception as e:
            send({"type": "error", "message": str(e)})
            result = {"ok": False, "error": str(e), "messages": messages}

        final_messages = result.get("messages") or messages
        try:
            agent_mod.save_chat(chat_id, final_messages)
        except Exception:
            pass
        send({"type": "saved", "chat_id": chat_id})
        try:
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except Exception:
            pass

    # ---------------------------------------------------------------- static
    def _serve_static(self, path: str) -> None:
        if path in ("/", "/index.html"):
            path = "/index.html"
        # prevent traversal
        rel = os_path_safe(path.lstrip("/"))
        if rel is None:
            return self._error("bad path", 400)
        f = STATIC_DIR / rel
        if not f.is_file():
            return self._error("not found", 404)
        ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
        body = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)


# ------------------------------------------------------------------ helpers
def os_path_safe(rel: str) -> Optional[str]:
    parts = []
    for seg in rel.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            return None
        parts.append(seg)
    return "/".join(parts)


def _merge(base: Dict[str, Any], extra: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _provider_ready(cfg: Dict[str, Any]) -> bool:
    name = cfg.get("provider", "")
    if name == "mock":
        return True
    prov = cfg.get("providers", {}).get(name, {})
    return bool(prov.get("api_key"))


def _count_skills() -> int:
    try:
        from ultroncli.skills.store import SkillStore
        return len(SkillStore().load_all())
    except Exception:
        return 0


def make_server(host: str = "0.0.0.0", port: int = 8787) -> ThreadingHTTPServer:
    ensure_udata()
    httpd = ThreadingHTTPServer((host, port), UltronHandler)
    httpd.daemon_threads = True
    return httpd


def serve_forever(host: Optional[str] = None, port: Optional[int] = None,
                  open_browser: bool = False) -> None:
    cfg = get_config().get("server", {})
    host = host or cfg.get("host", "0.0.0.0")
    port = int(port or cfg.get("port", 8787))
    # find a free port if busy
    chosen = None
    for p in range(port, port + 20):
        try:
            httpd = make_server(host, p)
            chosen = p
            break
        except OSError:
            continue
    if chosen is None:
        raise RuntimeError(f"No free port in {port}..{port + 19}")
    url = f"http://0.0.0.0:{chosen}/"
    print(f"  UltronCLI {__version__} - chat UI at {url}")
    print(f"  UData storage: {udata_path('_').parent}")
    print("  Press Ctrl+C to stop.")
    if open_browser:
        import webbrowser
        threading.Timer(0.6, lambda: webbrowser.open(
            f"http://127.0.0.1:{chosen}/")).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nBye.")
        httpd.shutdown()
