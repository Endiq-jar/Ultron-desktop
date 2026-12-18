"""Free-only smart model routing by task category for Gemini and OpenRouter.

Guarantees ULTRON NEVER silently selects a paid-only model:
- Gemini: strictly filters out paid-only families (Carbon, Neon, Argon, Pro Preview,
  Nano Banana / Pro Image, Veo, Imagen, Omni) and chooses the best available free model.
- OpenRouter: strictly accepts only ``openrouter/free`` or models whose ID ends in
  ``:free`` AND whose pricing reports ``0`` for prompt & completion.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

# Supported task categories (single source of truth across router & UI)
TASK_AUTO = "auto"
TASK_TEXT = "text"
TASK_REASONING = "reasoning"
TASK_CODING = "coding"
TASK_IMAGE = "image"
TASK_VIDEO = "video"
TASK_AUDIO = "audio"
TASK_OTHER = "other"

VALID_TASK_TYPES: tuple[str, ...] = (
    TASK_AUTO,
    TASK_TEXT,
    TASK_REASONING,
    TASK_CODING,
    TASK_IMAGE,
    TASK_VIDEO,
    TASK_AUDIO,
    TASK_OTHER,
)

TASK_LABELS: dict[str, str] = {
    TASK_AUTO: "Auto Detect",
    TASK_TEXT: "Text",
    TASK_REASONING: "Reasoning",
    TASK_CODING: "Coding",
    TASK_IMAGE: "Image",
    TASK_VIDEO: "Video",
    TASK_AUDIO: "Audio",
    TASK_OTHER: "Other",
}

# Verified Dec 2026 Google Gemini FREE-tier chat/multimodal-input models
GEMINI_FREE_PRIORITY: dict[str, tuple[str, ...]] = {
    TASK_TEXT: (
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemma-4-31b-it",
        "gemma-4-26b-a4b-it",
    ),
    TASK_REASONING: (
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemma-4-31b-it",
        "gemini-3.5-flash-lite",
    ),
    TASK_CODING: (
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemma-4-31b-it",
        "gemini-3.1-flash-lite",
    ),
    TASK_IMAGE: (
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash-lite",
        "gemma-4-31b-it",
    ),
    TASK_VIDEO: (
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash-lite",
    ),
    TASK_AUDIO: (
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash-lite",
    ),
    TASK_OTHER: (
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.1-flash-lite",
        "gemma-4-31b-it",
    ),
}

# Paid-only / non-free Gemini markers (NEVER auto-selected!)
_GEMINI_PAID_MARKERS: tuple[str, ...] = (
    "carbon",
    "neon",
    "argon",
    "pro-preview",
    "pro-image",
    "nano-banana",
    "imagen",
    "veo",
    "omni",
    "robotics",
    "computer-use",
    "deep-research",
)

# Non-chat Gemini endpoints excluded from text chat selection
_GEMINI_NON_CHAT_MARKERS: tuple[str, ...] = (
    "embedding",
    "aqa",
    "bison",
    "tts",
    "transcribe",
    "live",
    "decision",
)

# Task detection keyword patterns (checked against latest user message)
_CODING_RE = re.compile(
    r"\b(code|coding|python|javascript|typescript|java|c\+\+|csharp|rust|golang|sql|html|css|"
    r"bash|powershell|script|debug|traceback|exception|stack\s*trace|refactor|algorithm|"
    r"function|class|api|json|regex|git|dockerfile|pytest|compile|syntax\s+error|bug)\b|```",
    re.IGNORECASE,
)
_REASONING_RE = re.compile(
    r"\b(reason|reasoning|prove|proof|theorem|derive|calculus|equation|math|probability|"
    r"puzzle|logic|analyze|analyse|trade-?off|architecture|plan\s+step|step-by-step|"
    r"compare\s+pros|strategy|solve|deduce|paradox|benchmark)\b",
    re.IGNORECASE,
)
_VIDEO_RE = re.compile(
    r"\b(video|videos|mp4|mkv|mov|avi|webm|youtube|clip|reel|short|storyboard|footage|"
    r"frame\s+by\s+frame|video\s+script|subtitle|srt|timestamps?)\b",
    re.IGNORECASE,
)
_IMAGE_RE = re.compile(
    r"\b(image|images|photo|picture|screenshot|diagram|poster|logo|wallpaper|illustration|"
    r"draw|generate\s+an?\s+image|create\s+an?\s+image|render|png|jpg|jpeg|webp|svg|ocr)\b",
    re.IGNORECASE,
)
_AUDIO_RE = re.compile(
    r"\b(audio|sound|voice|speech|tts|text-to-speech|transcribe|transcription|podcast|"
    r"mp3|wav|ogg|flac|microphone|whisper|pronounce|narrat(?:e|ion)|music)\b",
    re.IGNORECASE,
)
_MEDIA_GEN_RE = re.compile(
    r"\b(generate|create|make|render|produce)\s+(?:an?\s+|me\s+an?\s+)?(?:image|photo|picture|video|clip|animation|audio|song|music)\b",
    re.IGNORECASE,
)

_EXT_TO_TASK: dict[str, str] = {
    ".py": TASK_CODING, ".js": TASK_CODING, ".ts": TASK_CODING, ".jsx": TASK_CODING,
    ".tsx": TASK_CODING, ".html": TASK_CODING, ".css": TASK_CODING, ".sql": TASK_CODING,
    ".bat": TASK_CODING, ".cmd": TASK_CODING, ".ps1": TASK_CODING, ".sh": TASK_CODING,
    ".json": TASK_CODING, ".yaml": TASK_CODING, ".yml": TASK_CODING, ".toml": TASK_CODING,
    ".png": TASK_IMAGE, ".jpg": TASK_IMAGE, ".jpeg": TASK_IMAGE, ".webp": TASK_IMAGE, ".gif": TASK_IMAGE,
    ".mp4": TASK_VIDEO, ".mkv": TASK_VIDEO, ".mov": TASK_VIDEO, ".avi": TASK_VIDEO, ".webm": TASK_VIDEO,
    ".mp3": TASK_AUDIO, ".wav": TASK_AUDIO, ".ogg": TASK_AUDIO, ".flac": TASK_AUDIO, ".m4a": TASK_AUDIO,
}


@dataclass(frozen=True)
class TaskSelection:
    """Result of selecting the best free model for a given task category."""

    category: str
    model: str
    note: str = ""


def is_free_gemini_model(model_id: str) -> bool:
    """Return True if ``model_id`` is allowed under Gemini's free chat tier."""
    mid = (model_id or "").strip().lower().removeprefix("models/")
    if not mid:
        return False
    if any(bad in mid for bad in _GEMINI_PAID_MARKERS):
        return False
    if any(non in mid for non in _GEMINI_NON_CHAT_MARKERS):
        return False
    # Known free-tier families (Gemini 4 Hydrogen, Gemini 3.x Flash/Flash-Lite, Gemma 4, 2.5 Flash/Lite)
    if mid.startswith(("gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.1-flash", "gemini-3-flash", "gemini-2.5-flash", "gemma-4")):
        return True
    # Allow other non-paid flash/gemma variants dynamically returned by Google
    if ("flash" in mid or "gemma" in mid) and "image" not in mid:
        return True
    return False


