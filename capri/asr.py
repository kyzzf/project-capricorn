"""CAPRI's Ears — 100% local free Speech-to-Text (Faster-Whisper) + push-to-talk, VAD, and browser audio."""
from __future__ import annotations

import io
import time
from typing import Any

import numpy as np
import soundfile as sf

from capri.config import get_env_key

SAMPLE_RATE = 16000
GROQ_MODEL = "whisper-large-v3-turbo"

_whisper_model: Any = None
_whisper_key: tuple[str, str, str] | None = None


def _get_sounddevice():
    try:
        import sounddevice as sd
        return sd
    except Exception as exc:
        raise RuntimeError(
            f"Microphone recording unavailable (sounddevice/PortAudio error: {exc}). "
            "Use the browser mic button or --mode text instead."
        ) from exc


def _load_whisper(cfg: dict[str, Any]):
    global _whisper_model, _whisper_key
    wcfg = cfg.get("whisper", {})
    model_name = str(wcfg.get("model", "base.en"))
    device = str(wcfg.get("device", "cpu"))
    compute_type = str(wcfg.get("compute_type", "int8"))
    key = (model_name, device, compute_type)
    if _whisper_model is None or _whisper_key != key:
        from faster_whisper import WhisperModel
        print(f"[asr] loading Faster-Whisper {model_name} on {device} ({compute_type})...")
        _whisper_model = WhisperModel(model_name, device=device, compute_type=compute_type)
        _whisper_key = key
    return _whisper_model


def check(cfg: dict[str, Any], *, eager_load: bool = False) -> dict[str, Any]:
    mode = str(cfg.get("asr", "local")).lower()
    if mode == "none":
        return {"ok": True, "mode": "none", "detail": "Text/browser mode (local mic skipped)."}
    if mode == "groq":
        if not get_env_key("GROQ_API_KEY"):
            return {"ok": False, "mode": "groq", "detail": "GROQ_API_KEY missing in .env (switch to `asr: local` for free offline STT)."}
        return {"ok": True, "mode": "groq", "detail": "Groq Whisper free tier configured."}
    if mode == "colab":
        from capri.colab_bridge import get_colab_bridge

        bridge = get_colab_bridge(cfg)
        wmodel = str(bridge.offload.get("whisper_model", "large-v3-turbo"))
        if bridge.is_available():
            accel = bridge.tpu or (bridge.gpu if bridge.gpu.lower() != "none" else "CPU")
            return {
                "ok": True,
                "mode": "colab",
                "detail": f"Google Colab GPU Whisper ({wmodel} on {accel}; local Faster-Whisper fallback)",
            }
        wcfg = cfg.get("whisper", {})
        return {
            "ok": True,
            "mode": "colab",
            "detail": f"Colab CLI unavailable; falling back to local Faster-Whisper ({wcfg.get('model', 'base.en')})",
        }
    if eager_load:
        _load_whisper(cfg)
    wcfg = cfg.get("whisper", {})
    return {
        "ok": True,
        "mode": "local",
        "detail": f"Faster-Whisper ({wcfg.get('model', 'base.en')} on {wcfg.get('device', 'cpu')})",
    }


def record_push_to_talk() -> bytes | None:
    """Push-to-talk in terminal: Enter to start, Enter to stop. Returns WAV bytes."""
    sd = _get_sounddevice()
    input("\nPress ENTER to talk (or type a message and press ENTER)... ")
    chunks: list[np.ndarray] = []
    with sd.InputStream(
        samplerate=SAMPLE_RATE,
        channels=1,
        dtype="float32",
        callback=lambda data, *_: chunks.append(data.copy()),
    ):
        input("Recording... press ENTER to stop ")
    if not chunks:
        return None
    audio = np.concatenate(chunks)
    print(f"[asr] recorded {len(audio) / SAMPLE_RATE:.1f}s")
    return _encode_wav(audio, SAMPLE_RATE)


def record_vad(cfg: dict[str, Any], max_seconds: float = 20.0) -> bytes | None:
    """Hands-free voice activity detection: waits for speech, stops after silence."""
    sd = _get_sounddevice()
    wcfg = cfg.get("whisper", {})
    threshold = float(wcfg.get("vad_threshold", 0.018))
    silence_limit = float(wcfg.get("vad_silence_seconds", 1.2))
    block_duration = 0.1
    block_size = int(SAMPLE_RATE * block_duration)

    chunks: list[np.ndarray] = []
    speaking = False
    last_voice_time = 0.0
    started_at = time.monotonic()

    print("\n[asr] Listening (hands-free VAD)... speak whenever you're ready.")
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=block_size) as stream:
        while True:
            data, _ = stream.read(block_size)
            rms = float(np.sqrt(np.mean(np.square(data))))
            now = time.monotonic()
            if rms >= threshold:
                if not speaking:
                    speaking = True
                    started_at = now
                    print("[asr] Voice detected...")
                last_voice_time = now
                chunks.append(data.copy())
            elif speaking:
                chunks.append(data.copy())
                if (now - last_voice_time) >= silence_limit or (now - started_at) >= max_seconds:
                    break
    if not chunks:
        return None
    audio = np.concatenate(chunks)
    print(f"[asr] captured {len(audio) / SAMPLE_RATE:.1f}s")
    return _encode_wav(audio, SAMPLE_RATE)


def _encode_wav(audio: np.ndarray, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, audio, sample_rate, format="WAV")
    return buf.getvalue()


def transcribe(wav_bytes: bytes, cfg: dict[str, Any]) -> str:
    """Transcribe WAV audio bytes using Colab GPU Whisper, local Faster-Whisper, or Groq free tier."""
    mode = str(cfg.get("asr", "local")).lower()
    if mode == "colab":
        try:
            from capri.colab_bridge import get_colab_bridge

            bridge = get_colab_bridge(cfg)
            if bridge.is_available() and bridge.offload.get("asr", True):
                res = bridge.transcribe_asr(wav_bytes, cfg)
                if res.get("ok"):
                    return str(res.get("text", "")).strip()
        except Exception as exc:
            print(f"[asr] Colab Whisper failed ({exc}); falling back to local Faster-Whisper...", flush=True)
    if mode == "groq":
        import requests
        key = get_env_key("GROQ_API_KEY")
        if not key:
            raise RuntimeError("GROQ_API_KEY is missing in .env")
        resp = requests.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {key}"},
            data={"model": GROQ_MODEL},
            files={"file": ("voice.wav", wav_bytes, "audio/wav")},
            timeout=60,
        )
        resp.raise_for_status()
        return str(resp.json().get("text", "")).strip()

    model = _load_whisper(cfg)
    segments, _ = model.transcribe(io.BytesIO(wav_bytes), vad_filter=True)
    return "".join(seg.text for seg in segments).strip()
