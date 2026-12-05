"""CAPRI's Voice — 100% local free TTS with Kokoro multi-voice blending (for authentic Capri timbre) + automatic fallback."""
from __future__ import annotations

import asyncio
import io
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import requests
import soundfile as sf

from capri.config import ROOT, resolve_path

VOICE_FILE = ROOT / "client" / "audio" / "capri.wav"

_kokoro_instance: Any = None
_kokoro_paths: tuple[str, str] | None = None


def _download_file(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"[tts] downloading {dest.name}...")
    with requests.get(url, stream=True, timeout=180) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as handle:
            for chunk in resp.iter_content(chunk_size=1024 * 256):
                if chunk:
                    handle.write(chunk)
    tmp.replace(dest)
    print(f"[tts] saved {dest}")


def _ensure_kokoro(cfg: dict[str, Any]):
    global _kokoro_instance, _kokoro_paths
    kcfg = cfg.get("kokoro", {})
    model_path = resolve_path(kcfg.get("model_path", "models/kokoro/kokoro-v1.0.onnx"))
    voices_path = resolve_path(kcfg.get("voices_path", "models/kokoro/voices-v1.0.bin"))

    if not model_path.exists() or not voices_path.exists():
        if not kcfg.get("auto_download", True):
            raise FileNotFoundError(f"Kokoro model files missing at {model_path.parent}")
        if not model_path.exists():
            _download_file(kcfg["model_url"], model_path)
        if not voices_path.exists():
            _download_file(kcfg["voices_url"], voices_path)

    key = (str(model_path), str(voices_path))
    if _kokoro_instance is None or _kokoro_paths != key:
        from kokoro_onnx import Kokoro
        _kokoro_instance = Kokoro(str(model_path), str(voices_path))
        _kokoro_paths = key
    return _kokoro_instance


def _resolve_kokoro_voice(kokoro: Any, kcfg: dict[str, Any]) -> Any:
    """Support either a single voice name OR a data-driven linear blend dict from config/character.yaml."""
    blend = kcfg.get("voice_blend")
    if isinstance(blend, dict) and blend:
        available = set(kokoro.get_voices())
        acc: np.ndarray | None = None
        total_w = 0.0
        for name, weight in blend.items():
            if name in available and float(weight) > 0:
                vec = kokoro.get_voice_style(name)
                w = float(weight)
                acc = (vec * w) if acc is None else (acc + vec * w)
                total_w += w
        if acc is not None and total_w > 0:
            return (acc / total_w).astype(np.float32)
    return str(kcfg.get("voice", "af_bella"))


def check(cfg: dict[str, Any]) -> dict[str, Any]:
    backend = str(cfg.get("tts", "kokoro")).lower()
    if backend == "kokoro":
        kcfg = cfg.get("kokoro", {})
        model_path = resolve_path(kcfg.get("model_path", "models/kokoro/kokoro-v1.0.onnx"))
        voices_path = resolve_path(kcfg.get("voices_path", "models/kokoro/voices-v1.0.bin"))
        ready = model_path.exists() and voices_path.exists()
        blend = kcfg.get("voice_blend")
        label = "+".join(blend.keys()) if isinstance(blend, dict) and blend else str(kcfg.get("voice", "af_bella"))
        detail = (
            f"Kokoro-82M ONNX ready ({label}, speed {kcfg.get('speed', 1.13)})"
            if ready
            else "Kokoro-82M ONNX (auto-downloads ~80MB once; falls back to system TTS if offline)"
        )
        return {"ok": True, "backend": "kokoro", "ready": ready, "detail": detail}

    if backend == "system":
        return {"ok": True, "backend": "system", "ready": True, "detail": f"System OS TTS ({platform.system()})"}

    if backend == "sovits":
        scfg = cfg.get("sovits", {})
        ref = resolve_path(scfg.get("ref_audio_path", "character_files/main_sample.wav"))
        if not ref.exists():
            return {"ok": False, "backend": "sovits", "ready": False, "detail": f"Voice sample not found: {ref}"}
        try:
            requests.head(scfg["url"], timeout=2)
            return {"ok": True, "backend": "sovits", "ready": True, "detail": f"GPT-SoVITS running at {scfg['url']}"}
        except requests.RequestException:
            return {"ok": False, "backend": "sovits", "ready": False, "detail": f"GPT-SoVITS unreachable at {scfg['url']}"}

    if backend == "edge":
        try:
            import edge_tts  # noqa: F401
            return {"ok": True, "backend": "edge", "ready": True, "detail": f"Edge Neural TTS ({cfg.get('edge', {}).get('voice', 'en-US-AnaNeural')})"}
        except ImportError:
            return {"ok": False, "backend": "edge", "ready": False, "detail": "edge-tts not installed (`uv sync --extra edge`)."}

    return {"ok": False, "backend": backend, "ready": False, "detail": f"Unknown TTS backend: {backend}"}