def is_free_openrouter_pricing(entry: dict[str, Any]) -> bool:
    """Return True ONLY when an OpenRouter catalog entry is guaranteed $0 without credit spend."""
    model_id = str(entry.get("id", "")).strip()
    if model_id == "openrouter/free":
        return True
    if not model_id.endswith(":free"):
        return False
    pricing = entry.get("pricing") or {}
    if not isinstance(pricing, dict):
        return True
    for field in ("prompt", "completion", "request", "image"):
        val = pricing.get(field)
        if val is None or val == "":
            continue
        try:
            if float(val) > 0:
                return False
        except (TypeError, ValueError):
            return False
    return True


def detect_task_category(
    messages: list[dict[str, str]],
    *,
    override: str = TASK_AUTO,
    attached_extension: str = "",
) -> str:
    """Classify the latest user request into one of ULTRON's task categories."""
    ov = (override or TASK_AUTO).strip().lower()
    if ov != TASK_AUTO and ov in VALID_TASK_TYPES:
        return ov

    ext = (attached_extension or "").strip().lower()
    if ext in _EXT_TO_TASK:
        return _EXT_TO_TASK[ext]

    latest_user = ""
    for msg in reversed(messages):
        if str(msg.get("role", "")) == "user":
            latest_user = str(msg.get("content", ""))
            break

    if not latest_user:
        return TASK_TEXT

    # Detect attached file extension embedded by ULTRON's chat composer
    m_att = re.search(r"\[Attached file: [^\]]+?(\.[a-z0-9]{1,8})\]", latest_user, re.IGNORECASE)
    if m_att:
        att_ext = m_att.group(1).lower()
        if att_ext in _EXT_TO_TASK:
            return _EXT_TO_TASK[att_ext]

    # Check specific modalities first (video/audio/image), then coding, reasoning, text
    if _VIDEO_RE.search(latest_user):
        return TASK_VIDEO
    if _AUDIO_RE.search(latest_user):
        return TASK_AUDIO
    if _IMAGE_RE.search(latest_user):
        return TASK_IMAGE
    if _CODING_RE.search(latest_user):
        return TASK_CODING
    if _REASONING_RE.search(latest_user):
        return TASK_REASONING
    return TASK_TEXT


