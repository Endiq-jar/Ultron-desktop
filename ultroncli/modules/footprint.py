"""Delete your digital footprint - scan and remove personal data from data
brokers, people-search sites and old accounts.

IMPORTANT - safety model:
  * We only scan for data belonging to the user (their own name/email).
  * Scanning and reporting are read-only.
  * Removal requests are PREPARED (URLs + filled-in email templates); they
    are only sent/submitted when the user explicitly confirms. Auto-submission
    goes through the browser tool so every form fill is visible.
  * Status tracking lives in UData/footprint/tracker.json.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
from typing import Any, Dict, List, Optional

from ultroncli.config import get_config, now_stamp, udata_path

# Curated list of people-search / data-broker sites with removal portals.
BROKERS: List[Dict[str, str]] = [
    {"name": "Whitepages", "domain": "whitepages.com",
     "removal": "https://www.whitepages.com/suppression-requests",
     "search": "https://www.whitepages.com/name/{q}"},
    {"name": "Spokeo", "domain": "spokeo.com",
     "removal": "https://www.spokeo.com/optout",
     "search": "https://www.spokeo.com/search?q={q}"},
    {"name": "BeenVerified", "domain": "beenverified.com",
     "removal": "https://www.beenverified.com/app/optout/search",
     "search": "https://www.beenverified.com/search/results?query={q}"},
    {"name": "Intelius", "domain": "intelius.com",
     "removal": "https://www.intelius.com/opt-out",
     "search": "https://www.intelius.com/search?firstName=&lastName=&q={q}"},
    {"name": "Radaris", "domain": "radaris.com",
     "removal": "https://radaris.com/control/privacy",
     "search": "https://radaris.com/search?query={q}"},
    {"name": "TruePeopleSearch", "domain": "truepeoplesearch.com",
     "removal": "https://www.truepeoplesearch.com/removal",
     "search": "https://www.truepeoplesearch.com/search?name={q}"},
    {"name": "FastPeopleSearch", "domain": "fastpeoplesearch.com",
     "removal": "https://www.fastpeoplesearch.com/removal",
     "search": "https://www.fastpeoplesearch.com/search?name={q}"},
    {"name": "MyLife", "domain": "mylife.com",
     "removal": "https://www.mylife.com/ccpa/index.pubview",
     "search": "https://www.mylife.com/search/index.pubview?search={q}"},
    {"name": "PeopleFinders", "domain": "peoplefinders.com",
     "removal": "https://www.peoplefinders.com/opt-out",
     "search": "https://www.peoplefinders.com/search?fn=&ln={q}"},
    {"name": "Instant Checkmate", "domain": "instantcheckmate.com",
     "removal": "https://www.instantcheckmate.com/optout/",
     "search": ""},
    {"name": "UsSearch", "domain": "ussearch.com",
     "removal": "https://www.ussearch.com/opt-out/",
     "search": ""},
    {"name": "PeopleSmart", "domain": "peoplesmart.com",
     "removal": "https://www.peoplesmart.com/optout",
     "search": ""},
    {"name": "SearchPeopleFree", "domain": "searchpeoplefree.com",
     "removal": "https://www.searchpeoplefree.com/opt-out",
     "search": "https://www.searchpeoplefree.com/search?name={q}"},
    {"name": "PublicDataUSA", "domain": "publicdatausa.com",
     "removal": "https://www.publicdatausa.com/removal",
     "search": ""},
    {"name": "LinkedIn (old public profile)", "domain": "linkedin.com",
     "removal": "https://www.linkedin.com/psettings/public-profile",
     "search": "https://www.google.com/search?q={q}+site%3Alinkedin.com"},
]

GENERIC_TEMPLATE = """\
Subject: Request to delete my personal information (CCPA / GDPR)

To the Privacy Team at {domain},

I am exercising my right to deletion / opt-out under applicable privacy law
(CCPA/CPRA and GDPR where applicable).

Please remove all records associated with me from your site and from any
downstream partners/syndicators:

  Name: {name}
  Email: {email}
  Additional identifiers (if any): {extra}

Please confirm removal in writing and stop selling/sharing my data.

