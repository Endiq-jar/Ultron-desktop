"""Tool registry - the hands of UltronCLI.

Every capability (files, shell, web, browser, TaskBolt, slides, PC fixes,
installs, code, documents, research, footprint, skills, memory) is exposed
to the model as a JSON-schema function tool. ``execute`` runs a tool and
always returns a string the model can read (errors included), so the agent
loop can self-correct.
"""

from __future__ import annotations

import json
import os
import platform
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ultroncli.config import get_config, udata_path

MAX_RESULT_CHARS = 30_000

# --------------------------------------------------------------------------
# Safety guard
# --------------------------------------------------------------------------

DANGEROUS_PATTERNS = [
    r"\brm\s+-rf\s+/(?!home|tmp|Users|\*)",
    r"\brm\s+-rf\s+~\s*$",
    r"\bmkfs\b", r"\bdd\s+if=.*of=/dev/",
    r"\bformat\s+[a-z]:", r"\bdiskpart\b.*\bclean\b",
    r"\bdel\s+/[sfq]\s+[a-z]:\\?\s*$",
    r"\bshutil\.rmtree\(['\"]/(?!tmp|home)",
    r"\bshutdown\b", r"\bpoweroff\b", r"\bhalt\b",
    r"\breg\s+delete\s+HKLM", r"\bRemove-Item\s+-Recurse\s+[a-z]:\\",
    r":\(\)\s*\{.*\|.*&.*\};",       # fork bomb
    r"\bchmod\s+-R\s+777\s+/",
    r">\s*/dev/sd[a-z]\b",
]


def guard_command(command: str) -> Optional[str]:
    """Return an error string when the command is destructive; else None."""
    cfg = get_config()
    if cfg.get("safety", {}).get("allow_dangerous_commands"):
        return None
    for pat in DANGEROUS_PATTERNS:
        if re.search(pat, command, re.I):
            return (f"BLOCKED dangerous command (matches '{pat}'). Explain the "
                    "risk to the user; only if they insist, re-run with "
                    "config safety.allow_dangerous_commands=true.")
    return None


def _guard_path(path: str, for_write: bool) -> Optional[str]:
    """Block writes to system locations and .git unless allowed."""
    if not for_write:
        return None
    cfg = get_config()
    if cfg.get("safety", {}).get("allow_system_writes"):
        return None
    try:
        p = Path(path).expanduser().resolve()
    except Exception:
        return None
    parts = [x.lower() for x in p.parts]
    if ".git" in parts:
        return "Refusing to write inside .git/ (version control protection)."
    if platform.system() == "Windows":
        if any(str(p).lower().startswith(f"{c}:\\windows")
               for c in "abcdefghijklmnopqrstuvwxyz"):
            return "Refusing to write into Windows system directory."
    else:
        if str(p).startswith(("/etc/", "/usr/", "/bin/", "/sbin/", "/boot/",
                              "/var/lib/", "/System/")):
            return "Refusing to write into a system directory."
    return None