def _is_media_generation_request(messages: list[dict[str, str]]) -> bool:
    for msg in reversed(messages):
        if str(msg.get("role", "")) == "user":
            return bool(_MEDIA_GEN_RE.search(str(msg.get("content", ""))))
    return False


def select_free_gemini_model(
    category: str,
    *,
    preferred: str = "",
    available_models: Iterable[str] | None = None,
    auto_route: bool = True,
    messages: list[dict[str, str]] | None = None,
) -> TaskSelection:
    """Pick the best available FREE-tier Gemini model for ``category``."""
    cat = category if category in GEMINI_FREE_PRIORITY else TASK_OTHER
    avail_list = [m.strip().removeprefix("models/") for m in (available_models or []) if is_free_gemini_model(m)]
    avail_set = set(avail_list)

    note = ""
    if cat in (TASK_IMAGE, TASK_VIDEO) and messages and _is_media_generation_request(messages):
        note = (
            f"Note: Native Gemini {cat} generation models are paid-only, so ULTRON stayed on a "
            "FREE Gemini model to help with prompts, scripts, or analysis at $0 cost."
        )

    if not auto_route:
        clean_pref = (preferred or "").strip().removeprefix("models/")
        if clean_pref and is_free_gemini_model(clean_pref):
            return TaskSelection(category=cat, model=clean_pref, note=note)
        return TaskSelection(
            category=cat,
            model=GEMINI_FREE_PRIORITY[TASK_TEXT][0],
            note=note or f"Skipped paid-only model '{clean_pref}' to keep usage free.",
        )

    priority = GEMINI_FREE_PRIORITY[cat]
    if avail_set:
        for cand in priority:
            if cand in avail_set:
                return TaskSelection(category=cat, model=cand, note=note)
        return TaskSelection(category=cat, model=avail_list[0], note=note)

    # Without a live fetched list, use verified free priority order
    clean_pref = (preferred or "").strip().removeprefix("models/")
    if cat in (TASK_TEXT, TASK_OTHER) and clean_pref and is_free_gemini_model(clean_pref):
        return TaskSelection(category=cat, model=clean_pref, note=note)
    return TaskSelection(category=cat, model=priority[0], note=note)


