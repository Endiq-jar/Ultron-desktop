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
  GET    /api/mobile          LAN URLs + QR target for the phone panel
  GET    /api/mobile/qr.svg   scannable QR code for the UI address
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import subprocess
import sys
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

    def _raw(self, body: bytes, ctype: str, cache: str = "no-store") -> None:
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def _port(self) -> int:
        """TCP port this request arrived on (phone URLs must include it)."""
        host = (self.headers.get("Host") or "").strip()
        tail = ""
        if host.startswith("["):                 # [::1]:8787
            tail = host.rsplit(":", 1)[-1]
        elif host.count(":") == 1:               # 192.168.1.5:8787
            tail = host.rsplit(":", 1)[-1]
        if tail.isdigit():
            return int(tail)
        try:
            return int(get_config().get("server", {}).get("port", 8787))
        except Exception:
            return 8787

    def _mobile(self) -> Dict[str, Any]:
        from ultroncli.server.mobile import mobile_info
        bind = str(get_config().get("server", {}).get("host", "0.0.0.0"))
        return mobile_info(self._port(), bind,
                           self.headers.get("Host") or "")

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
                return self._json(_providers_status())
            if path == "/api/pc/status":
                from ultroncli.pc.controller import get_controller
                return self._json(get_controller().status())
            if path == "/api/pc/history":
                qs = parse_qs(parsed.query)
                limit = int((qs.get("limit") or ["20"])[0])
                view = (qs.get("view") or ["actions"])[0]
                from ultroncli.pc.history import ActionHistory
                h = ActionHistory()
                if view == "stats":
                    return self._json({"ok": True, "stats": h.stats()})
                return self._json({"ok": True, "actions": h.tail(limit)})
            if path == "/api/pc/approvals":
                from ultroncli.pc.executor import ApprovalHub
                return self._json({"pending": ApprovalHub().pending()})
            if path == "/api/mobile":
                return self._json(self._mobile())
            if path == "/api/mobile/qr.svg":
                from ultroncli.server.mobile import qr_svg
                info = self._mobile()
                try:
                    svg = qr_svg(str(info.get("qr_target") or ""))
                except ValueError as exc:
                    return self._error(str(exc), 400)
                return self._raw(svg.encode("utf-8"), "image/svg+xml")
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
            if path == "/api/providers/test":
                data = self._read_json()
                from ultroncli.ai.manager import get_manager
                return self._json(get_manager(refresh=True).test_provider(
                    str(data.get("name") or data.get("provider") or "")))
            if path == "/api/providers/models/refresh":
                data = self._read_json()
                from ultroncli.ai.manager import get_manager
                mgr = get_manager(refresh=True)
                name = str(data.get("name") or data.get("provider") or "")
                try:
                    count = mgr.refresh_provider_models(name)
                except Exception as e:
                    return self._json({"ok": False, "error": str(e)})
                return self._json({"ok": True, "provider": name,
                                   "count": count,
                                   "models": list(
                                       mgr.registry.known_models(name))})
            if path == "/api/providers/models/test":
                data = self._read_json()
                from ultroncli.ai.manager import get_manager
                return self._json(get_manager(refresh=True).test_models(
                    str(data.get("name") or data.get("provider") or ""),
                    limit=int(data.get("limit") or 0)))
            if path == "/api/providers/config":
                return self._json(_save_provider_config(self._read_json()))
            if path == "/api/routing/config":
                return self._json(_routing_config(self._read_json()))
            if path == "/api/pc/config":
                return self._json(_pc_config(self._read_json()))
            if path == "/api/pc/stop":
                data = self._read_json()
                from ultroncli.pc.controller import get_controller
                raw = str(data.get("action") or data.get("op") or "set")
                on = raw in ("set", "on", "true", "emergency_stop", "stop")
                get_controller().set_emergency(on)
                return self._json({"ok": True, "emergency_stop": on})
            if path == "/api/pc/approve":
                data = self._read_json()
                from ultroncli.pc.executor import decide_approval
                return self._json(decide_approval(
                    str(data.get("id", "")), bool(data.get("approve"))))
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
        ctype = _static_ctype(f)
        body = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        if rel == "sw.js":                  # allow the worker to claim "/"
            self.send_header("Service-Worker-Allowed", "/")
        self.end_headers()
        self.wfile.write(body)


