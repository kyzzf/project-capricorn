"""Tests for Google Colab GPU heavy-lifting integration (`google-colab-cli`)."""
from __future__ import annotations

import base64
import io
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import numpy as np
import requests
import soundfile as sf

from capri import asr, colab_bridge, kev_engine, tts
from capri.colab_bridge import JSON_SENTINEL, ColabBridge
from capri.companion import CapriCompanion
from capri.config import load_config
from capri.core.commands import parse_command
from capri.viewer import ViewerServer


def _make_wav_bytes(duration_s: float = 0.25, sr: int = 16000) -> bytes:
    buf = io.BytesIO()
    samples = np.zeros(int(sr * duration_s), dtype=np.float32)
    sf.write(buf, samples, sr, format="WAV")
    return buf.getvalue()


def test_colab_is_selected_as_default_compute_backend():
    cfg = load_config()
    assert cfg["compute_backend"] == "colab"
    assert cfg["colab"]["enabled"] is True
    assert cfg["colab"]["gpu"] == "L4"
    assert cfg["tts"] == "colab"
    assert cfg["asr"] == "colab"
    assert cfg["kev"]["mode"] == "colab"


def test_colab_slash_command_parsing():
    assert parse_command("/colab").kind == "colab_status"
    assert parse_command("/colab status remote").kind == "colab_status"
    cmd_start = parse_command("/colab start A100")
    assert cmd_start.kind == "colab_start"
    assert cmd_start.arg == "A100"
    assert parse_command("/colab stop").kind == "colab_stop"
    assert parse_command("/colab usage").kind == "colab_usage"
    assert parse_command("/colab sessions").kind == "colab_sessions"
    assert parse_command("/colab url").kind == "colab_url"
    cmd_exec = parse_command("/colab exec print(1+1)")
    assert cmd_exec.kind == "colab_exec"
    assert cmd_exec.arg == "print(1+1)"
    cmd_install = parse_command("/colab install torch transformers")
    assert cmd_install.kind == "colab_install"
    assert cmd_install.arg == "torch transformers"
    assert parse_command("/capri colab usage").kind == "colab_usage"


def test_colab_bridge_mocked_lifecycle_and_rpcs(tmp_path: Path):
    colab_bridge.reset_colab_bridge()
    cfg = load_config()
    bridge = ColabBridge(cfg)
    bridge._resolved_binary = "/usr/local/bin/colab"

    wav_b64 = base64.b64encode(_make_wav_bytes()).decode("ascii")
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if "new" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "[colab] Session READY.\n", "")
        if "usage" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "Compute units: 98.4 remaining\n", "")
        if "sessions" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "capri-gpu  L4  ACTIVE\n", "")
        if "url" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "https://colab.research.google.com/drive/mock\n", "")
        if "exec" in cmd:
            code = kwargs.get("input", "")
            if "ChatterboxTurboTTS" in code:
                payload = {"ok": True, "device": "cuda", "sr": 16000, "duration": 0.25, "wav_b64": wav_b64}
                return subprocess.CompletedProcess(cmd, 0, f"noise\n{JSON_SENTINEL}{json.dumps(payload)}\n", "")
            if "_kev_decide" in code:
                payload = {
                    "ok": True,
                    "model": "jaredpalmer/kev-0.8b",
                    "device": "cuda",
                    "answers": {"urgent": {"type": "noul", "noul": 0.91}},
                    "latency_ms": 14.2,
                }
                return subprocess.CompletedProcess(cmd, 0, f"{JSON_SENTINEL}{json.dumps(payload)}\n", "")
            if "WhisperModel" in code:
                payload = {"ok": True, "text": "hello from colab gpu", "model": "large-v3-turbo", "device": "cuda"}
                return subprocess.CompletedProcess(cmd, 0, f"{JSON_SENTINEL}{json.dumps(payload)}\n", "")
            return subprocess.CompletedProcess(cmd, 0, "42\n", "")
        if "stop" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "[colab] Stopped session.\n", "")
        return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

    with patch("capri.colab_bridge.subprocess.run", side_effect=fake_run):
        started = bridge.start_session(gpu="L4")
        assert started["ok"] is True
        assert started["accelerator"] == "L4"
        assert bridge.is_session_active() is True

        usage = bridge.usage()
        assert usage["ok"] is True and "98.4" in usage["raw"]

        url = bridge.session_url()
        assert url["ok"] is True and url["url"].startswith("https://colab.research.google.com")

        # TTS RPC
        tts_res = bridge.synthesize_tts("Hey Maxi!", cfg)
        assert tts_res["ok"] is True
        assert tts_res["device"] == "cuda"
        assert len(tts_res["wav_bytes"]) > 100

        # Kev RPC
        kev_res = bridge.decide_kev({"msg": "deploy now"}, {"urgent": "Is this urgent?"}, cfg["kev"])
        assert kev_res["ok"] is True
        assert kev_res["answers"]["urgent"]["noul"] == 0.91

        # ASR RPC
        asr_res = bridge.transcribe_asr(_make_wav_bytes(), cfg)
        assert asr_res["ok"] is True
        assert asr_res["text"] == "hello from colab gpu"

        stopped = bridge.stop_session()
        assert stopped["ok"] is True
        assert bridge.is_session_active() is False


