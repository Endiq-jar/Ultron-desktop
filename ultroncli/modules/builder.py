"""TaskBolt - build websites & apps from a plain-language idea.

Workflow:
  1. taskbolt_build(idea)   -> creates UData/builds/<slug>-<ts>/ and returns
                               a concrete file plan (LLM-planned when possible,
                               template fallback otherwise)
  2. the agent writes the files with write_file
  3. taskbolt_finalize(dir) -> validates, writes README + DEPLOY notes
  4. taskbolt_serve(dir)    -> serves it locally at http://0.0.0.0:<port>/...

From concept to a running app in minutes, not months.
"""

from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

from ultroncli.config import now_stamp, slugify, udata_path

_serve_registry: Dict[str, Dict[str, Any]] = {}

PLAN_PROMPT = """\
You are TaskBolt, the website/app builder inside UltronCLI. Plan a complete,
production-quality project for this idea. Respond with ONLY JSON:
{
  "kind": "static-site | webapp | landing",
  "summary": "one sentence describing what gets built",
  "files": [
    {"path": "index.html", "description": "single page app shell"}
  ],
  "run_hint": "how to run it (e.g. 'open index.html' or 'python app.py')"
}
Rules:
- 4-10 files max; vanilla HTML/CSS/JS for static sites (no build tools),
- Python (stdlib or Flask) for webapps,
- always include README.md,
- paths are relative, no '..',
- the site must look modern and work offline.
"""


def _plan_from_llm(idea: str, kind: str) -> Optional[Dict[str, Any]]:
    try:
        from ultroncli.core.providers import chat_once
        user = f"{PLAN_PROMPT}\n\nIdea: {idea}\nRequested kind: {kind}"
        raw = chat_once([{"role": "user", "content": user}],
                        max_tokens=1500, temperature=0.3, json_mode=True)
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.M)
        data = json.loads(raw)
        if data.get("files"):
            return data
    except Exception:
        return None
    return None


def _template_plan(idea: str, kind: str) -> Dict[str, Any]:
    slug = slugify(idea, 30)
    if kind == "webapp":
        return {
            "kind": "webapp",
            "summary": f"Python web app: {idea}",
            "files": [
                {"path": "app.py", "description": "Flask/stdlib web app"},
                {"path": "templates/index.html", "description": "UI page"},
                {"path": "static/style.css", "description": "styling"},
                {"path": "README.md", "description": "run instructions"},
            ],
            "run_hint": "python app.py",
        }
    return {
        "kind": "static-site",
        "summary": f"Static website: {idea}",
        "files": [
            {"path": "index.html", "description": "main page"},
            {"path": "styles.css", "description": "styling"},
            {"path": "script.js", "description": "interactivity"},
            {"path": "README.md", "description": "project info"},
        ],
        "run_hint": "open index.html (or taskbolt_serve)",
    }


STATIC_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="styles.css">
</head>
<body>
<header class="hero">
  <nav><span class="logo">{title}</span><a href="#features">Features</a><a href="#contact">Contact</a></nav>
  <div class="hero-inner">
    <h1>{title}</h1>
    <p>{subtitle}</p>
    <a class="cta" href="#features">Get started</a>
  </div>
</header>
<main>
  <section id="features" class="grid">
    <article><h3>Fast</h3><p>Loads instantly - no frameworks, no bloat.</p></article>
    <article><h3>Responsive</h3><p>Looks great on phones, tablets and desktops.</p></article>
    <article><h3>Yours</h3><p>Every file is editable and lives in your UData folder.</p></article>
  </section>
  <section id="contact" class="cta-band">
    <h2>Ready to launch?</h2>
    <p>Deploy this site anywhere: GitHub Pages, Netlify, or any static host.</p>
  </section>
