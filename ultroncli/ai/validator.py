"""ResponseValidator - never trust a model output blindly.

Checks shape, emptiness, error markers, optional JSON parseability, and
(tool-call) argument validity. Used after completions and during
failover: an invalid response triggers the next provider instead of
being shown to the user.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

_ERROR_MARKERS = (
    "internal server error", "service unavailable", "bad gateway",
    "rate limit exceeded", "overloaded", "quota exceeded",
    "<html", "<!doctype",
)

# refusal / empty boilerplate that carries no usable answer
_EMPTYISH = re.compile(
    r"^(i('m| am) (sorry|unable)|sorry,? i can'?t|as an ai language model"
    r"[^.]*\.|error:?\s*$)", re.I)


class ResponseValidator:
    def validate_text(self, text: str, min_len: int = 1,
                      require_json: bool = False) -> Tuple[bool, str]:
        text = (text or "").strip()
        if len(text) < min_len:
            return False, f"response too short ({len(text)} chars)"
        low = text[:300].lower()
        for marker in _ERROR_MARKERS:
            if low.startswith(marker) or f"\n{marker}" in low:
                return False, f"error marker in response: {marker!r}"
        if len(text) < 40 and _EMPTYISH.match(text):
            return False, "refusal/empty boilerplate"
        if require_json:
            ok, err, _ = self.parse_json(text)
            if not ok:
                return False, err
        return True, ""

    def validate_tool_calls(self, tool_calls: List[Dict[str, Any]],
                            known_tools: Optional[set] = None
                            ) -> Tuple[bool, str]:
        if not isinstance(tool_calls, list):
            return False, "tool_calls not a list"
        for tc in tool_calls:
            fn = (tc or {}).get("function") or {}
            name = fn.get("name") or ""
            if not name:
                return False, "tool call without name"
            if known_tools is not None and name not in known_tools:
                return False, f"unknown tool '{name}'"
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except Exception:
                return False, f"unparseable arguments for {name}"
            if not isinstance(args, dict):
                return False, f"arguments for {name} not an object"
        return True, ""

    def parse_json(self, text: str) -> Tuple[bool, str, Optional[Any]]:
        text = (text or "").strip()
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.M)
        try:
            return True, "", json.loads(text)
        except Exception:
            m = re.search(r"\{.*\}|\[.*\]", text, re.S)
            if m:
                try:
                    return True, "", json.loads(m.group(0))
                except Exception:
                    pass
            return False, "response is not valid JSON", None

    def validate_completion(self, result: Any, known_tools: Optional[set] = None,
                            require_json: bool = False) -> Tuple[bool, str]:
        """Validate a CompletionResult (or dict with .text/.tool_calls)."""
        text = getattr(result, "text", None)
        tool_calls = getattr(result, "tool_calls", None) or []
        if text is None and isinstance(result, dict):
            text = result.get("text", "")
            tool_calls = result.get("tool_calls") or []
        if tool_calls:
            ok, why = self.validate_tool_calls(tool_calls, known_tools)
            if not ok:
                return False, why
            return True, ""
        return self.validate_text(text or "", require_json=require_json)


class AnswerComparator:
    """Compare N candidate answers for the same prompt (parallel mode)."""

    def __init__(self, validator: Optional[ResponseValidator] = None):
        self.validator = validator or ResponseValidator()

    @staticmethod
    def _features(text: str) -> Dict[str, Any]:
        text = text or ""
        return {
            "chars": len(text),
            "lines": text.count("\n") + 1,
            "has_code": ("```" in text or "def " in text or "class " in text),
            "has_numbers": bool(re.search(r"\d", text)),
            "errorish": bool(_EMPTYISH.match(text.strip()[:60])),
        }

    def compare(self, answers: List[Dict[str, Any]]) -> Dict[str, Any]:
        """answers: [{provider, model, text, error?}] -> ranking + verdict.

        Ranking heuristics (transparent, no extra API call): validity first,
        then information density (length + structure + concrete details).
        """
        scored = []
        for a in answers:
            if a.get("error"):
                scored.append({**a, "score": -1, "valid": False,
                               "reason": a["error"][:120]})
                continue
            ok, why = self.validator.validate_text(a.get("text") or "",
                                                   min_len=10)
            f = self._features(a.get("text") or "")
            score = 0
            if ok:
                score += 10
                score += min(f["chars"], 4000) // 400
                score += 2 if f["has_code"] else 0
                score += 1 if f["has_numbers"] else 0
                score += 1 if f["lines"] > 3 else 0
            else:
                score = -1
            scored.append({**a, "score": score, "valid": ok,
                           "reason": why or ""})
        scored.sort(key=lambda x: x["score"], reverse=True)
        best = scored[0] if scored else None
        valid = [s for s in scored if s.get("valid")]
        disagreements = self._disagreement(valid)
        return {
            "ranking": scored,
            "best": best,
            "valid_count": len(valid),
            "disagreements": disagreements,
            "synthesis_needed": len(valid) > 1 and disagreements,
        }

    @staticmethod
    def _disagreement(valid: List[Dict[str, Any]]) -> bool:
        """Cheap disagreement signal: answers share few opening keywords."""
        if len(valid) < 2:
            return False
        sets = []
        for a in valid:
            words = set(re.findall(r"[a-z]{4,}",
                                   (a.get("text") or "").lower()[:600]))
            sets.append(words)
        if not all(sets):
            return False
        inter = set.intersection(*sets)
        union = set.union(*sets)
        jaccard = len(inter) / max(1, len(union))
        return jaccard < 0.15
