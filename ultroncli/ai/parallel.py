"""ParallelAIEngine - ask several providers the same question, compare,
and produce the strongest supported answer. Optional + quota-aware: never
spends when the daily budget is gone, never uses more than the configured
candidate set, skips unhealthy providers.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional

from ultroncli.ai.base import ProviderError
from ultroncli.ai.health import ProviderHealthMonitor, QuotaTracker
from ultroncli.ai.validator import AnswerComparator


class ParallelAIEngine:
    def __init__(self, manager: Any, health: ProviderHealthMonitor,
                 quota: QuotaTracker, comparator: Optional[AnswerComparator] = None):
        self.manager = manager
        self.health = health
        self.quota = quota
        self.comparator = comparator or AnswerComparator()

    def compare(self, messages: List[Dict[str, Any]],
                providers: List[str],
                budget: int = 0,
                capability: str = "tools",
                max_tokens: int = 2048,
                temperature: float = 0.3,
                timeout: float = 90.0,
                synthesize: bool = True) -> Dict[str, Any]:
        """Run the same messages on N providers concurrently.

        Returns {answers, ranking, best, synthesis?, used_providers}.
        """
        if not self.quota.can_spend(budget, estimate=3000):
            return {"ok": False, "error": "Daily token budget exhausted - "
                                          "parallel execution disabled.",
                    "answers": []}
        healthy = [p for p in dict.fromkeys(providers) if p]
        healthy = [p for p in healthy if self.health.is_available(p)]
        if not healthy:
            return {"ok": False,
                    "error": "No healthy providers available for parallel "
                             "execution.", "answers": []}
        if len(healthy) == 1:
            healthy = healthy * 1  # still run, single answer

        answers: List[Dict[str, Any]] = []
        t0 = time.time()

        def run(p: str) -> Dict[str, Any]:
            tp = time.time()
            try:
                r = self.manager.complete_one(
                    messages, p, capability=capability,
                    max_tokens=max_tokens, temperature=temperature,
                    timeout=timeout)
                self.health.record_ok(p, int((time.time() - tp) * 1000),
                                      r.usage.to_dict())
                return {"provider": p, "model": r.model, "text": r.text,
                        "latency_ms": r.latency_ms,
                        "usage": r.usage.to_dict(), "error": ""}
            except ProviderError as e:
                self.health.record_error(p, str(e), e.status)
                return {"provider": p, "model": "", "text": "",
                        "latency_ms": int((time.time() - tp) * 1000),
                        "usage": {}, "error": str(e)}

        with ThreadPoolExecutor(max_workers=len(healthy)) as pool:
            futures = {pool.submit(run, p): p for p in healthy}
            for fut in as_completed(futures, timeout=timeout + 30):
                try:
                    answers.append(fut.result())
                except Exception as e:
                    answers.append({"provider": futures[fut], "model": "",
                                    "text": "", "latency_ms": 0, "usage": {},
                                    "error": str(e)})

        verdict = self.comparator.compare(answers)
        result = {
            "ok": True,
            "answers": answers,
            "ranking": verdict["ranking"],
            "best": verdict["best"],
            "valid_count": verdict["valid_count"],
            "disagreements": verdict["disagreements"],
            "elapsed_ms": int((time.time() - t0) * 1000),
            "used_providers": healthy,
        }

        if synthesize and verdict.get("synthesis_needed") and verdict.get("best"):
            result["synthesis"] = self._synthesize(
                messages, verdict, healthy, budget)
        elif verdict.get("best"):
            result["synthesis"] = verdict["best"].get("text", "")
        return result

    def _synthesize(self, messages: List[Dict[str, Any]], verdict: Dict[str, Any],
                    providers: List[str], budget: int) -> str:
        """Ask the strongest remaining provider to merge the candidates,
        citing disagreements - one extra call, quota-checked."""
        if not self.quota.can_spend(budget, estimate=1500):
            return verdict["best"].get("text", "")
        ranked = [r for r in verdict["ranking"] if r.get("valid")][:3]
        user = (messages[-1].get("content", "") if messages else "")
        if isinstance(user, list):
            user = " ".join(p.get("text", "") for p in user
                            if isinstance(p, dict))
        cand_block = "\n\n".join(
            f"### Candidate from {r['provider']} ({r.get('model', '')})\n"
            f"{(r.get('text') or '')[:3000]}" for r in ranked)
        judge_msgs = [
            {"role": "user", "content":
             f"Task:\n{str(user)[:2000]}\n\n"
             f"Candidate answers:\n{cand_block}\n\n"
             "Merge the candidates into ONE final answer. Prefer the "
             "strongest supported claims; where candidates disagree, keep "
             "only what is backed by the most detailed/consistent answer "
             "and briefly note the uncertainty. Output the final answer "
             "only."},
        ]
        judge = ranked[0]["provider"] if ranked else (providers[0])
        try:
            r = self.manager.complete_one(judge_msgs, judge, max_tokens=2500,
                                          temperature=0.2, timeout=60)
            if r.text and len(r.text.strip()) > 40:
                return r.text
        except ProviderError:
            pass
        return verdict["best"].get("text", "")