# ------------------------------------------------------------------ helpers
def _providers_status() -> Dict[str, Any]:
    """Full provider management payload (Part 14 Providers page)."""
    from ultroncli.ai.manager import get_manager
    from ultroncli.security import security_status
    mgr = get_manager(refresh=True)
    out = mgr.status()
    out["security"] = security_status()
    return out


def _print_phone_hint(port: int, bind: Optional[str]) -> None:
    """Show the address a phone on the same Wi-Fi should open."""
    try:
        from ultroncli.server.mobile import mobile_info
        info = mobile_info(port, bind or "0.0.0.0")
    except Exception:
        return
    urls = info.get("urls") or []
    if info.get("loopback_only"):
        print("  Phone: server bound to localhost only - restart with "
              "--host 0.0.0.0 to reach it from a phone")
        return
    if not urls:
        return
    print(f"  Phone (same Wi-Fi): {urls[0]}")
    print("  Scan the QR in the sidebar (Phone) to open it on your phone.")


def _kick_model_refresh() -> None:
    """Pull every configured provider's full model list in the
    background (after a key/model save) so the UI and conversations
    see ALL models, not just the static catalog."""
    if os.environ.get("ULTRON_MOCK"):
        return

    def _bg() -> None:
        try:
            from ultroncli.ai.manager import get_manager
            get_manager().refresh_all_models()
        except Exception:
            pass

    threading.Thread(target=_bg, daemon=True).start()


def _save_provider_config(data: Dict[str, Any]) -> Dict[str, Any]:
    """Update one provider's key/model/base_url/default + refresh manager."""
    name = str(data.get("name", ""))
    cfg = load_config()
    if name not in cfg.get("providers", {}):
        return {"ok": False, "error": f"unknown provider '{name}'"}
    prov = cfg["providers"][name]
    for field in ("model", "base_url", "api_key"):
        if data.get(field) is not None and str(data.get(field)) != "":
            prov[field] = str(data[field])
        elif field == "api_key" and data.get("clear_key"):
            prov["api_key"] = ""
    if data.get("default"):
        cfg["provider"] = name
    save_config(cfg)
    from ultroncli.ai.manager import get_manager
    get_manager(refresh=True)
    _kick_model_refresh()
    return {"ok": True, "config": masked_config(cfg),
            "message": f"{name} updated"}


