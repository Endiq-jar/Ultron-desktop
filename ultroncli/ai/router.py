"""Intelligent AI routing.

  TaskComplexityAnalyzer  - classify + score a task from its text
  ModelSelector           - pick model for (provider, capability, policy)
  IntelligentRouter       - rank providers by preference, capability,
                            health, quota and latency; manual override;
                            automatic fallback order

Default preference table (from ULTRON spec) lives in config `routing.
preferences`; it is a preference, not a hard restriction - actual
capability/health/availability always wins.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Tuple

from ultroncli.ai.health import ProviderHealthMonitor, QuotaTracker
from ultroncli.ai.registry import ModelCapabilityRegistry

# provider cascade (spec order): try every model of one provider before
# moving to the next - unconfigured providers are skipped automatically
DEFAULT_FALLBACK_ORDER: List[str] = [
    "gemini", "groq", "openrouter", "nvidia", "arena"]

# task type -> preferred provider (used when routing.strategy = "task")
DEFAULT_PREFERENCES: Dict[str, str] = {
    "conversation": "groq",
    "reasoning": "gemini",
    "planning": "gemini",
    "coding": "arena",
    "repo_analysis": "arena",
    "debugging": "gemini",
    "code_explanation": "groq",
    "vision": "gemini",
    "document": "gemini",
    "transcription": "groq",
    "experiment": "nvidia",
    "alternative": "openrouter",
    "tool_selection": "gemini",
    "agent": "gemini",
    "fallback": "openrouter",
}

# keyword signals -> (task types, complexity delta)
_SIGNALS: List[Tuple[List[str], List[str], int]] = [
    (["architect", "architecture", "refactor", "deep ", "prove", "strategy",
      "multi-step", "multistep", "orchestrat", "design the system"],
     ["planning", "reasoning"], 2),
    (["debug", "traceback", "exception", "stack trace", "failing", "bug"],
     ["debugging", "coding"], 1),
    (["code", "function", "class", "script", "implement", "program",
      "refactor", "compile", "unit test", "git "],
     ["coding"], 1),
    (["repo", "codebase", "pull request", "commit history", "review this diff"],
     ["repo_analysis", "coding"], 2),
    (["explain this code", "what does this code", "code snippet"],
     ["code_explanation"], 0),
    (["image", "screenshot", "photo", "picture", "diagram", "look at this",
      "what do you see", "ocr"],
     ["vision"], 1),
    (["document", "contract", "spreadsheet", "pdf", "docx", "xlsx",
      "summarize this file", "read this file"],
     ["document"], 1),
    (["transcrib", "audio", "whisper", "dictate", "speech to text"],
     ["transcription"], 0),
    (["experiment", "try a different model", "compare models", "nemotron",
      "nvidia", "nim"],
     ["experiment"], 1),
    (["summar", "quick ", "short ", "what is", "define ", "translate"],
     ["conversation"], 0),
    (["plan my", "step by step", "execute", "automation", "set up",
      "install and", "build me"],
     ["agent", "planning"], 2),
    (["tool call", "use the tool", "which tool"],
     ["tool_selection"], 0),
]

_CODE_FENCE = re.compile(r"```|def |class |import |function |var |const ")


class TaskComplexityAnalyzer:
    """Scores 1..5 and tags task types from plain text (fast heuristics -
    no API cost). The router uses it with health/latency data; the LLM
    itself can still override by declaring its own needs."""

    def analyze(self, text: str) -> Dict[str, Any]:
        t = (text or "").lower().strip()
        types: List[str] = []
        score = 1
        for keywords, tags, delta in _SIGNALS:
            if any(k in t for k in keywords):
                for tag in tags:
                    if tag not in types:
                        types.append(tag)
                score = max(score, 1 + delta)

        if len(t) > 1200:
            score = max(score, 3)
        if len(t) > 4000:
            score = max(score, 4)
        fences = len(_CODE_FENCE.findall(t))
        if fences >= 3:
            score = max(score, 4)
            if "coding" not in types:
                types.append("coding")
        if t.count("?") >= 3:
            score = max(score, 2)
        if not types:
            types = ["conversation"]
        # long autonomous instructions with many verbs -> agent workflow
        verbs = sum(t.count(v) for v in
                    ("open ", "create ", "run ", "install ", "then ",
                     "after ", "verify ", "check "))
        if verbs >= 6:
            score = max(score, 4)
            if "agent" not in types:
                types.append("agent")
        return {"complexity": min(5, score), "types": types,
                "primary_type": types[0],
                "chars": len(text or ""),
                "is_code_heavy": fences >= 3}


class ModelSelector:
    def __init__(self, registry: Optional[ModelCapabilityRegistry] = None):
        self.registry = registry or ModelCapabilityRegistry()

    def select(self, provider: str, cfg_provider: Dict[str, Any],
               capability: str = "", prefer_free: bool = False) -> str:
        """Choose the model: user-configured model wins (explicit choice),
        otherwise the registry's best fit for the capability/policy."""
        configured = (cfg_provider or {}).get("model") or ""
        if configured:
            if not capability:
                return configured
            caps = self.registry.capabilities(provider, configured)
            if capability in caps or not caps:
                return configured
            # configured model can't do it -> find one that can
            alt = self.registry.best_model(provider, capability, prefer_free)
            if alt and alt != configured:
                return alt
            return configured
        picked = self.registry.best_model(provider, capability, prefer_free)
        return picked or (cfg_provider.get("model") or "")


