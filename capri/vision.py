"""On-demand privacy-first screen vision for CAPRI — captures a temporary screenshot ONLY when asked or needed."""
from __future__ import annotations

import re
import tempfile
import time
from pathlib import Path
from typing import Any

# Explicit English & Swedish cues that the user is asking Capri to look at their screen.
_VISION_PATTERNS = (
    r"^\s*/see\b",
    r"\b(my|the|this)\s+(screen|monitor|display|desktop|window|page|tab|browser|game|code|error|terminal)\b",
    r"\bon\s+(my\s+)?screen\b",
    r"\b(can\s+you\s+see|do\s+you\s+see|take\s+a\s+look|look\s+at\s+(this|my)|see\s+what|what'?s\s+on\s+(my|the)\s+screen)\b",
    r"\b(what\s+am\s+i\s+(looking|watching|playing|reading)|read\s+this|screenshot|screen\s*shot)\b",
    r"\b(look\s+at\s+the\s+screen|check\s+my\s+screen|see\s+my\s+screen)\b",
    # Swedish cues
    r"\b(min\s+skärm|på\s+skärmen|den\s+här\s+skärmen|detta\s+fönster|det\s+här\s+fönstret|skärmbild|skärmdump)\b",
    r"\b(ser\s+du\s+(det|vad|min|skärmen)|kolla\s+på\s+(detta|det\s+här|min\s+skärm)|titta\s+på\s+(detta|det\s+här|skärmen))\b",
    r"\b(vad\s+(är|står\s+det)\s+på\s+(min\s+)?skärm)\b",
)
_VISION_RE = re.compile("|".join(_VISION_PATTERNS), re.I)


def needs_screen_vision(user_text: str, cfg: dict[str, Any], *, force: bool = False) -> bool:
    """Return True only when vision is enabled AND either forced or the prompt asks about the screen."""
    vcfg = cfg.get("vision", {})
    if not vcfg.get("enabled", True):
        return False
    if force:
        return True
    if not vcfg.get("auto_detect", True):
        return bool(re.match(r"^\s*/see\b", user_text or "", re.I))
    return bool(_VISION_RE.search(user_text or ""))


def strip_see_command(user_text: str) -> str:
    cleaned = re.sub(r"^\s*/see\b\s*", "", user_text or "", flags=re.I).strip()
    return cleaned or "What is currently on my screen?"


def capture_screen_temp(cfg: dict[str, Any]) -> Path | None:
    """Capture primary monitor to a resized temporary JPEG; caller must delete the file after use."""
    vcfg = cfg.get("vision", {})
    max_w = max(640, int(vcfg.get("max_width", 1280)))
    quality = max(40, min(95, int(vcfg.get("jpeg_quality", 80))))
    try:
        from PIL import ImageGrab

        img = ImageGrab.grab(all_screens=False)
        if img.mode != "RGB":
            img = img.convert("RGB")
        if img.width > max_w:
            ratio = max_w / float(img.width)
            img = img.resize((max_w, max(1, int(round(img.height * ratio)))))
        tmp_path = Path(tempfile.gettempdir()) / f"capri_screen_{int(time.time() * 1000)}.jpg"
        img.save(tmp_path, format="JPEG", quality=quality, optimize=True)
        return tmp_path
    except Exception as exc:
        print(f"[vision] screen capture failed: {exc}", flush=True)
        return None
