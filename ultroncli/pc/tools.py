"""PC automation tools exposed to the AI agent (Parts 4-11).

Every tool goes through PermissionManager before execution and is
recorded in ActionHistory. Level-2 actions need confirm=true (the agent
must ask the user first). Emergency stop freezes pc_* tools instantly.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from ultroncli.pc.controller import get_controller
from ultroncli.pc.permissions import get_permissions


def _s(desc: str) -> Dict[str, str]:
    return {"type": "string", "description": desc}


def _b(desc: str) -> Dict[str, str]:
    return {"type": "boolean", "description": desc}


def _i(desc: str) -> Dict[str, str]:
    return {"type": "integer", "description": desc}


def _obj(props, required) -> Dict[str, Any]:
    return {"type": "object", "properties": props, "required": required}


def _fmt(result: Any) -> str:
    if isinstance(result, (dict, list)):
        return json.dumps(result, ensure_ascii=False, indent=2)
    return str(result)


def _run(action: str, handler, args: Dict[str, Any]) -> str:
    """Permission gate + history + formatting for every PC tool."""
    perms = get_permissions()
    confirm = bool(args.get("confirm", False))
    decision = perms.check(action, confirmed=confirm, args=args)
    if decision.verdict == "deny":
        perms.record(action, "deny", decision.reason)
        return f"ERROR: {decision.reason}"
    if decision.verdict == "need_approval":
        perms.record(action, "need_approval", decision.reason)
        return ("APPROVAL_REQUIRED: " + decision.reason +
                " | Ask the user for permission, then call this tool again "
                "with confirm=true.")
    import time
    t0 = time.time()
    try:
        result = handler()
    except Exception as e:
        from ultroncli.pc import PlatformError
        msg = str(e)
        if isinstance(e, PlatformError):
            msg = f"Platform limitation: {msg}"
        perms.record(action, "allow" if decision.level < 2 else "approved",
                     f"error: {msg}")
        return f"ERROR: {msg}"
    dur = int((time.time() - t0) * 1000)
    text = _fmt(result)
    ok = not (isinstance(result, dict) and result.get("ok") is False)
    perms.record(action, "allow" if decision.level < 2 else "approved",
                 text[:200])
    from ultroncli.pc.history import ActionHistory
    ActionHistory().record(action, {k: v for k, v in args.items()
                                    if k != "confirm"},
                           "approved" if confirm else decision.verdict,
                           text[:300], ok, duration_ms=dur)
    return text


# --------------------------------------------------------------- handlers
def _h_mouse(args):
    pc = get_controller()
    mk = pc.mouse_keyboard
    op = args.get("op", "click")
    if op == "move":
        return mk.move(int(args["x"]), int(args["y"]),
                       float(args.get("duration", 0.1)))
    if op == "click":
        return mk.click(args.get("x"), args.get("y"),
                        args.get("button", "left"),
                        int(args.get("clicks", 1)))
    if op == "right_click":
        return mk.right_click(args.get("x"), args.get("y"))
    if op == "double_click":
        return mk.double_click(args.get("x"), args.get("y"))
    if op == "scroll":
        return mk.scroll(int(args.get("amount", -3)), args.get("x"),
                         args.get("y"))
    if op == "drag":
        return mk.drag(int(args["x1"]), int(args["y1"]),
                       int(args["x2"]), int(args["y2"]),
                       args.get("button", "left"))
    if op == "position":
        return mk.position()
    return {"ok": False, "error": f"unknown mouse op '{op}'"}


def _h_keys(args):
    pc = get_controller()
    mk = pc.mouse_keyboard
    if args.get("text") is not None:
        return mk.type_text(str(args["text"]))
    if args.get("combo"):
        keys = [k.strip() for k in str(args["combo"]).split("+")]
        return mk.hotkey(*keys)
    if args.get("key"):
        return mk.press(str(args["key"]))
    return {"ok": False, "error": "provide text, combo or key"}


def _h_clipboard(args):
    pc = get_controller()
    if args.get("op", "read") == "write":
        return pc.mouse_keyboard.write_clipboard(str(args.get("text", "")))
    return pc.mouse_keyboard.read_clipboard()


def _h_screenshot(args):
    pc = get_controller()
    region = args.get("region")
    if isinstance(region, str):
        region = [int(x) for x in region.replace(",", " ").split()]
    return pc.vision.capture(region=region, tag=str(args.get("tag", "shot")))


def _h_window(args):
    pc = get_controller()
    op = args.get("op", "list")
    w = pc.windows
    if op == "list":
        return w.list_windows(str(args.get("title", "")))
    title = str(args.get("title", ""))
    if not title:
        return {"ok": False, "error": "title required for this op"}
    if op == "focus":
        return w.focus(title)
    if op == "minimize":
        return w.minimize(title)
    if op == "maximize":
        return w.maximize(title)
    if op == "restore":
        return w.restore(title)
    if op == "rect":
        return w.rect(title)
    if op == "close":
        return w.close(title, confirm=bool(args.get("confirm")))
    return {"ok": False, "error": f"unknown window op '{op}'"}


def _h_app(args):
    pc = get_controller()
    op = args.get("op", "list")
    if op == "open":
        return pc.apps.open(str(args.get("name", "")), str(args.get("args", "")))
    if op == "list":
        return pc.apps.list_running(str(args.get("name", "")))
    if op == "close":
        return pc.apps.close(str(args.get("name", "")),
                             force=bool(args.get("force")),
                             confirm=bool(args.get("confirm")))
    if op == "uninstall":
        return pc.apps.uninstall(str(args.get("name", "")),
                                 confirm=bool(args.get("confirm")))
    if op == "install":
        from ultroncli.modules.installer import install
        return install(str(args.get("name", "")),
                       confirm=bool(args.get("confirm")))
    if op == "errors":
        return pc.apps.detect_errors(str(args.get("name", "")))
    if op == "available":
        return pc.apps.available()
    return {"ok": False, "error": f"unknown app op '{op}'"}


def _h_file(args):
    pc = get_controller()
    f = pc.files
    op = args.get("op", "read")
    if op == "create":
        return f.create_file(str(args.get("path", "")),
                             str(args.get("content", "")),
                             overwrite=bool(args.get("overwrite")))
    if op == "read":
        return f.read_file(str(args.get("path", "")))
    if op == "edit":
        return f.edit_file(str(args.get("path", "")),
                           str(args.get("old", "")), str(args.get("new", "")),
                           append=str(args.get("append", "")))
    if op == "rename":
        return f.rename(str(args.get("path", "")), str(args.get("new_name", "")),
                        confirm=bool(args.get("confirm")))
    if op == "move":
        return f.move(str(args.get("path", "")), str(args.get("dest", "")),
                      confirm=bool(args.get("confirm")))
    if op == "copy":
        return f.copy(str(args.get("path", "")), str(args.get("dest", "")))
    if op == "delete":
        return f.delete(str(args.get("path", "")),
                        confirm=bool(args.get("confirm")),
                        recursive=bool(args.get("recursive")))
    if op == "search":
        return f.search(str(args.get("query", "")),
                        str(args.get("root", "")),
                        str(args.get("kind", "name")))
    if op == "mkdir":
        return f.mkdir(str(args.get("path", "")))
    if op == "zip":
        paths = args.get("paths") or ([args["path"]] if args.get("path") else [])
        if isinstance(paths, str):
            paths = [paths]
        return f.zip_paths(list(paths), str(args.get("out", "archive.zip")))
    if op == "unzip":
        return f.unzip(str(args.get("path", "")), str(args.get("dest", "")))
    if op == "meta":
        return f.metadata(str(args.get("path", "")))
    if op == "organize":
        return f.organize(str(args.get("path", "")),
                          confirm=bool(args.get("confirm")))
    return {"ok": False, "error": f"unknown file op '{op}'"}


def _h_powershell(args):
    pc = get_controller()
    elevated = bool(args.get("elevated"))
    result = pc.powershell.run(
        str(args.get("command", "")),
        elevated=elevated, confirm=bool(args.get("confirm")))
    if elevated and result.get("ok") is False and not result.get(
            "needs_approval"):
        return result
    return result


def _h_system(args):
    pc = get_controller()
    view = args.get("view", "report")
    mon = pc.monitor
    if view == "report":
        return {"ok": True, "markdown": mon.report()}
    if view == "diagnose":
        return mon.diagnose()
    if view == "cpu":
        return {"ok": True, "cpu_percent": mon.cpu_percent()}
    if view == "memory":
        return mon.memory()
    if view == "disks":
        return {"ok": True, "disks": mon.disks()}
    if view == "processes":
        return {"ok": True, "processes": mon.processes()}
    if view == "network":
        return mon.network()
    if view == "version":
        return mon.windows_version()
    if view == "hardware":
        return mon.hardware()
    if view == "software":
        return {"ok": True, "apps": mon.installed_software(
            str(args.get("filter", "")))}
    if view == "startup":
        return {"ok": True, "startup": mon.startup()}
    if view == "services":
        return {"ok": True, "services": mon.services(str(args.get("filter", "")))}
    if view == "logs":
        return mon.event_logs(int(args.get("limit", 20)),
                              str(args.get("level", "error")))
    if view == "service_manage":
        return mon.manage_service(str(args.get("service", "")),
                                  str(args.get("service_action", "start")),
                                  confirm=bool(args.get("confirm")))
    return {"ok": False, "error": f"unknown view '{view}'"}


def _h_vision(args):
    pc = get_controller()
    op = args.get("op", "describe")
    if op == "read_text":
        return pc.vision.read_text(args.get("path"),
                                   _region(args))
    if op == "find":
        return pc.vision.find_on_screen(str(args.get("template", "")),
                                        _region(args))
    if op == "verify_changed":
        return pc.vision.verify_changed(str(args.get("before", "")),
                                        str(args.get("after", "")))
    return pc.vision.describe(
        str(args.get("query", "Describe this screen. List visible windows, "
                              "buttons, menus and text fields.")),
        path=args.get("path"), region=_region(args),
        provider=str(args.get("provider", "")))


def _region(args) -> Optional[List[int]]:
    r = args.get("region")
    if isinstance(r, str):
        return [int(x) for x in r.replace(",", " ").split()]
    if isinstance(r, list) and len(r) == 4:
        return [int(x) for x in r]
    return None


def _h_task_plan(args):
    pc = get_controller()
    plan = pc.planner.create(str(args.get("instruction", "")),
                             provider=str(args.get("provider", "")))
    return {"ok": True, "task_id": plan.id, "goal": plan.goal,
            "plan": plan.progress(),
            "message": f"Plan {plan.id} created with "
                       f"{len(plan.steps)} steps. Call task_run with "
                       f"task_id='{plan.id}' to execute."}


def _h_task_run(args):
    pc = get_controller()
    task_id = str(args.get("task_id", ""))
    plan = pc.planner.load(task_id)
    if not plan:
        return {"ok": False, "error": f"plan not found: {task_id}"}
    # risk check: plans with level-2 steps need confirm or per-step approval
    executor = pc.executor()
    auto = bool(args.get("confirm")) or \
        bool(args.get("auto_approve"))
    return executor.run(plan_id=plan.id, auto_approve=auto,
                        approval_timeout=float(args.get("approval_timeout",
                                                        300)))


def _h_task_status(args):
    pc = get_controller()
    task_id = str(args.get("task_id", ""))
    if task_id:
        plan = pc.planner.load(task_id)
        if not plan:
            return {"ok": False, "error": f"plan not found: {task_id}"}
        return {"ok": True, "progress": plan.progress(),
                "status": plan.status}
    return {"ok": True, "tasks": pc.planner.list()}


def _h_task_history(args):
    from ultroncli.pc.history import ActionHistory
    h = ActionHistory()
    if str(args.get("view", "actions")) == "stats":
        return {"ok": True, "stats": h.stats()}
    return {"ok": True, "actions": h.tail(int(args.get("limit", 20)))}


def _h_pc_status(args):
    pc = get_controller()
    return pc.status()


def _h_pc_control(args):
    """Emergency stop / resume / config toggles."""
    pc = get_controller()
    op = args.get("op", "status")
    if op == "emergency_stop":
        pc.set_emergency(True)
        return {"ok": True, "emergency_stop": True,
                "message": "EMERGENCY STOP engaged - all pc_* and task_run "
                           "actions are frozen. Clear it in PC Control "
                           "settings."}
    if op == "clear_stop":
        pc.set_emergency(False)
        return {"ok": True, "emergency_stop": False,
                "message": "Emergency stop cleared."}
    if op == "enable":
        from ultroncli.config import get_config, save_config
        cfg = get_config()
        cfg.setdefault("pc", {})["enabled"] = bool(args.get("enabled", True))
        save_config(cfg)
        return {"ok": True, "enabled": cfg["pc"]["enabled"]}
    return {"ok": True, "status": pc.status()}


def _action_name(tool: str, args: Dict[str, Any]) -> str:
    """Map a tool call to its permission action name (LEVELS keys)."""
    op = str(args.get("op", "") or "")
    view = str(args.get("view", "") or "")
    if tool == "pc_file":
        return f"pc_file_{op}" if op else "pc_file_read"
    if tool == "pc_app":
        return f"pc_app_{op}" if op else "pc_app_list"
    if tool == "pc_window":
        return "pc_window_close" if op == "close" else "pc_window"
    if tool == "pc_powershell":
        return ("pc_powershell_elevated" if args.get("elevated")
                else "pc_powershell")
    if tool == "pc_system":
        if view == "service_manage":
            return "pc_service_manage"
        if view == "startup_manage":
            return "pc_startup_manage"
        return "pc_system"
    if tool == "pc_clipboard":
        return f"pc_clipboard_{op}" if op in ("read", "write") \
            else "pc_clipboard_read"
    return tool


def resolve_tool(action: str, args: Dict[str, Any]) -> tuple:
    """Map a permission action name back to (tool_name, tool_args)."""
    a = dict(args)
    if action.startswith("pc_file_"):
        op = action[len("pc_file_"):]
        if op == "meta":
            op = "meta"
        return "pc_file", {**a, "op": op}
    if action.startswith("pc_app_"):
        return "pc_app", {**a, "op": action[len("pc_app_"):]}
    if action == "pc_window_close":
        return "pc_window", {**a, "op": "close"}
    if action == "pc_powershell_elevated":
        return "pc_powershell", {**a, "elevated": True}
    if action == "pc_service_manage":
        return "pc_system", {**a, "view": "service_manage"}
    if action == "pc_startup_manage":
        return "pc_system", {**a, "view": "startup_manage"}
    return action, a


def _wrap_gate(tool: str, handler):
    """Bind the permission gate + history to one PC tool handler."""
    def gated(args: Dict[str, Any]) -> str:
        return _run(_action_name(tool, args), lambda: handler(args), args)
    return gated


# ------------------------------------------------------------- registry
PC_TOOLS: List[Dict[str, Any]] = [
    {"name": "pc_mouse",
     "description": "Control the mouse: move/click/right-click/double-click/"
                    "scroll/drag at screen coordinates. Windows or PyAutoGUI.",
     "parameters": _obj({
         "op": _s("move | click | right_click | double_click | scroll | "
                  "drag | position"),
         "x": _i("x coordinate"), "y": _i("y coordinate"),
         "x1": _i("drag start x"), "y1": _i("drag start y"),
         "x2": _i("drag end x"), "y2": _i("drag end y"),
         "button": _s("left | right | middle"),
         "clicks": _i("1-5"), "amount": _i("scroll notches (+up/-down)"),
         "duration": _s("move duration seconds"),
     }, ["op"]),
     "handler": _h_mouse},

    {"name": "pc_keys",
     "description": "Keyboard: type text, press a key, or a key combination "
                    "(e.g. ctrl+shift+esc).",
     "parameters": _obj({
         "text": _s("text to type"),
         "key": _s("single key: enter, tab, esc, f5, up, ..."),
         "combo": _s("combination like ctrl+s or alt+tab"),
     }, []),
     "handler": _h_keys},

    {"name": "pc_clipboard",
     "description": "Read or write the system clipboard.",
     "parameters": _obj({"op": _s("read | write"),
                         "text": _s("text to write")}, []),
     "handler": _h_clipboard},

    {"name": "pc_screenshot",
     "description": "Capture the desktop (or a region) to a PNG in "
                    "UData/browser/. Returns the file path.",
     "parameters": _obj({
         "region": _s("optional 'x,y,w,h' region"),
         "tag": _s("label for the file")}, []),
     "handler": _h_screenshot},

    {"name": "pc_window",
     "description": "Window management: list/focus/minimize/maximize/"
                    "restore/rect/close by title (substring match).",
     "parameters": _obj({
         "op": _s("list | focus | minimize | maximize | restore | rect | close"),
         "title": _s("window title substring"),
         "confirm": _b("user approved closing")},
         ["op"]),
     "handler": _h_window},

    {"name": "pc_app",
     "description": "Application management: open/close/list/install/"
                    "uninstall/errors/available. Close & uninstall need "
                    "confirm=true after asking the user.",
     "parameters": _obj({
         "op": _s("open | close | list | install | uninstall | errors | available"),
         "name": _s("app name, package id or full path"),
         "args": _s("arguments for open"),
         "force": _b("force close"),
         "confirm": _b("user approved this action")},
         ["op"]),
     "handler": _h_app},

    {"name": "pc_file",
     "description": "File & folder management: create/read/edit/rename/"
                    "move/copy/search/delete/mkdir/zip/unzip/meta/organize. "
                    "delete & move need confirm=true after user approval.",
     "parameters": _obj({
         "op": _s("create | read | edit | rename | move | copy | delete | "
                  "search | mkdir | zip | unzip | meta | organize"),
         "path": _s("file/dir path"),
         "content": _s("content for create"),
         "old": _s("exact text to replace (edit)"),
         "new": _s("replacement text (edit)"),
         "append": _s("text to append (edit)"),
         "dest": _s("destination for move/copy/unzip"),
         "new_name": _s("new name for rename"),
         "query": _s("search query"),
         "kind": _s("search kind: name | content | ext"),
         "root": _s("search root directory"),
         "paths": {"type": "array", "items": {"type": "string"},
                   "description": "files for zip"},
         "out": _s("output archive path"),
         "recursive": _b("allow recursive delete"),
         "overwrite": _b("allow overwrite"),
         "confirm": _b("user approved delete/move/organize")},
         ["op", "path"]),
     "handler": _h_file},

    {"name": "pc_powershell",
     "description": "Run a Windows PowerShell command (elevated=true needs "
                    "confirm=true and triggers a real UAC prompt). Commands "
                    "are validated by the safety guard.",
     "parameters": _obj({
         "command": _s("PowerShell command"),
         "elevated": _b("run as administrator (Level 2)"),
         "confirm": _b("user approved elevation")},
         ["command"]),
     "handler": _h_powershell},

    {"name": "pc_system",
     "description": "Deep system management: cpu/memory/disks/processes/"
                    "network/version/hardware/software/startup/services/"
                    "logs/diagnose/report/service_manage.",
     "parameters": _obj({
         "view": _s("report | diagnose | cpu | memory | disks | processes | "
                    "network | version | hardware | software | startup | "
                    "services | logs | service_manage"),
         "filter": _s("filter for software/services"),
         "limit": _i("max rows"),
         "level": _s("log level: error | warning | critical"),
         "service": _s("service name for service_manage"),
         "service_action": _s("start | stop | restart"),
         "confirm": _b("user approved service change")},
         []),
     "handler": _h_system},

    {"name": "pc_vision",
     "description": "Screen understanding: describe the screen with a vision "
                    "model (Gemini), read screen text with local OCR, find an "
                    "image template on screen, or verify the screen changed "
                    "after an action.",
     "parameters": _obj({
         "op": _s("describe | read_text | find | verify_changed"),
         "query": _s("what to look for"),
         "path": _s("existing image path (skip capture)"),
         "template": _s("template image path for find"),
         "before": _s("before screenshot for verify_changed"),
         "after": _s("after screenshot for verify_changed"),
         "region": _s("optional 'x,y,w,h'"),
         "provider": _s("vision provider override")},
         []),
     "handler": _h_vision},

    {"name": "task_plan",
     "description": "Create an autonomous multi-step execution plan for a "
                    "complex instruction (open app, create project, install "
                    "deps, run it...). Returns task_id.",
     "parameters": _obj({
         "instruction": _s("the full user instruction"),
         "provider": _s("planning provider override")}, ["instruction"]),
     "handler": _h_task_plan},

    {"name": "task_run",
     "description": "Execute a plan created by task_plan: runs steps in "
                    "dependency order, verifies each, pauses for approval on "
                    "level-2 steps, retries and reports real outcomes.",
     "parameters": _obj({
         "task_id": _s("plan id from task_plan"),
         "confirm": _b("auto-approve level-2 steps (only with user consent)"),
         "auto_approve": _b("alias of confirm"),
         "approval_timeout": _i("seconds to wait for approvals (default 300)")},
         ["task_id"]),
     "handler": _h_task_run},

    {"name": "task_status",
     "description": "Progress of one plan (task_id) or list all recent tasks.",
     "parameters": _obj({"task_id": _s("plan id (optional)")}, []),
     "handler": _h_task_status},

    {"name": "task_history",
     "description": "Action history: recent executed actions or statistics.",
     "parameters": _obj({"view": _s("actions | stats"),
                         "limit": _i("rows")}, []),
     "handler": _h_task_history},

    {"name": "pc_status",
     "description": "Full PC automation status: capabilities, permission "
                    "levels, pending approvals, emergency stop, history.",
     "parameters": _obj({}, []),
     "handler": _h_pc_status},

    {"name": "pc_control",
     "description": "Emergency controls: emergency_stop, clear_stop, enable "
                    "(toggle PC automation). Use emergency_stop immediately "
                    "if something goes wrong.",
     "parameters": _obj({"op": _s("status | emergency_stop | clear_stop | enable"),
                         "enabled": _b("for enable op")}, ["op"]),
     "handler": _h_pc_control},
]

# every PC tool passes the permission gate + action history
for _spec in PC_TOOLS:
    _spec["handler"] = _wrap_gate(_spec["name"], _spec["handler"])