def _clip(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    text = str(text)
    if len(text) <= limit:
        return text
    return text[: limit // 2] + "\n...\n[truncated]\n...\n" + text[-limit // 2:]


# --------------------------------------------------------------------------
# Tool definition
# --------------------------------------------------------------------------

@dataclass
class Tool:
    name: str
    description: str
    parameters: Dict[str, Any]
    handler: Callable[[Dict[str, Any]], Any]

    def schema(self) -> Dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _obj(props: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {"type": "object", "properties": props, "required": required}


def _s(desc: str) -> Dict[str, Any]:
    return {"type": "string", "description": desc}


def _b(desc: str) -> Dict[str, Any]:
    return {"type": "boolean", "description": desc}


# --------------------------------------------------------------------------
# Handlers
# --------------------------------------------------------------------------

def _t_shell(a):
    from ultroncli.modules.coder import run_shell
    return run_shell(a["command"], cwd=a.get("cwd"), timeout=int(a.get("timeout", 120)))


def _t_read_file(a):
    p = Path(a["path"]).expanduser()
    if not p.is_file():
        return f"ERROR: file not found: {p}"
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return f"ERROR reading {p}: {e}"
    return _clip(f"{p} ({len(text)} chars)\n\n{text}")


def _t_write_file(a):
    err = _guard_path(a["path"], for_write=True)
    if err:
        return f"ERROR: {err}"
    p = Path(a["path"]).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p  # relative paths resolve against the repo root
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(a["content"], encoding="utf-8")
    return f"Wrote {len(a['content'])} chars to {p}"


def _t_list_dir(a):
    p = Path(a.get("path", ".")).expanduser()
    if not p.is_dir():
        return f"ERROR: not a directory: {p}"
    entries = []
    try:
        children = sorted(p.iterdir(), key=lambda c: (c.is_file(), c.name.lower()))
        for i, child in enumerate(children):
            if i >= 200:
                entries.append("... (more entries omitted)")
                break
            mark = "/" if child.is_dir() else ""
            try:
                size = "" if child.is_dir() else f"  {child.stat().st_size} B"
            except OSError:
                size = ""
            entries.append(f"{child.name}{mark}{size}")
    except PermissionError:
        return f"ERROR: permission denied: {p}"
    return f"{p}:\n" + ("\n".join(entries) if entries else "(empty)")


def _t_web_search(a):
    from ultroncli.modules import research
    results = research.search(a["query"], limit=int(a.get("limit", 8)))
    return research.format_search_results(results)


def _t_web_read(a):
    from ultroncli.modules import research
    try:
        return _clip(research.read_url(a["url"]))
    except Exception as e:
        return f"ERROR reading {a['url']}: {e}"


def _t_browser_open(a):
    from ultroncli.modules import browser
    r = browser.open_url(a["url"])
    return _clip(json.dumps(r, ensure_ascii=False, indent=2) if isinstance(r, dict) else str(r))


def _t_browser_click(a):
    from ultroncli.modules import browser
    r = browser.click(a["selector_or_text"])
    return _clip(json.dumps(r, ensure_ascii=False, indent=2))


def _t_browser_fill(a):
    from ultroncli.modules import browser
    r = browser.fill(a["field"], a["value"])
    return _clip(json.dumps(r, ensure_ascii=False, indent=2))


def _t_browser_snapshot(a):
    from ultroncli.modules import browser
    r = browser.snapshot_text()
    return _clip(json.dumps(r, ensure_ascii=False, indent=2))


def _t_browser_close(a):
    from ultroncli.modules import browser
    return json.dumps(browser.close())


def _t_taskbolt_build(a):
    from ultroncli.modules import builder
    kind = a.get("kind") or get_config().get("features", {}).get(
        "taskbolt_default_kind", "website")
    r = builder.build(a["idea"], kind=kind)
    return json.dumps(r, ensure_ascii=False, indent=2)


def _t_taskbolt_seed(a):
    from ultroncli.modules import builder
    return json.dumps(builder.seed_template(a["dir"]), ensure_ascii=False, indent=2)


def _t_taskbolt_finalize(a):
    from ultroncli.modules import builder
    return json.dumps(builder.finalize(a["dir"]), ensure_ascii=False, indent=2)


def _t_taskbolt_serve(a):
    from ultroncli.modules import builder
    return json.dumps(builder.serve(a["dir"], port=int(a.get("port", 0))),
                      ensure_ascii=False, indent=2)


def _t_slides(a):
    from ultroncli.modules import slides
    r = slides.create_presentation(a["topic"], requirements=a.get("requirements", ""))
    return json.dumps(r, ensure_ascii=False, indent=2)


def _t_system_diagnose(a):
    from ultroncli.modules import system_fix
    return system_fix.diagnose_markdown()


def _t_system_clean(a):
    from ultroncli.modules import system_fix
    return json.dumps(system_fix.clean_junk(apply=bool(a.get("apply", False))),
                      ensure_ascii=False, indent=2)


def _t_system_optimize(a):
    from ultroncli.modules import system_fix
    return json.dumps(system_fix.optimize_actions(apply=bool(a.get("apply", False))),
                      ensure_ascii=False, indent=2)


def _t_startup_items(a):
    from ultroncli.modules import system_fix
    items = system_fix.startup_items()
    if not items:
        return "No startup items found (or unsupported OS)."
    return "\n".join(f"- {i['name']}: {i['value']}" for i in items)


def _t_software_search(a):
    from ultroncli.modules import installer
    return json.dumps(installer.search(a["query"]), ensure_ascii=False, indent=2)


def _t_software_install(a):
    from ultroncli.modules import installer
    return json.dumps(installer.install(a["name"], confirm=bool(a.get("confirm", False))),
                      ensure_ascii=False, indent=2)


def _t_read_document(a):
    from ultroncli.modules import reader
    return _clip(reader.summarize_for_prompt(a["path"]))


def _t_code_run(a):
    from ultroncli.modules import coder
    r = coder.debug(a["code"]) if a.get("debug", True) else coder.run_python(code=a["code"])
    return _clip(json.dumps(r, ensure_ascii=False, indent=2))


def _t_code_project(a):
    from ultroncli.modules import coder
    files = a.get("files") or {}
    if not isinstance(files, dict):
        return "ERROR: files must be an object {path: content}"
    return json.dumps(coder.write_project(a["name"], files), ensure_ascii=False, indent=2)


def _t_footprint_scan(a):
    from ultroncli.modules import footprint
    return _clip(json.dumps(
        footprint.scan({"name": a.get("name", ""), "email": a.get("email", "")}),
        ensure_ascii=False, indent=2))


def _t_footprint_templates(a):
    from ultroncli.modules import footprint
    return _clip(json.dumps(
        footprint.removal_templates({"name": a.get("name", ""),
                                     "email": a.get("email", "")}),
        ensure_ascii=False, indent=2))


def _t_footprint_status(a):
    from ultroncli.modules import footprint
    return json.dumps(footprint.status_summary(), ensure_ascii=False, indent=2)


def _t_skill_save(a):
    from ultroncli.skills.store import Skill, SkillStore
    store = SkillStore()
    steps = a.get("steps") or []
    body = "## Steps\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)) \
        if steps else "## Steps\n1. (see description)"
    sk = Skill(id="", name=a["name"], description=a.get("description", a["name"]),
               trigger=a.get("trigger", ""), tags=a.get("tags", ""), body=body)
    path = store.save(sk)
    return f"Saved skill '{sk.name}' to {path}"


def _t_skill_use(a):
    from ultroncli.skills.store import SkillStore
    store = SkillStore()
    sk = store.get(a["id"])
    if not sk:
        names = [f"{s.id} ({s.name})" for s in store.load_all()]
        return "ERROR: skill not found. Available: " + ("; ".join(names) or "none")
    store.record_use(sk.id, success=True)
    return (f"Skill: {sk.name} v{sk.version} (used {sk.uses}x)\n"
            f"Description: {sk.description}\n\n{sk.body}")


def _t_skill_list(a):
    from ultroncli.skills.store import SkillStore
    store = SkillStore()
    skills = store.load_all()
    if not skills:
        return "No skills learned yet."
    query = str((a or {}).get("query") or "").strip()
    if query:
        # 100+ skills ship with the app; search instead of dumping them all
        matches = store.search(query, limit=25)
        if not matches:
            return (f"No skill matches '{query}'. Try a broader word "
                    "(e.g. 'pdf', 'gaming', 'backup', 'image').")
        shown = "\n".join(
            f"- {s.id} | {s.name} v{s.version} (uses {s.uses}) - {s.description}"
            for s in matches)
        total = len(store.search(query, limit=1000))
        if total > len(matches):
            shown += f"\n... {total - len(matches)} more matches - narrow the query"
        return shown
    return "\n".join(
        f"- {s.id} | {s.name} v{s.version} (uses {s.uses}) - {s.description}"
        for s in skills)


def _t_memory_save(a):
    from ultroncli.memory import save_fact
    entry = save_fact(a["text"], source="agent")
    return f"Saved memory: {entry['text'][:80]}"


def _t_memory_search(a):
    from ultroncli.memory import search_facts
    hits = search_facts(a["query"])
    if not hits:
        return "No matching memories."
    return "\n".join(f"- [{h.get('ts', '')}] {h['text']}" for h in hits)


def _t_udata_tree(a):
    root = udata_path("_").parent
    lines = []
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        count = sum(1 for _ in folder.rglob("*") if _.is_file())
        lines.append(f"{folder.name}/ ({count} files)")
    return "UData contents:\n" + ("\n".join(lines) or "(empty)")


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------

TOOLS: List[Tool] = [
    Tool("shell",
         "Run a shell command on the user's computer (installs, git, compilers, "
         "system tools). Destructive commands are blocked by a safety guard. "
         "Read the output before continuing.",
         _obj({"command": _s("Command to run"),
               "cwd": _s("Optional working directory"),
               "timeout": {"type": "integer", "description": "Seconds (default 120)"}},
              ["command"]),
         _t_shell),

    Tool("read_file", "Read any file and return its contents.",
         _obj({"path": _s("File path")}, ["path"]), _t_read_file),

    Tool("write_file",
         "Create or overwrite a file. Use UData paths for anything you produce "
         "(e.g. UData/code/x.py, UData/builds/...).",
         _obj({"path": _s("File path"), "content": _s("Full file content")},
              ["path", "content"]), _t_write_file),

    Tool("list_dir", "List a directory's contents.",
         _obj({"path": _s("Directory path (default '.')")}, []), _t_list_dir),

    Tool("web_search",
         "Search the web (DuckDuckGo, Wikipedia fallback). Returns titles, "
         "URLs and snippets.",
         _obj({"query": _s("Search query"),
               "limit": {"type": "integer", "description": "max results (8)"}},
              ["query"]), _t_web_search),

    Tool("web_read", "Fetch a URL and return its readable text.",
         _obj({"url": _s("http(s) URL")}, ["url"]), _t_web_read),

    Tool("browser_open",
         "Open a page in the real browser (navigate). Returns page text, links, "
         "forms and a screenshot when Playwright is installed.",
         _obj({"url": _s("URL to open")}, ["url"]), _t_browser_open),

    Tool("browser_click", "Click a link/button/element on the open page.",
         _obj({"selector_or_text": _s("css selector, css=..., or visible text")},
              ["selector_or_text"]), _t_browser_click),

    Tool("browser_fill",
         "Fill a form field on the open page by name/placeholder.",
         _obj({"field": _s("field name or placeholder"),
               "value": _s("value to type")}, ["field", "value"]), _t_browser_fill),

    Tool("browser_snapshot",
         "Get the current page's text, URL and screenshot path.",
         _obj({}, []), _t_browser_snapshot),

    Tool("browser_close", "Close the browser session.", _obj({}, []),
         _t_browser_close),

    Tool("taskbolt_build",
         "Step 1 of building a website/app (TaskBolt): create the project "
         "folder in UData/builds and get the file plan. Then write the files "
         "with write_file and finish with taskbolt_finalize.",
         _obj({"idea": _s("Plain-language description of the site/app"),
               "kind": _s("website | webapp (default website)")}, ["idea"]),
         _t_taskbolt_build),

    Tool("taskbolt_seed",
         "Drop a complete working static-site template into a project folder "
         "(fast offline mode of TaskBolt).",
         _obj({"dir": _s("project directory")}, ["dir"]), _t_taskbolt_seed),

    Tool("taskbolt_finalize",
         "Step 3: validate the project, add README/DEPLOY if missing.",
         _obj({"dir": _s("project directory")}, ["dir"]), _t_taskbolt_finalize),

    Tool("taskbolt_serve",
         "Step 4: serve the project locally and return a clickable URL.",
         _obj({"dir": _s("project directory"),
               "port": {"type": "integer", "description": "0 = auto"}}, ["dir"]),
         _t_taskbolt_serve),

    Tool("create_presentation",
         "Create a presentation on a topic: structured outline -> HTML deck "
         "(browser/print) + real .pptx. Saved to UData/presentations/.",
         _obj({"topic": _s("Presentation topic"),
               "requirements": _s("optional extra requirements")},
              ["topic"]), _t_slides),

    Tool("system_diagnose",
         "Deep PC health check: OS, CPU, RAM, disks, top processes, junk files, "
         "issues. Run this first for any 'fix my computer' request.",
         _obj({}, []), _t_system_diagnose),

    Tool("system_clean",
         "List junk files (dry run) or delete them. Call with apply=false first, "
         "show the user what will be deleted, then apply=true after confirmation.",
         _obj({"apply": _b("false = list only (default), true = delete")},
              []), _t_system_clean),

    Tool("system_optimize",
         "Plan (apply=false) or apply (apply=true) performance optimizations: "
         "power plan, DNS cache, cache purge.",
         _obj({"apply": _b("false = plan only (default), true = execute")},
              []), _t_system_optimize),

    Tool("startup_items", "List programs that start with the machine.",
         _obj({}, []), _t_startup_items),

    Tool("software_search",
         "Find an application in the system package manager (winget/choco/"
         "scoop/apt/brew).",
         _obj({"query": _s("app name")}, ["query"]), _t_software_search),

    Tool("software_install",
         "Install an application. Requires confirm=true - ask the user first "
         "unless safety.auto_confirm_installs is on.",
         _obj({"name": _s("package name or id"),
               "confirm": _b("user approved this install")}, ["name"]),
         _t_software_install),

    Tool("read_document",
         "Read & analyze any document: txt, md, csv, json, docx, xlsx, pdf, "
         "images, html. Returns a structured extract.",
         _obj({"path": _s("file path")}, ["path"]), _t_read_document),

    Tool("code_run",
         "Run Python code and return stdout/stderr with a trimmed traceback "
         "so you can fix errors and rerun.",
         _obj({"code": _s("Python source"),
               "debug": _b("true = include fix-oriented diagnosis (default)")},
              ["code"]), _t_code_run),

    Tool("code_project",
         "Create a code project under UData/code/ from {path: content} files.",
         _obj({"name": _s("project name"),
               "files": {"type": "object",
                         "description": "map of relative path -> file content"}},
              ["name", "files"]), _t_code_project),

    Tool("footprint_scan",
         "Scan data brokers / people-search sites for the user's OWN personal "
         "data (read-only). Returns a report + removal plan in UData/footprint/.",
         _obj({"name": _s("full name to scan"),
               "email": _s("email (optional)")}, ["name"]), _t_footprint_scan),

    Tool("footprint_templates",
         "Generate ready-to-send removal/opt-out email templates for all brokers.",
         _obj({"name": _s("full name"),
               "email": _s("email")}, ["name"]), _t_footprint_templates),

    Tool("footprint_status",
         "Show digital-footprint removal progress (pending/submitted/removed).",
         _obj({}, []), _t_footprint_status),

    Tool("skill_save",
         "Persist a reusable skill learned from this task (self-learning loop).",
         _obj({"name": _s("short imperative title"),
               "description": _s("one line: what it does / when to use"),
               "steps": {"type": "array", "items": {"type": "string"},
                         "description": "ordered steps"},
               "trigger": _s("comma phrases that should trigger it"),
               "tags": _s("comma tags")}, ["name", "description", "steps"]),
         _t_skill_save),

    Tool("skill_use", "Load a previously learned skill and follow it.",
         _obj({"id": _s("skill id")}, ["id"]), _t_skill_use),

    Tool("skill_list",
         "List learned/shipped skills, or search them: pass a short query "
         "(e.g. \"pdf\", \"gaming\", \"backup\") to find the right skill.",
         _obj({"query": _s("optional keywords to search")}, []), _t_skill_list),

    Tool("memory_save",
         "Persist a durable fact about this machine/user so future runs know it.",
         _obj({"text": _s("the fact")}, ["text"]), _t_memory_save),

    Tool("memory_search", "Search persisted memories.",
         _obj({"query": _s("keywords")}, ["query"]), _t_memory_search),

    Tool("udata_tree",
         "Show what's stored in UData (all assistant files live there).",
         _obj({}, []), _t_udata_tree),
]


def _register_pc_tools() -> None:
    """Attach the PC automation tool set (ultroncli.pc) to the registry."""
    try:
        from ultroncli.pc.tools import PC_TOOLS
    except Exception:
        return
    existing = {t.name for t in TOOLS}
    for spec in PC_TOOLS:
        if spec["name"] in existing:
            continue
        TOOLS.append(Tool(spec["name"], spec["description"],
                          spec["parameters"], spec["handler"]))


_register_pc_tools()


def tool_schemas() -> List[Dict[str, Any]]:
    return [t.schema() for t in TOOLS]


def execute(name: str, args: Dict[str, Any]) -> str:
    """Run a tool by name; never raises - returns an error string instead."""
    for t in TOOLS:
        if t.name == name:
            try:
                result = t.handler(args or {})
                if isinstance(result, (dict, list)):
                    result = json.dumps(result, ensure_ascii=False, indent=2)
                return _clip(str(result))
            except Exception as e:
                return f"ERROR in {name}: {type(e).__name__}: {e}"
    return f"ERROR: unknown tool '{name}'"