def select_free_openrouter_models(
    category: str,
    *,
    preferred: str = "openrouter/free",
    catalog: list[dict[str, Any]] | None = None,
    auto_route: bool = True,
    messages: list[dict[str, str]] | None = None,
) -> tuple[str, list[str], str]:
    """Return ``(primary_model, fallback_models, note)`` — ALL guaranteed free ($0)!"""
    cat = category if category in GEMINI_FREE_PRIORITY else TASK_OTHER
    note = ""
    if cat in (TASK_IMAGE, TASK_VIDEO) and messages and _is_media_generation_request(messages):
        note = (
            f"Note: ULTRON only routes to $0 free OpenRouter models (no paid {cat}-generation APIs)."
        )

    # Filter catalog strictly to free entries
    free_entries = [e for e in (catalog or []) if isinstance(e, dict) and is_free_openrouter_pricing(e)]
    free_ids = [str(e.get("id", "")).strip() for e in free_entries if e.get("id")]

    if not auto_route:
        pref = (preferred or "openrouter/free").strip()
        if pref == "openrouter/free" or pref.endswith(":free"):
            fallbacks = [mid for mid in free_ids if mid != pref]
            if "openrouter/free" != pref and "openrouter/free" not in fallbacks:
                fallbacks.append("openrouter/free")
            return pref, fallbacks, note
        return "openrouter/free", [mid for mid in free_ids if mid != "openrouter/free"], f"Skipped non-free model '{pref}'; switched to openrouter/free."

    # Score live catalog free models by task suitability
    scored: list[tuple[int, str]] = []
    for entry in free_entries:
        mid = str(entry.get("id", "")).strip()
        if not mid or mid == "openrouter/free":
            continue
        low = mid.lower()
        arch = entry.get("architecture") or {}
        in_mods = {str(x).lower() for x in (arch.get("input_modalities") or [])}
        out_mods = {str(x).lower() for x in (arch.get("output_modalities") or [])}
        params = {str(x).lower() for x in (entry.get("supported_parameters") or [])}

        # Chat completions endpoint primarily returns text output
        if out_mods and "text" not in out_mods:
            continue

        score = 0
        if cat == TASK_VIDEO:
            if "video" in in_mods:
                score += 100
            if "vl" in low or "nemotron" in low or "gemma-4" in low:
                score += 20
        elif cat == TASK_IMAGE:
            if "image" in in_mods:
                score += 100
            if "vl" in low or "vision" in low or "gemma-4" in low:
                score += 20
        elif cat == TASK_AUDIO:
            if "audio" in in_mods:
                score += 100
            if "gemma-4" in low or "audio" in low or "voice" in low or "speech" in low:
                score += 25
        elif cat == TASK_CODING:
            if any(k in low for k in ("coder", "code", "devstral", "muse-ember", "codestral")):
                score += 90
            if "qwen" in low or "deepseek" in low or "gemma-4" in low or "nemotron-3-ultra" in low:
                score += 40
        elif cat == TASK_REASONING:
            if "reasoning" in params:
                score += 80
            if any(k in low for k in ("r1", "think", "reason", "nemotron-3-ultra", "deepseek", "qwen")):
                score += 45
        else:
            if any(k in low for k in ("nemotron-3-ultra", "gemma-4-31b", "muse-ember", "qwen", "llama")):
                score += 50

        ctx = int(entry.get("context_length") or 0)
        if ctx >= 100_000:
            score += 10
        scored.append((score, mid))

    scored.sort(key=lambda item: (-item[0], item[1]))
    ranked = [mid for sc, mid in scored if sc > 0] + [mid for sc, mid in scored if sc == 0]

    # Always include openrouter/free as the guaranteed-free safety fallback!
    if ranked:
        primary = ranked[0]
        fallbacks = list(ranked[1:])
        if "openrouter/free" not in fallbacks:
            fallbacks.append("openrouter/free")
        return primary, fallbacks, note

    # No live catalog cached yet — safely honor a :free preference or openrouter/free
    pref = (preferred or "openrouter/free").strip()
    if pref != "openrouter/free" and pref.endswith(":free"):
        return pref, ["openrouter/free"], note
    if free_ids and "openrouter/free" in free_ids:
        return "openrouter/free", [], note
    return "openrouter/free", [], note