</main>
<footer>&copy; {year} {title}. Built with TaskBolt / UltronCLI.</footer>
<script src="script.js"></script>
</body>
</html>
"""

STATIC_CSS = """*{box-sizing:border-box;margin:0;padding:0}
body{font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:#0f172a;background:#f8fafc;line-height:1.6}
nav{display:flex;gap:24px;align-items:center;padding:16px 6vw;background:#0f172a;color:#fff}
nav a{color:#cbd5e1;text-decoration:none}nav a:hover{color:#fff}
.logo{font-weight:700;font-size:1.1rem;margin-right:auto}
.hero{background:linear-gradient(135deg,#0f172a,#1e3a8a);color:#fff}
.hero-inner{padding:12vh 6vw;max-width:900px}
.hero h1{font-size:clamp(2rem,6vw,3.5rem);letter-spacing:-.02em}
.hero p{margin:16px 0 28px;font-size:1.15rem;color:#cbd5e1}
.cta{display:inline-block;background:#3b82f6;color:#fff;padding:12px 28px;border-radius:10px;text-decoration:none;font-weight:600}
.cta:hover{background:#2563eb}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:20px;padding:6vh 6vw}
.grid article{background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:24px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
.grid h3{margin-bottom:8px;color:#1e40af}
.cta-band{text-align:center;padding:8vh 6vw;background:#0f172a;color:#e2e8f0}
.cta-band h2{color:#fff;margin-bottom:10px}
footer{text-align:center;padding:24px;color:#64748b;font-size:.9rem}
"""

STATIC_JS = """document.querySelectorAll('a[href^="#"]').forEach(a=>{
  a.addEventListener('click',e=>{
    const el=document.querySelector(a.getAttribute('href'));
    if(el){e.preventDefault();el.scrollIntoView({behavior:'smooth'});}
  });
});
console.log('Built with TaskBolt / UltronCLI');
"""

WEBAPP_TEMPLATE = '''"""{title} - built with TaskBolt / UltronCLI (stdlib only)."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, pathlib

PAGE = pathlib.Path(__file__).parent / "templates" / "index.html"


class Handler(BaseHTTPRequestHandler):
    def _send(self, code=200, body=b"", ctype="text/html; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/hello"):
            data = json.dumps({{"message": "Hello from {title}!"}}).encode()
            self._send(200, data, "application/json")
        else:
            try:
                self._send(200, PAGE.read_bytes())
            except FileNotFoundError:
                self._send(404, b"not found", "text/plain")

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print("{title} running on http://0.0.0.0:8000")
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
'''

WEBAPP_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="/static/style.css">
</head>
<body>
<main>
  <h1>{title}</h1>
  <p>Web app built with TaskBolt / UltronCLI.</p>
  <button id="btn">Call /api/hello</button>
  <pre id="out"></pre>
</main>
<script>
document.getElementById('btn').onclick = async () => {{
  const r = await fetch('/api/hello');
  document.getElementById('out').textContent = JSON.stringify(await r.json(), null, 2);
}};
</script>
</body></html>
"""

WEBAPP_CSS = """body{font-family:system-ui,sans-serif;background:#0d1117;color:#e6edf3;
display:grid;place-items:center;min-height:100vh;margin:0}
main{{text-align:center}} button{{background:#238636;color:#fff;border:0;
padding:12px 24px;border-radius:8px;font-size:1rem;cursor:pointer}}
pre{{background:#161b22;padding:16px;border-radius:8px;text-align:left;
min-width:280px;margin-top:20px}}"""


def build(idea: str, kind: str = "website") -> Dict[str, Any]:
    """Step 1: create the project folder and return the file plan."""
    kind = "webapp" if kind in ("webapp", "app", "python") else "static-site"
    slug = slugify(idea, 40)
    proj = udata_path("builds", f"{slug}-{now_stamp()}")
    proj.mkdir(parents=True, exist_ok=True)

    plan = _plan_from_llm(idea, kind) or _template_plan(idea, kind)
    plan["dir"] = str(proj)
    plan["idea"] = idea

    (proj / ".taskbolt.json").write_text(
        json.dumps({**plan, "created": now_stamp()}, indent=2), encoding="utf-8")

    return {
        "ok": True,
        "dir": str(proj),
        "kind": plan.get("kind"),
        "summary": plan.get("summary", ""),
        "run_hint": plan.get("run_hint", ""),
        "files": plan.get("files", []),
        "message": (
            f"Project folder created: {proj}\n"
            f"Plan: {plan.get('summary', '')}\n"
            "Now create every listed file with write_file (full contents), "
            "then call taskbolt_finalize."
        ),
    }


def seed_template(dir_path: str) -> Dict[str, Any]:
    """Drop a complete working static template (offline / quick mode)."""
    d = Path(dir_path)
    if not d.is_dir():
        return {"ok": False, "error": f"Not a project dir: {d}"}
    idea = d.name
    title = idea.split("-")[0].title() or "My Site"
    (d / "index.html").write_text(
        STATIC_TEMPLATE.format(title=title, subtitle="Built with TaskBolt.",
                               year=time.strftime("%Y")), encoding="utf-8")
    (d / "styles.css").write_text(STATIC_CSS, encoding="utf-8")
    (d / "script.js").write_text(STATIC_JS, encoding="utf-8")
    (d / "README.md").write_text(
        f"# {title}\n\nBuilt from idea: {idea}\n\nServe with "
        "`taskbolt_serve` or open index.html.\n", encoding="utf-8")
    return {"ok": True, "dir": str(d),
            "files": ["index.html", "styles.css", "script.js", "README.md"],
            "message": f"Template written to {d}"}


def finalize(dir_path: str) -> Dict[str, Any]:
    """Step 3: validate the project and add README/DEPLOY if missing."""
    d = Path(dir_path)
    if not d.is_dir():
        return {"ok": False, "error": f"Not a project dir: {d}"}
    files = sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file())
    if not files:
        return {"ok": False, "error": "Project folder is empty - write files first."}

    added = []
    if not any(f.lower() == "readme.md" for f in files):
        (d / "README.md").write_text(
            f"# {d.name}\n\nBuilt with TaskBolt / UltronCLI.\n\n## Files\n"
            + "\n".join(f"- `{f}`" for f in files) + "\n", encoding="utf-8")
        added.append("README.md")

    deploy = d / "DEPLOY.md"
    if not deploy.exists():
        deploy.write_text(
            "# Deploy\n\n- **Static site** (index.html): push to GitHub -> "
            "Settings -> Pages, or drag the folder onto https://app.netlify.com/drop\n"
            "- **Web app** (app.py): run `python app.py` locally, or deploy to "
            "any Python host (Render, Railway, Fly.io)\n",
            encoding="utf-8")
        added.append("DEPLOY.md")

    return {
        "ok": True, "dir": str(d), "files": files, "added": added,
        "message": f"Project finalized: {len(files)} files in {d}"
                   + (f" (added {', '.join(added)})" if added else ""),
    }


def _free_port(preferred: int = 0) -> int:
    if preferred:
        return preferred
    with socket.socket() as s:
        s.bind(("0.0.0.0", 0))
        return s.getsockname()[1]


def serve(dir_path: str, port: int = 0) -> Dict[str, Any]:
    """Step 4: serve the project on 0.0.0.0 so the user can click a link."""
    d = Path(dir_path).resolve()
    if not d.is_dir():
        return {"ok": False, "error": f"Not a project dir: {d}"}
    key = str(d)
    if key in _serve_registry and _serve_registry[key].get("running"):
        return {"ok": True, "url": _serve_registry[key]["url"],
                "message": f"Already running: {_serve_registry[key]['url']}"}

    port = _free_port(port)
    directory = str(d)

    class Quiet(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=directory, **kwargs)

        def log_message(self, *a):
            pass

    try:
        httpd = ThreadingHTTPServer(("0.0.0.0", port), Quiet)
    except OSError as e:
        return {"ok": False, "error": f"Could not bind port {port}: {e}"}

    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    url = f"http://0.0.0.0:{port}/"
    _serve_registry[key] = {"httpd": httpd, "url": url, "running": True}
    return {"ok": True, "url": url,
            "message": f"Serving {d.name} at {url} (live preview link)"}


def stop(dir_path: str) -> Dict[str, Any]:
    key = str(Path(dir_path).resolve())
    entry = _serve_registry.pop(key, None)
    if entry:
        try:
            entry["httpd"].shutdown()
        except Exception:
            pass
        return {"ok": True, "message": "Stopped."}
    return {"ok": False, "error": "Not serving."}


def list_builds() -> List[Dict[str, Any]]:
    builds = udata_path("builds")
    out = []
    if builds.is_dir():
        for d in sorted(builds.iterdir(), reverse=True):
            if d.is_dir():
                n = sum(1 for p in d.rglob("*") if p.is_file())
                out.append({"name": d.name, "path": str(d), "files": n})
    return out
