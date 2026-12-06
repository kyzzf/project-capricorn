"""Instant zero-LLM fast-path filter for common basic greetings and small-talk prompts."""
from __future__ import annotations

import re
from typing import Any

from capri.i18n import LanguagePack

# Strict standalone patterns — only match brief casual messages, never multi-part questions or real tasks.
_FAST_RULES: list[tuple[str, str, str, re.Pattern[str]]] = [
    (
        "greeting",
        "happy",
        "wave",
        re.compile(
            r"^(hey+|hi+|hello+|heya+|hiya+|yo+|sup|hej+|tja+|tjena+|hall[aå]+)"
            r"(?:\s+(?:there|capri|choom))?$",
            re.I,
        ),
    ),
    (
        "wassup",
        "mischievous",
        "mischievous_grin",
        re.compile(
            r"^(?:(?:hey+|hi+|yo+)\s+)?(?:capri\s+)?"
            r"(?:wass?up+|wh?at'?s\s+up+|what\s+is\s+up+|wyd|what\s+(?:are\s+)?(?:you|u)\s+doing|"
            r"l[aä]get|hur\s+[aä]r\s+l[aä]get|vad\s+g[oö]r\s+du)$",
            re.I,
        ),
    ),
    (
        "how_are_you",
        "happy",
        "happy_hop",
        re.compile(
            r"^(?:(?:hey+|hi+|yo+)\s+)?(?:capri\s+)?"
            r"(?:how\s+(?:are|r)\s+(?:you|u)(?:\s+doing)?|how'?s\s+it\s+going|"
            r"(?:are\s+)?(?:you|u)\s+good|hur\s+m[aå]r\s+du|allt\s+bra)$",
            re.I,
        ),
    ),
    (
        "thanks",
        "happy",
        "wave",
        re.compile(
            r"^(?:thanks?(?:\s+(?:a\s+lot|so\s+much|capri))?|thank\s+(?:you|u)(?:\s+(?:so\s+much|capri))?|"
            r"thx+|ty(?:sm)?|tack(?:ar|\s+s[aå]\s+mycket)?(?:\s+capri)?)$",
            re.I,
        ),
    ),
    (
        "bye",
        "relaxed",
        "wave",
        re.compile(
            r"^(?:bye+|goodbye|cya|see\s+(?:ya|you|u)(?:\s+later)?|later|brb|gtg|"
            r"hejd[aå]+|vi\s+ses|ses)(?:\s+capri)?$",
            re.I,
        ),
    ),
    (
        "good_morning",
        "happy",
        "happy_hop",
        re.compile(r"^(?:gm|good\s+morning|morning|god\s+morgon|morgon)(?:\s+capri)?$", re.I),
    ),
    (
        "good_night",
        "relaxed",
        "sleepy",
        re.compile(r"^(?:gn|good\s*night|nighty?|god\s*natt|natti)(?:\s+capri)?$", re.I),
    ),
    (
        "laugh",
        "mischievous",
        "happy_hop",
        re.compile(
            r"^(?:lol+|lmao+|haha+|hehe+|xd+|nice+|cool+|sick+|awesome|grymt|fett|kul)$",
            re.I,
        ),
    ),
    (
        "who_are_you",
        "mischievous",
        "mischievous_grin",
        re.compile(r"^(?:who\s+are\s+(?:you|u)|what\s+are\s+(?:you|u)|vem\s+[aä]r\s+du|vad\s+[aä]r\s+du)$", re.I),
    ),
    (
        "test",
        "happy",
        "wave",
        re.compile(
            r"^(?:(?:hey+|hi+)\s+)?(?:capri\s+)?"
            r"(?:test(?:ing)?(?:\s+test|\s+1\s*2(?:\s*3)?)?|mic\s+test|voice\s+test|sound\s+check|ping|testa(?:r)?)"
            r"(?:\s+capri)?$",
            re.I,
        ),
    ),
    (
        "t3_capability",
        "mischievous",
        "t3_hack",
        re.compile(
            r"^(?:(?:hey+|hi+)\s+)?(?:capri\s+)?"
            r"(?:(?:can|do)\s+(?:you|u)\s+(?:control|use|run|prompt|drive|talk\s+to|work\s+with)\s+t3(?:\s+code)?(?:\s+for\s+me)?|"
            r"kan\s+du\s+(?:styra|anv[aä]nda|k[oö]ra)\s+t3(?:\s+code)?)$",
            re.I,
        ),
    ),
]


def _normalize_basic(text: str) -> str:
    # Strip trailing/leading punctuation and collapse spaces; keep apostrophes for contractions
    cleaned = re.sub(r"[!?.,~…:;]+", " ", (text or "").strip())
    cleaned = " ".join(cleaned.split()).strip()
    # Collapse 3+ repeated letters (e.g. "heyyyy" -> "heyy", "wassuuup" -> "wassuup")
    cleaned = re.sub(r"([a-zA-ZåäöÅÄÖ])\1{2,}", r"\1\1", cleaned)
    return cleaned


def match_fast_reply(
    raw_text: str,
    i18n: LanguagePack,
    *,
    user_name: str = "Maxi",
    enabled: bool = True,
) -> dict[str, Any] | None:
    """Return an instant Capri reply dict if `raw_text` is a simple standalone prompt, else None."""
    if not enabled:
        return None
    norm = _normalize_basic(raw_text)
    if not norm or norm.startswith("/") or len(norm) > 54 or len(norm.split()) > 8:
        return None

    # First check direct `wassup` before `greeting` so "hey wassup" matches wassup instead of bare greeting
    ordered = [r for r in _FAST_RULES if r[0] == "wassup"] + [r for r in _FAST_RULES if r[0] != "wassup"]
    for category, mood, anim, pattern in ordered:
        if pattern.match(norm):
            line = i18n.t(f"fast_replies.{category}", user_name=user_name)
            if line and line != f"fast_replies.{category}":
                return {
                    "category": category,
                    "reply": line,
                    "mood": mood,
                    "animation": anim,
                    "state": "completed",
                    "source": f"fast:{category}",
                }
    return None