def speak(text: str, cfg: dict[str, Any], output_path: Path | None = None) -> dict[str, Any]:
    """Synthesize `text` to a clean WAV file with automatic fallback."""
    cleaned = _sanitize_for_speech(text) or "Heya."
    target = output_path or VOICE_FILE
    target.parent.mkdir(parents=True, exist_ok=True)

    primary = str(cfg.get("tts", "kokoro")).lower()
    fallback = str(cfg.get("tts_fallback", "system")).lower()
    attempts = [primary] + ([fallback] if fallback and fallback != primary else [])
    if "system" not in attempts:
        attempts.append("system")

    last_error: Exception | None = None
    for backend in attempts:
        try:
            duration = _render_backend(backend, cleaned, cfg, target)
            return {
                "ok": True,
                "backend": backend,
                "path": target,
                "duration": round(duration, 2),
                "fallback_used": backend != primary,
            }
        except Exception as exc:
            last_error = exc
            print(f"[tts] {backend} failed ({exc}); trying fallback...")

    raise RuntimeError(f"All TTS backends failed. Last error: {last_error}")


def _sanitize_for_speech(text: str) -> str:
    cleaned = text.replace("`", "").replace("*", "").replace("#", "").replace("~", "")
    return " ".join(cleaned.split()).strip()


def _render_backend(backend: str, text: str, cfg: dict[str, Any], target: Path) -> float:
    if backend == "kokoro":
        kokoro = _ensure_kokoro(cfg)
        kcfg = cfg.get("kokoro", {})
        voice_style = _resolve_kokoro_voice(kokoro, kcfg)
        samples, sr = kokoro.create(
            text,
            voice=voice_style,
            speed=float(kcfg.get("speed", 1.13)),
            lang=str(kcfg.get("lang", "en-us")),
        )
        sf.write(target, samples, sr, format="WAV")
        return len(samples) / float(sr)

    if backend == "sovits":
        scfg = cfg.get("sovits", {})
        resp = requests.post(
            scfg["url"],
            json={
                "text": text,
                "text_lang": scfg.get("text_lang", "en"),
                "ref_audio_path": str(resolve_path(scfg["ref_audio_path"])),
                "prompt_text": scfg.get("prompt_text", ""),
                "prompt_lang": scfg.get("prompt_lang", "en"),
            },
            timeout=120,
        )
        resp.raise_for_status()
        data, sr = sf.read(io.BytesIO(resp.content))
        sf.write(target, data, sr, format="WAV")
        return len(data) / float(sr)

    if backend == "edge":
        import edge_tts
        voice = str(cfg.get("edge", {}).get("voice", "en-US-AnaNeural"))
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            mp3_path = Path(tmp.name)
        try:
            async def _gen():
                await edge_tts.Communicate(text, voice).save(str(mp3_path))
            asyncio.run(_gen())
            ffmpeg = shutil.which("ffmpeg")
            if ffmpeg:
                subprocess.run(
                    [ffmpeg, "-y", "-i", str(mp3_path), "-ar", "24000", "-ac", "1", str(target)],
                    check=True,
                    capture_output=True,
                )
            else:
                data, sr = sf.read(mp3_path)
                sf.write(target, data, sr, format="WAV")
        finally:
            mp3_path.unlink(missing_ok=True)
        return float(sf.info(target).duration)

    if backend == "system":
        return _render_system_tts(text, cfg.get("system_tts", {}), target)

    raise ValueError(f"Unsupported TTS backend: {backend}")


def _render_system_tts(text: str, scfg: dict[str, Any], target: Path) -> float:
    system = platform.system()
    if system == "Darwin":
        say = shutil.which("say")
        afconvert = shutil.which("afconvert")
        if not say:
            raise RuntimeError("macOS `say` binary not found")
        with tempfile.NamedTemporaryFile(suffix=".aiff", delete=False) as tmp:
            aiff_path = Path(tmp.name)
        try:
            voice = str(scfg.get("macos_voice", "Samantha"))
            rate = str(scfg.get("macos_rate", 205))
            proc = subprocess.run([say, "-v", voice, "-r", rate, "-o", str(aiff_path), text], capture_output=True, text=True)
            if proc.returncode != 0:
                subprocess.run([say, "-r", rate, "-o", str(aiff_path), text], check=True, capture_output=True)
            if afconvert:
                subprocess.run(
                    [afconvert, "-f", "WAVE", "-d", "LEI16@22050", str(aiff_path), str(target)],
                    check=True,
                    capture_output=True,
                )
            else:
                data, sr = sf.read(aiff_path)
                sf.write(target, data, sr, format="WAV")
        finally:
            aiff_path.unlink(missing_ok=True)
        return float(sf.info(target).duration)

    if system == "Windows":
        rate = int(scfg.get("windows_rate", 1))
        escaped_text = text.replace("'", "''")
        escaped_path = str(target).replace("'", "''")
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$v = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Gender -eq 'Female' -or $_.VoiceInfo.Name -match 'Zira|Hazel|Eva|Jenny' } | Select-Object -First 1; "
            "if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }; "
            f"$s.Rate = {rate}; $s.SetOutputToWaveFile('{escaped_path}'); "
            f"$s.Speak('{escaped_text}'); $s.Dispose();"
        )
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        extra = {"creationflags": flags} if flags else {}
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            check=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            **extra,
        )
        return float(sf.info(target).duration)

    espeak = shutil.which("espeak-ng") or shutil.which("espeak")
    if espeak:
        voice = str(scfg.get("linux_voice", "en+f3"))
        subprocess.run([espeak, "-v", voice, "-w", str(target), text], check=True, capture_output=True)
        return float(sf.info(target).duration)

    pico = shutil.which("pico2wave")
    if pico:
        subprocess.run([pico, "-w", str(target), text], check=True, capture_output=True)
        return float(sf.info(target).duration)

    raise RuntimeError("No system TTS engine found (install espeak-ng on Linux or keep Kokoro enabled).")
