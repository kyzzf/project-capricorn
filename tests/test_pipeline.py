"""Tests for CAPRI local pipeline: config, mood parsing, local LLM fallback, and local TTS WAV synthesis."""
from __future__ import annotations

from pathlib import Path

import soundfile as sf

from capri import llm, tts
from capri.config import load_config, resolve_path


def test_config_and_riko_assets_exist():
    cfg = load_config()
    assert cfg["name"] == "CAPRI"
    assert cfg["asr"] == "local"
    assert cfg["llm_provider"] == "ollama"
    assert resolve_path(cfg["vrm_model"]).exists()
    assert resolve_path(cfg["sovits"]["ref_audio_path"]).exists()


def test_mood_tag_parsing():
    mood, text = llm.parse_mood_reply("[mood:happy] Ready when you are, Maxi.")
    assert mood == "happy"
    assert text == "Ready when you are, Maxi."

    mood2, text2 = llm.parse_mood_reply("[mood:invalid] Plain reply")
    assert mood2 == "neutral"
    assert text2 == "Plain reply"


def test_llm_graceful_local_fallback():
    cfg = load_config()
    cfg["llm_provider"] = "ollama"
    cfg["ollama"]["url"] = "http://127.0.0.1:59999"  # guaranteed unreachable port
    res = llm.generate_reply(user_text="Hey CAPRI!", cfg=cfg, history=[])
    assert res["fallback"] is True
    assert res["mood"] == "happy"
    assert "CAPRI" in res["text"]


def test_system_tts_renders_real_wav(tmp_path: Path):
    cfg = load_config()
    cfg["tts"] = "system"
    out_wav = tmp_path / "test_voice.wav"
    res = tts.speak("Project Capricorn local voice check.", cfg, output_path=out_wav)
    assert res["ok"] is True
    assert res["backend"] == "system"
    assert out_wav.exists()
    info = sf.info(out_wav)
    assert info.frames > 0
    assert info.duration > 0.3


def test_kokoro_falls_back_to_system_when_offline(tmp_path: Path):
    cfg = load_config()
    cfg["tts"] = "kokoro"
    cfg["tts_fallback"] = "system"
    cfg["kokoro"]["model_path"] = str(tmp_path / "missing.onnx")
    cfg["kokoro"]["voices_path"] = str(tmp_path / "missing.bin")
    cfg["kokoro"]["auto_download"] = False
    out_wav = tmp_path / "fallback.wav"
    res = tts.speak("Fallback check.", cfg, output_path=out_wav)
    assert res["ok"] is True
    assert res["backend"] == "system"
    assert res["fallback_used"] is True
    assert out_wav.exists()