Thank you,
{sender}
"""


def _tracker_path():
    return udata_path("footprint", "tracker.json")


def _load_tracker() -> Dict[str, Any]:
    p = _tracker_path()
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"entries": {}}


def _save_tracker(t: Dict[str, Any]) -> None:
    p = _tracker_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(t, indent=2, ensure_ascii=False), encoding="utf-8")


def scan(identifiers: Dict[str, str]) -> Dict[str, Any]:
    """Scan brokers / people-search sites for the user's own data.

    identifiers: {"name": "...", "email": "..."} (email optional)
    Read-only: produces a report + removal plan in UData/footprint/.
    """
    name = (identifiers.get("name") or "").strip()
    email = (identifiers.get("email") or "").strip()
    if not name:
        return {"ok": False, "error": "Need at least a name to scan for."}
    q = urllib.parse.quote_plus(name)

    from ultroncli.modules import research  # local import (shared HTTP helpers)

    hits: List[Dict[str, Any]] = []
    checked: List[Dict[str, Any]] = []

    for b in BROKERS:
        entry: Dict[str, Any] = {"broker": b["name"], "domain": b["domain"],
                                 "removal_url": b["removal"], "status": "not_found"}
        # 1) direct site search if available
        if b.get("search"):
            try:
                url = b["search"].format(q=q)
                page = research._fetch(url, timeout=12)
                found = name.lower() in page.lower()
                if found:
                    entry["status"] = "found"
                    entry["evidence_url"] = url
            except Exception as e:
                entry["status"] = "error"
                entry["error"] = str(e)[:120]
        # 2) web search restricted to the broker domain
        if entry["status"] != "found":
            try:
                results = research.search(f'"{name}" site:{b["domain"]}', limit=3)
                if results:
                    entry["status"] = "found"
                    entry["evidence_url"] = results[0].get("url", "")
                    entry["snippet"] = results[0].get("snippet", "")[:300]
                    hits.append(entry["broker"])
            except Exception:
                pass
        checked.append(entry)

    found_entries = [e for e in checked if e["status"] == "found"]
    removal_plan = [
        {
            "broker": e["broker"],
            "removal_url": e["removal_url"],
            "status": e["status"],
            "email_template": GENERIC_TEMPLATE.format(
                domain=e["domain"], name=name, email=email or "(your email)",
                extra="(phone / address if listed)", sender=name),
        }
        for e in found_entries
    ]

    stamp = now_stamp()
    report_path = udata_path("footprint", f"report-{stamp}.md")
    lines = [
        f"# Digital footprint scan - {name}",
        "",
        f"_Generated {time.strftime('%Y-%m-%d %H:%M')}_",
        "",
        f"Checked **{len(checked)}** broker/people-search sites, "
        f"found **{len(found_entries)}** listing(s).",
        "",
        "| Site | Status | Removal portal |",
        "|------|--------|----------------|",
    ]
    for e in checked:
        lines.append(f"| {e['broker']} | {e['status']} | {e['removal_url']} |")
    if found_entries:
        lines += ["", "## Found listings", ""]
        for e in found_entries:
            lines.append(f"- **{e['broker']}**: {e.get('evidence_url', '')}")
            if e.get("snippet"):
                lines.append(f"  - {e['snippet']}")
    lines += ["", "## Next step",
              "Confirm removals one by one (I will open each portal with the",
              "browser tool and fill the forms when you say go).",
              ""]
    report_path.write_text("\n".join(lines), encoding="utf-8")

    tracker = _load_tracker()
    for e in found_entries:
        tracker["entries"].setdefault(f"{e['domain']}|{name.lower()}", {
            "broker": e["broker"], "domain": e["domain"],
            "removal_url": e["removal_url"], "name": name,
            "status": "pending", "updated": stamp,
        })
    _save_tracker(tracker)

    return {
        "ok": True,
        "checked": len(checked),
        "found": len(found_entries),
        "found_brokers": [e["broker"] for e in found_entries],
        "removal_plan": removal_plan,
        "report": str(report_path),
        "message": (f"Scan complete: {len(found_entries)}/{len(checked)} sites "
                    f"list your data. Report: {report_path}. Removal plan with "
                    "pre-filled templates is ready - confirm to start removing."),
    }


def removal_templates(identifiers: Dict[str, str]) -> Dict[str, Any]:
    """Generate opt-out email templates for every broker (no network)."""
    name = (identifiers.get("name") or "").strip() or "(your name)"
    email = (identifiers.get("email") or "").strip() or "(your email)"
    templates = [
        {"broker": b["name"], "removal_url": b["removal"],
         "email": GENERIC_TEMPLATE.format(domain=b["domain"], name=name,
                                          email=email, extra="(if any)",
                                          sender=name)}
        for b in BROKERS
    ]
    path = udata_path("footprint", f"templates-{now_stamp()}.md")
    body = "\n\n---\n\n".join(
        f"## {t['broker']}\nPortal: {t['removal_url']}\n\n{t['email']}"
        for t in templates)
    path.write_text(body, encoding="utf-8")
    return {"ok": True, "count": len(templates), "path": str(path),
            "templates": templates,
            "message": f"{len(templates)} removal templates written to {path}"}


def update_status(domain: str, name: str, status: str) -> Dict[str, Any]:
    """Track removal progress: pending -> submitted -> removed."""
    tracker = _load_tracker()
    key = f"{domain}|{name.lower()}"
    entry = tracker["entries"].get(key)
    if not entry:
        return {"ok": False, "error": f"No tracked listing for {domain}."}
    entry["status"] = status
    entry["updated"] = now_stamp()
    _save_tracker(tracker)
    return {"ok": True, "entry": entry, "message": f"{domain}: {status}"}


def status_summary() -> Dict[str, Any]:
    tracker = _load_tracker()
    entries = list(tracker["entries"].values())
    counts: Dict[str, int] = {}
    for e in entries:
        counts[e.get("status", "?")] = counts.get(e.get("status", "?"), 0) + 1
    return {"total": len(entries), "counts": counts, "entries": entries}
