"""UltronCLI command line.

  ultroncli                 start the chat UI (default)
  ultroncli chat            same as above
  ultroncli run "task"      headless: do a task end-to-end, print the result
  ultroncli doctor          diagnose + optional junk clean
  ultroncli skills list     show learned skills
  ultroncli config list     show settings (keys masked)
  ultroncli build --arch ...  build Windows executables
                              (x64/x86/arm64/x32)
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional


def _print_event(ev: Dict[str, Any]) -> None:
    t = ev.get("type")
    if t == "delta":
        sys.stdout.write(ev.get("text", ""))
        sys.stdout.flush()
    elif t == "tool":
        args = ", ".join(f"{k}={str(v)[:60]}" for k, v in (ev.get("args") or {}).items())
        print(f"\n  [tool] {ev.get('name')}({args})")
    elif t == "tool_result":
        flag = "ok" if ev.get("ok") else "ERR"
        preview = (ev.get("preview") or "").replace("\n", " ")[:160]
        print(f"    -> {flag}: {preview}")
    elif t == "nudge":
        print("\n  [learning] nudging to persist knowledge...")
    elif t == "error":
        print(f"\n  [error] {ev.get('message')}", file=sys.stderr)
    elif t == "done":
        learn = ev.get("learning") or {}
        if learn.get("skills") or learn.get("facts"):
            print("\n  [learned]", ", ".join(learn.get("skills") or []),
                  f"({len(learn.get('facts') or [])} facts persisted)")


def cmd_chat(args: argparse.Namespace) -> int:
    from ultroncli.config import get_config
    from ultroncli.server.httpd import serve_forever
    cfg_open = bool(get_config().get("server", {}).get("open_browser"))
    # packaged exe: double-click should show the UI, not just a console
    auto_open = bool(getattr(sys, "frozen", False))
    open_browser = not args.no_browser and (args.open or cfg_open or auto_open)
    serve_forever(host=args.host, port=args.port,
                  open_browser=open_browser,
                  force_browser=bool(getattr(args, "browser", False)))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from ultroncli.config import ensure_udata, load_config
    from ultroncli.core.agent import Agent
    ensure_udata()
    cfg = load_config()
    if args.provider:
        cfg["provider"] = args.provider
    if args.yes:
        cfg.setdefault("safety", {})["auto_confirm_installs"] = True

    prompt = args.task
    if args.file:
        try:
            with open(args.file, "r", encoding="utf-8", errors="replace") as fh:
                prompt = fh.read() + "\n\n" + prompt
        except Exception as e:
            print(f"warning: could not read {args.file}: {e}", file=sys.stderr)

    agent = Agent(cfg=cfg, provider=args.provider)
    messages: List[Dict[str, Any]] = [{"role": "user", "content": prompt}]
    print(f"UltronCLI run (provider: {agent.provider})\n" + "-" * 60)
    result = agent.run(messages, emit=_print_event, run_key="cli-run")
    print("\n" + "-" * 60)
    if result.get("ok"):
        if not result.get("text"):
            print("(task completed via tools)")
        return 0
    return 1


def cmd_doctor(args: argparse.Namespace) -> int:
    from ultroncli.modules import system_fix
    print(system_fix.diagnose_markdown())
    if args.clean:
        print("\n## Cleaning junk files...")
        r = system_fix.clean_junk(apply=not args.dry_run)
        print(json.dumps(r, indent=2))
    return 0


def cmd_skills(args: argparse.Namespace) -> int:
    from ultroncli.skills.store import SkillStore
    store = SkillStore()
    if args.action == "list":
        skills = store.load_all()
        if not skills:
            print("No skills learned yet.")
            return 0
        for s in skills:
            print(f"  {s.id}\n    {s.name} v{s.version} (uses {s.uses}) - {s.description}")
        stats = store.stats()
        print(f"\n{stats['count']} skills, {stats['total_uses']} total uses")
        return 0
    if args.action == "show":
        sk = store.get(args.id or "")
        if not sk:
            print("skill not found", file=sys.stderr)
            return 1
        print(f"# {sk.name} v{sk.version}\n{sk.description}\n\n{sk.body}")
        return 0
    if args.action == "forget":
        print("deleted" if store.delete(args.id or "") else "skill not found")
        return 0
    return 1


def cmd_config(args: argparse.Namespace) -> int:
    from ultroncli.config import load_config, masked_config, save_config
    if args.action == "list":
        print(json.dumps(masked_config(load_config()), indent=2))
        return 0
    if args.action == "get":
        cfg = load_config()
        cur: Any = cfg
        for part in args.key.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
            if cur is None:
                break
        if isinstance(cur, dict):
            cur = masked_config({args.key.split(".")[0]: cur})[args.key.split(".")[0]]
        print(cur)
        return 0
    if args.action == "set":
        cfg = load_config()
        cur: Any = cfg
        parts = args.key.split(".")
        for part in parts[:-1]:
            cur = cur.setdefault(part, {})
        val: Any = args.value
        if isinstance(val, str):
            low = val.lower()
            if low in ("true", "false"):
                val = low == "true"
            else:
                try:
                    val = int(val) if val.isdigit() else float(val) if \
                        _is_float(val) else val
                except Exception:
                    pass
        cur[parts[-1]] = val
        save_config(cfg)
        print(f"{args.key} = {val}")
        return 0
    return 1


def _is_float(s: str) -> bool:
    try:
        float(s)
        return "." in s
    except Exception:
        return False


def cmd_build(args: argparse.Namespace) -> int:
    """Build Windows executables via scripts/build_windows.py (PyInstaller)."""
    import subprocess
    from pathlib import Path
    from ultroncli.config import repo_root
    script = repo_root() / "scripts" / "build_windows.py"
    if not script.is_file():
        print(f"build script not found: {script}", file=sys.stderr)
        return 1
    cmd = [sys.executable, str(script), "--arch", args.arch]
    if args.onefile is not None:
        cmd.append("--onefile" if args.onefile else "--onedir")
    print("Running:", " ".join(cmd))
    return subprocess.call(cmd, cwd=str(repo_root()))


def cmd_status(args: argparse.Namespace) -> int:
    from ultroncli import __version__
    from ultroncli.config import ensure_udata, load_config, masked_config, udata_root
    from ultroncli.modules.browser import engine_status
    from ultroncli.skills.store import SkillStore
    ensure_udata()
    cfg = load_config()
    st = engine_status()
    print(f"UltronCLI {__version__}")
    print(f"  UData     : {udata_root()}")
    print(f"  Provider  : {cfg.get('provider')}")
    for name, p in cfg.get("providers", {}).items():
        if p.get("api_key"):
            print(f"    {name}: key set (model {p.get('model', '')})")
    print(f"  Skills    : {len(SkillStore().load_all())}")
    print(f"  Browser   : {st['engine']} ({st.get('note', '')[:70]})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ultroncli",
        description="UltronCLI - the AI assistant that lives on your computer.",
    )
    sub = p.add_subparsers(dest="cmd")

    c = sub.add_parser("chat", help="start the chat UI (default)")
    c.add_argument("--host", default=None, help="bind host (default 0.0.0.0)")
    c.add_argument("--port", type=int, default=None, help="port (default 8787)")
    c.add_argument("--open", action="store_true", help="open the UI window")
    c.add_argument("--no-browser", action="store_true",
                   help="don't open any window or tab")
    c.add_argument("--browser", action="store_true",
                   help="open the default web browser instead of an "
                        "app window")
    c.set_defaults(func=cmd_chat)

    r = sub.add_parser("run", help="headless: perform a task end-to-end")
    r.add_argument("task", help="what to do, in plain language")
    r.add_argument("--file", help="prepend a file to the task")
    r.add_argument("--provider", help="override provider")
    r.add_argument("--yes", action="store_true",
                   help="auto-confirm installs (dangerous ops still guarded)")
    r.set_defaults(func=cmd_run)

    d = sub.add_parser("doctor", help="diagnose (and optionally clean) the PC")
    d.add_argument("--clean", action="store_true", help="clean junk after report")
    d.add_argument("--dry-run", action="store_true", help="list only, delete nothing")
    d.set_defaults(func=cmd_doctor)

    s = sub.add_parser("skills", help="manage learned skills")
    s.add_argument("action", choices=["list", "show", "forget"], nargs="?", default="list")
    s.add_argument("id", nargs="?", help="skill id for show/forget")
    s.set_defaults(func=cmd_skills)

    g = sub.add_parser("config", help="get/set configuration")
    g.add_argument("action", choices=["list", "get", "set"], nargs="?", default="list")
    g.add_argument("key", nargs="?", help="dotted key, e.g. agent.max_tokens")
    g.add_argument("value", nargs="?", help="value for set")
    g.set_defaults(func=cmd_config)

    b = sub.add_parser("build", help="build Windows executables (x64/x86/x32)")
    b.add_argument("--arch",
                   choices=["x64", "x86", "arm64", "x32", "all"],
                   default="x64")
    b.add_argument("--onefile", dest="onefile", action="store_true", default=None)
    b.add_argument("--onedir", dest="onefile", action="store_false", default=None)
    b.set_defaults(func=cmd_build)

    st = sub.add_parser("status", help="show environment status")
    st.set_defaults(func=cmd_status)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        # bare `ultroncli` -> chat
        args = parser.parse_args(["chat"])
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