def test_colab_tts_falls_back_gracefully_when_unauthenticated(tmp_path: Path):
    colab_bridge.reset_colab_bridge()
    cfg = load_config()
    cfg["tts"] = "colab"
    cfg["tts_fallback"] = "system"
    cfg["use_voice_cache"] = False

    bridge = colab_bridge.get_colab_bridge(cfg)
    bridge._resolved_binary = "/usr/local/bin/colab"

    real_run = subprocess.run

    def fake_auth_fail(cmd, **kwargs):
        if cmd and "colab" in str(cmd[0]):
            return subprocess.CompletedProcess(cmd, 1, "", "Enter the authorization code: EOFError")
        return real_run(cmd, **kwargs)

    out_wav = tmp_path / "fallback.wav"
    with patch("subprocess.run", side_effect=fake_auth_fail):
        res = tts.speak("Colab fallback test.", cfg, output_path=out_wav)

    assert res["ok"] is True
    assert res["backend"] == "system"
    assert res["fallback_used"] is True
    assert out_wav.exists()
    assert bridge._in_cooldown() is True


def test_colab_kev_and_viewer_api_endpoints(tmp_path: Path):
    colab_bridge.reset_colab_bridge()
    cfg = load_config()
    cfg["llm_provider"] = "deterministic"
    cfg["tts"] = "system"
    cfg["tts_muted"] = True
    cfg["asr"] = "none"

    comp = CapriCompanion(cfg, db_path=str(tmp_path / "capri.sqlite"))
    comp.colab._resolved_binary = "/usr/local/bin/colab"

    def fake_run(cmd, **kwargs):
        if "new" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "[colab] Session READY.\n", "")
        if "usage" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "Balance: 100 CU\n", "")
        if "exec" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "gpu-ok\n", "")
        if "stop" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "[colab] Stopped.\n", "")
        return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

    viewer = ViewerServer(comp, cfg, port=0, native_audio=False)
    base = viewer.start()
    try:
        with patch("capri.colab_bridge.subprocess.run", side_effect=fake_run):
            st = requests.get(f"{base}/api/colab/status", timeout=5).json()
            assert st["ok"] is True
            assert st["summary"]["enabled"] is True

            started = requests.post(f"{base}/api/colab/start", json={"gpu": "T4"}, timeout=5).json()
            assert started["ok"] is True
            assert started["accelerator"] == "T4"

            # Kev is now ready because Colab session is active!
            assert kev_engine.is_ready(cfg) is True

            ran = requests.post(f"{base}/api/colab/exec", json={"code": "print('gpu-ok')"}, timeout=5).json()
            assert ran["ok"] is True
            assert "gpu-ok" in ran["stdout"]

            usage = requests.get(f"{base}/api/colab/usage", timeout=5).json()
            assert usage["ok"] is True and "100 CU" in usage["raw"]

            # Slash command through companion
            chat_res = comp.handle_input("/colab stop", speak_reply=False)
            assert chat_res["ok"] is True
            assert comp.colab.is_session_active() is False
    finally:
        viewer.stop()
        colab_bridge.reset_colab_bridge()


def test_colab_llm_preset_and_brain_provider(tmp_path: Path):
    from capri import llm

    colab_bridge.reset_colab_bridge()
    spec = colab_bridge.resolve_colab_llm_spec("qwen4-35b-a3b-abliterated")
    assert spec["repo_id"] == "huihui-ai/Huihui-Qwen4-35B-A3B-abliterated-GGUF"
    assert spec["quant"] == "IQ4_XS"

    custom = colab_bridge.resolve_colab_llm_spec("Abiray/Qwen3.5-9B-abliterated-GGUF:Q5_K_M")
    assert custom["repo_id"] == "Abiray/Qwen3.5-9B-abliterated-GGUF"
    assert custom["quant"] == "Q5_K_M"

    cfg = load_config()
    cfg["llm_provider"] = "colab_llm"
    cfg["model"] = "qwen4-35b-a3b-abliterated"
    cfg["llm_fallback_provider"] = ""
    bridge = colab_bridge.get_colab_bridge(cfg)
    bridge._resolved_binary = "/usr/local/bin/colab"

    chk = llm.check(cfg)
    assert chk["ok"] is True
    assert chk["provider"] == "colab_llm"
    assert "Huihui-Qwen4-35B-A3B-abliterated-GGUF" in chk["detail"]

    def fake_run(cmd, **kwargs):
        if "new" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "[colab] Session READY.\n", "")
        if "exec" in cmd:
            payload = {
                "ok": True,
                "reply": "[mood:mischievous] Uncensored Qwen4 online from Colab GPU, Maxi.",
                "thinking": "checking mood tag",
                "model": "qwen4-35b-a3b-abliterated",
                "repo_id": "huihui-ai/Huihui-Qwen4-35B-A3B-abliterated-GGUF",
                "quant": "IQ4_XS",
                "device": "NVIDIA L4",
                "vram_gb": 22.5,
                "tokens": 14,
                "elapsed": 0.42,
                "tok_per_sec": 33.3,
            }
            return subprocess.CompletedProcess(cmd, 0, f"{JSON_SENTINEL}{json.dumps(payload)}\n", "")
        return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

    try:
        with patch("capri.colab_bridge.subprocess.run", side_effect=fake_run):
            reply = llm.generate_reply(user_text="hello", cfg=cfg, history=[])
        assert reply["provider"] == "colab_llm"
        assert reply["model"] == "qwen4-35b-a3b-abliterated"
        assert reply["mood"] == "mischievous"
        assert "Uncensored Qwen4" in reply["text"]
        assert reply["device"] == "NVIDIA L4"
    finally:
        colab_bridge.reset_colab_bridge()