def _routing_config(data: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_config()
    routing = cfg.setdefault("routing", {})
    allowed = {"enabled", "strategy", "auto_failover",
               "max_failover_attempts", "max_models_per_provider",
               "timeout_seconds", "prefer_free_models", "daily_token_budget",
               "parallel_enabled", "parallel_providers", "fallback_order",
               "preferences"}
    for k, v in (data or {}).items():
        if k in allowed:
            routing[k] = v
    save_config(cfg)
    from ultroncli.ai.manager import get_manager
    get_manager(refresh=True)
    return {"ok": True, "routing": cfg["routing"]}


def _pc_config(data: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_config()
    pc = cfg.setdefault("pc", {})
    allowed = {"enabled", "require_approval_level", "auto_approve_level1",
               "browser_enabled", "allow_app_close", "powershell_timeout"}
    for k, v in (data or {}).items():
        if k in allowed:
            pc[k] = v
        elif k == "vision" and isinstance(v, dict):
            pc.setdefault("vision", {}).update(v)
    if "emergency_stop" in data:
        from ultroncli.pc.permissions import set_emergency_stop
        set_emergency_stop(bool(data["emergency_stop"]))
        pc["emergency_stop"] = bool(data["emergency_stop"])
    save_config(cfg)
    from ultroncli.pc.controller import get_controller
    get_controller(refresh=True)
    return {"ok": True, "pc": cfg["pc"]}


def _static_ctype(path: Path) -> str:
    """Content type for a static file (PWA files need exact types)."""
    override = {
        ".webmanifest": "application/manifest+json",
        ".json": "application/json",
        ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".svg": "image/svg+xml",
        ".html": "text/html; charset=utf-8",
        ".png": "image/png",
        ".ico": "image/x-icon",
    }.get(path.suffix.lower())
    return override or mimetypes.guess_type(str(path))[0] or "application/octet-stream"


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


def find_app_browser() -> Optional[str]:
    """Find Edge/Chrome - both open a chrome-less standalone window via
    ``--app`` mode (no tabs, no address bar: behaves like a native app).
    Returns the executable path, or None when neither exists."""
    import shutil
    candidates = []
    if os.name == "nt":
        bases = [os.environ.get("ProgramFiles", ""),
                 os.environ.get("ProgramFiles(x86)", ""),
                 os.environ.get("LOCALAPPDATA", "")]
        rels = ["Microsoft/Edge/Application/msedge.exe",
                "Google/Chrome/Application/chrome.exe",
                "Chromium/Application/chrome.exe"]
        for base in bases:
            if base:
                for rel in rels:
                    candidates.append(Path(base) / rel)
        names = ["msedge", "chrome", "chromium"]
    elif sys.platform == "darwin":
        candidates = [
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/"
                 "Microsoft Edge"),
            Path("/Applications/Google Chrome.app/Contents/MacOS/"
                 "Google Chrome"),
        ]
        names = []
    else:
        names = ["google-chrome", "chromium", "chromium-browser",
                 "microsoft-edge", "chrome"]
    for c in candidates:
        if c.is_file():
            return str(c)
    for n in names:
        found = shutil.which(n)
        if found:
            return found
    return None


def open_app_window(url: str, exe: Optional[str] = None) -> bool:
    """Open the UI in a standalone app window (Chromium ``--app`` mode).
    Returns False when no capable browser is available."""
    exe = exe or find_app_browser()
    if not exe:
        return False
    try:
        subprocess.Popen([exe, f"--app={url}"])
        return True
    except OSError:
        return False


def _launch_ui(url: str, force_browser: bool = False) -> None:
    """App window first; classic browser only as fallback or when asked."""
    if not force_browser:
        exe = find_app_browser()
        if exe:
            print(f"  Opening app window ({Path(exe).name})...")
            if open_app_window(url, exe):
                return
    import webbrowser
    print("  Opening in your default browser...")
    try:
        webbrowser.open(url)
    except Exception:
        pass


def _is_ultron_running(port: int) -> bool:
    """True when an UltronCLI UI is already served on this port."""
    try:
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/",
                                    timeout=1.5) as resp:
            return b"UltronCLI" in resp.read(8192)
    except Exception:
        return False


def serve_forever(host: Optional[str] = None, port: Optional[int] = None,
                  open_browser: bool = False,
                  force_browser: bool = False) -> None:
    if os.name == "nt":   # tidy console title for the app experience
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW("UltronCLI")
        except Exception:
            pass
    cfg = get_config().get("server", {})
    host = host or cfg.get("host", "0.0.0.0")
    port = int(port or cfg.get("port", 8787))
    # find a free port if busy; if UltronCLI itself already owns the
    # preferred port, point the user at the running instance instead
    # of starting a twin
    chosen = None
    already = None
    for p in range(port, port + 20):
        try:
            httpd = make_server(host, p)
            chosen = p
            break
        except OSError:
            if p == port and _is_ultron_running(p):
                already = p
            continue
    if already is not None:
        print(f"  UltronCLI is already running - chat UI at "
              f"http://localhost:{already}/")
        _print_phone_hint(already, host)
        print(f"  UData storage: {udata_path('_').parent}")
        if open_browser:
            threading.Timer(
                0.6, _launch_ui,
                kwargs={"url": f"http://127.0.0.1:{already}/",
                        "force_browser": force_browser}).start()
        return
    if chosen is None:
        raise RuntimeError(f"No free port in {port}..{port + 19}")
    url = f"http://localhost:{chosen}/"
    print(f"  UltronCLI {__version__} - chat UI at {url}")
    _print_phone_hint(chosen, host)
    print(f"  UData storage: {udata_path('_').parent}")
    print("  Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(
            0.6, _launch_ui,
            kwargs={"url": f"http://127.0.0.1:{chosen}/",
                    "force_browser": force_browser}).start()
    # pull every configured provider's FULL model list in the
    # background so conversations can use all models immediately
    _kick_model_refresh()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nBye.")
        httpd.shutdown()