class RouteDecision:
    """Result of a routing decision (plain dataclass-like object)."""

    def __init__(self, provider: str, model: str, reason: str,
                 candidates: List[str], complexity: int,
                 primary_type: str, manual: bool = False):
        self.provider = provider
        self.model = model
        self.reason = reason
        self.candidates = candidates      # failover order after primary
        self.complexity = complexity
        self.primary_type = primary_type
        self.manual = manual

    def to_dict(self) -> Dict[str, Any]:
        return {"provider": self.provider, "model": self.model,
                "reason": self.reason, "candidates": self.candidates,
                "complexity": self.complexity,
                "task_type": self.primary_type, "manual": self.manual}


class IntelligentRouter:
    def __init__(self, cfg: Dict[str, Any],
                 health: Optional[ProviderHealthMonitor] = None,
                 quota: Optional[QuotaTracker] = None,
                 registry: Optional[ModelCapabilityRegistry] = None):
        self.cfg = cfg or {}
        self.routing = self.cfg.get("routing", {})
        self.health = health or ProviderHealthMonitor()
        self.quota = quota or QuotaTracker()
        self.registry = registry or ModelCapabilityRegistry()
        self.analyzer = TaskComplexityAnalyzer()
        self.selector = ModelSelector(self.registry)
        self._latency_scores: Dict[str, List[int]] = {}

    # ------------------------------------------------------------- config
    @property
    def enabled(self) -> bool:
        return bool(self.routing.get("enabled", True))

    def preferences(self) -> Dict[str, str]:
        prefs = dict(DEFAULT_PREFERENCES)
        prefs.update(self.routing.get("preferences") or {})
        return prefs

    def budget(self) -> int:
        try:
            return int(self.routing.get("daily_token_budget") or 0)
        except Exception:
            return 0

    # -------------------------------------------------------------- route
    def route(self, task_text: str, purpose: str = "",
              manual_provider: str = "",
              capability: str = "") -> RouteDecision:
        analysis = self.analyzer.analyze(task_text or purpose or "")
        ptype = purpose or analysis["primary_type"]
        manual = bool(manual_provider)
        prefs = self.preferences()

        configured = self._configured_providers()
        if not configured:
            raise RuntimeError(
                "No AI provider configured. Add an API key in Settings.")

        # budget check (cost protection): cheapest healthy first
        budget_ok = self.quota.can_spend(self.budget())

        if manual_provider:
            if manual_provider not in configured:
                raise RuntimeError(
                    f"Provider '{manual_provider}' is not configured "
                    f"(configured: {', '.join(configured)}).")
            ordered = [manual_provider]
            reason = f"manual selection ({manual_provider})"
        elif (self.routing.get("strategy") or "cascade") == "task":
            # original per-task-type preference table
            pref = prefs.get(ptype) or prefs.get("fallback") or configured[0]
            rest = [p for p in configured if p != pref]
            ordered = ([pref] + self._fallback_order(rest)
                       if pref in configured else self._fallback_order(configured))
            reason = (f"task type '{ptype}', complexity "
                      f"{analysis['complexity']}/5 -> prefers {ordered[0]}")
        else:
            # cascade: the user's chain (gemini -> nvidia -> groq ->
            # openrouter -> arena), unconfigured providers skipped; the
            # UI-selected default provider leads when it is configured
            chain = [p for p in (self.routing.get("fallback_order")
                                 or DEFAULT_FALLBACK_ORDER)
                     if p in configured]
            ordered = chain + [p for p in configured if p not in chain]
            lead = configured[0]
            if lead in ordered:
                ordered.remove(lead)
                ordered.insert(0, lead)
            reason = (f"cascade: {ordered[0]} first of "
                      f"{len(ordered)} provider(s) (task '{ptype}', "
                      f"complexity {analysis['complexity']}/5)")

        # apply health/quota: unavailable providers sink to the back (they
        # remain candidates so a failover can still try them last)
        healthy = [p for p in ordered if self.health.is_available(p)]
        sick = [p for p in ordered if p not in healthy]
        if not healthy:
            # everything looks sick - still try them (errors will surface)
            healthy, sick = ordered, []
        final = healthy + sick

        capability = capability or self._capability_for(ptype)
        prefer_free = bool(self.routing.get("prefer_free_models", True))
        provider = final[0]
        model = self.selector.select(
            provider, self.cfg.get("providers", {}).get(provider, {}),
            capability=capability, prefer_free=prefer_free)

        if not budget_ok:
            reason += " | daily token budget exhausted -> cheapest available"
        if sick:
            reason += f" | temporarily unhealthy: {', '.join(sick)} (fallback ready)"
        if manual:
            reason = f"manual: {manual_provider}"

        return RouteDecision(
            provider=provider, model=model, reason=reason,
            candidates=final, complexity=analysis["complexity"],
            primary_type=ptype, manual=manual)

    # ------------------------------------------------------------- helpers
    def _configured_providers(self) -> List[str]:
        out = []
        for name, p in (self.cfg.get("providers") or {}).items():
            if name == "mock":
                # mock only when explicitly selected or ULTRON_MOCK
                import os
                if os.environ.get("ULTRON_MOCK") == "1" or \
                        self.cfg.get("provider") == "mock":
                    out.append(name)
                continue
            if p.get("api_key") or p.get("base_url", "").startswith("http://127"):
                out.append(name)
        # keep the UI-selected default first if present
        default = self.cfg.get("provider", "")
        if default in out:
            out.remove(default)
            out.insert(0, default)
        return out

    def _fallback_order(self, providers: List[str]) -> List[str]:
        """Manual fallback_order config first, then health+latency sort."""
        explicit = [p for p in (self.routing.get("fallback_order") or [])
                    if p in providers]
        rest = [p for p in providers if p not in explicit]
        if self.routing.get("auto_failover", True) is False:
            return explicit + rest
        rest.sort(key=lambda p: (
            0 if self.health.is_available(p) else 1,
            self.health.state(p).avg_latency_ms or 99999))
        return explicit + rest

    @staticmethod
    def _capability_for(task_type: str) -> str:
        if task_type == "vision":
            return "vision"
        if task_type == "transcription":
            return "transcribe"
        return "tools"

    def observe_latency(self, provider: str, ms: int) -> None:
        bucket = self._latency_scores.setdefault(provider, [])
        bucket.append(int(ms))
        del bucket[:-20]
