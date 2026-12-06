"""Tests for CAPRI pipeline: config, mood & T3-action parsing, Claude Haiku CLI sandbox, local TTS, and lip-sync envelope."""
from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import soundfile as sf

from capri import llm, tts
from capri.config import load_config, resolve_path
from capri.viewer import compute_lip_envelope


def test_config_and_assets_exist():
    cfg = load_config()
    assert cfg["name"] == "Capri"
    assert cfg["llm_provider"] == "agy_cli"
    assert cfg["model"] == "gemini-4-hydrogen-low"
    assert cfg["llm_fallback_provider"] == "claude_cli"
    assert cfg["llm_fallback_model"] == "haiku"
    assert cfg["avatar_mode"] == "capri_3d"
    assert resolve_path(cfg["reference_image"]).exists()
    assert resolve_path(cfg["vrm_model"]).exists()
    assert resolve_path(cfg["sovits"]["ref_audio_path"]).exists()


def test_mood_and_t3_action_parsing():
    mood, text = llm.parse_mood_reply("[mood:happy] Ready when you are, Maxi. [t3:start Fix the navbar spacing]")
    assert mood == "happy"
    clean, action = llm.parse_t3_action(text)
    assert clean == "Ready when you are, Maxi."
    assert action == {"action": "start", "arg": "Fix the navbar spacing"}

    clean2, action2 = llm.parse_t3_action("Just hanging out on your taskbar.")
    assert clean2 == "Just hanging out on your taskbar."
    assert action2 is None


def test_claude_cli_uses_haiku_and_zero_tools():
    cfg = load_config()
    cfg["llm_provider"] = "claude_cli"
    cfg["model"] = "haiku"
    fake_proc = subprocess.CompletedProcess(
        args=["claude"],
        returncode=0,
        stdout="[mood:happy] Perched on the Dock and ready. [t3:threads]",
        stderr="",
    )
    with patch("capri.llm.find_claude_binary", return_value="/Users/Black/.local/bin/claude"):
        with patch("subprocess.run", return_value=fake_proc) as run_mock:
            res = llm.generate_reply(user_text="check my t3 threads", cfg=cfg, history=[])
            assert res["fallback"] is False
            assert res["provider"] == "claude_cli"
            assert res["mood"] == "happy"
            assert res["t3_action"] == {"action": "threads", "arg": ""}
            cmd = run_mock.call_args[0][0]
            kwargs = run_mock.call_args[1]
            assert "--model" in cmd and "haiku" in cmd
            assert "--tools" in cmd and "" in cmd
            assert "--no-session-persistence" in cmd
            assert kwargs.get("encoding") == "utf-8"
            assert "check my t3 threads" in (kwargs.get("input") or "")

    # Windows .cmd shim collapses system-prompt newlines so cmd.exe does not truncate argv
    with patch("capri.llm.find_claude_binary", return_value=r"C:\Users\Maxi\AppData\Roaming\npm\claude.cmd"):
        with patch("subprocess.run", return_value=fake_proc) as run_mock:
            res_win = llm.generate_reply(user_text="hi", cfg=cfg, history=[])
            assert res_win["fallback"] is False
            win_cmd = run_mock.call_args[0][0]
            sys_idx = win_cmd.index("--system-prompt")
            assert "\n" not in win_cmd[sys_idx + 1]


def test_claude_cli_falls_back_to_gemini_4_hydrogen_via_agy():
    cfg = load_config()
    cfg["llm_provider"] = "claude_cli"
    cfg["model"] = "haiku"
    cfg["llm_fallback_provider"] = "agy_cli"
    cfg["llm_fallback_model"] = "gemini-4-hydrogen-low"

    fail_claude = subprocess.CompletedProcess(args=["claude"], returncode=1, stdout="", stderr="rate limited")
    ok_agy = subprocess.CompletedProcess(
        args=["agy"],
        returncode=0,
        stdout="[mood:mischievous] Haiku bailed, so Hydrogen stepped in, Maxi.",
        stderr="",
    )

    with patch("capri.llm.find_claude_binary", return_value="/usr/local/bin/claude"):
        with patch("capri.llm.find_agy_binary", return_value=r"C:\Users\Maxi\AppData\Local\agy\bin\agy.exe"):
            with patch("subprocess.run", side_effect=[fail_claude, ok_agy]) as run_mock:
                res = llm.generate_reply(user_text="status check", cfg=cfg, history=[])
                assert res["fallback"] is False
                assert res["provider"] == "agy_cli"
                assert res["model"] == "gemini-4-hydrogen-low"
                assert res["fallback_from"] == "claude_cli"
                assert res["mood"] == "mischievous"
                assert "Hydrogen stepped in" in res["text"]
                agy_cmd = run_mock.call_args_list[1][0][0]
                assert "--model" in agy_cmd and "gemini-4-hydrogen-low" in agy_cmd
                assert "--disable-slash-commands" in agy_cmd
                assert "--settings" in agy_cmd and "-p" in agy_cmd


def test_agy_default_prefers_hydrogen_and_falls_back_to_haiku():
    cfg = load_config()
    assert cfg["llm_provider"] == "agy_cli"
    assert cfg["model"] == "gemini-4-hydrogen-low"
    assert cfg["llm_fallback_provider"] == "claude_cli"
    assert cfg["llm_fallback_model"] == "haiku"

    fail_agy = subprocess.CompletedProcess(args=["agy"], returncode=1, stdout="", stderr="agy offline")
    ok_claude = subprocess.CompletedProcess(
        args=["claude"],
        returncode=0,
        stdout="[mood:happy] Hydrogen blinked, so Haiku caught it, Maxi.",
        stderr="",
    )

    with patch("capri.llm.find_agy_binary", return_value=r"C:\Users\Maxi\AppData\Local\agy\bin\agy.exe"):
        with patch("capri.llm.find_claude_binary", return_value="/usr/local/bin/claude"):
            with patch("subprocess.run", side_effect=[fail_agy, ok_claude]) as run_mock:
                res = llm.generate_reply(user_text="status check", cfg=cfg, history=[])
                assert res["fallback"] is False
                assert res["provider"] == "claude_cli"
                assert res["model"] == "haiku"
                assert res["fallback_from"] == "agy_cli"
                assert res["mood"] == "happy"
                assert "Haiku caught it" in res["text"]
                claude_cmd = run_mock.call_args_list[1][0][0]
                assert "--model" in claude_cmd and "haiku" in claude_cmd


def test_llm_graceful_local_fallback():
    cfg = load_config()
    cfg["language"] = "en"
    cfg["llm_provider"] = "ollama"
    cfg["ollama"]["url"] = "http://127.0.0.1:59999"
    res = llm.generate_reply(user_text="Hey CAPRI!", cfg=cfg, history=[])
    assert res["fallback"] is True
    assert res["mood"] == "happy"
    assert "taskbar" in res["text"].lower() or "capri" in res["text"].lower()


def test_system_tts_renders_real_wav_and_envelope(tmp_path: Path):
    cfg = load_config()
    cfg["tts"] = "system"
    out_wav = tmp_path / "test_voice.wav"
    res = tts.speak("Project Capricorn taskbar check.", cfg, output_path=out_wav)
    assert res["ok"] is True
    assert res["backend"] == "system"
    assert out_wav.exists()
    info = sf.info(out_wav)
    assert info.frames > 0
    assert info.duration > 0.3

    env, dur = compute_lip_envelope(out_wav, fps=30)
    assert dur > 0.3
    assert len(env) >= 10
    assert max(env) > 0.2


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


def test_on_demand_screen_vision_trigger_and_streaming_tag_strip():
    from capri import vision

    cfg = load_config()
    cfg["vision"] = {"enabled": True, "auto_detect": True}
    # Normal chat must NOT trigger screen capture
    assert vision.needs_screen_vision("Hey Capri, how are you?", cfg) is False
    assert vision.needs_screen_vision("Tell me a joke about netrunners", cfg) is False
    # Explicit screen questions (EN + SV) and /see MUST trigger screen capture
    assert vision.needs_screen_vision("What's on my screen right now?", cfg) is True
    assert vision.needs_screen_vision("Can you see this error?", cfg) is True
    assert vision.needs_screen_vision("Vad är på min skärm?", cfg) is True
    assert vision.needs_screen_vision("/see explain this", cfg) is True
    assert vision.strip_see_command("/see explain this") == "explain this"
    # Disabled vision never triggers
    cfg["vision"]["enabled"] = False
    assert vision.needs_screen_vision("What's on my screen?", cfg, force=True) is False

    # Streaming tag cleaner hides complete and incomplete mood/anim tags
    assert llm._strip_streaming_tags("[mood:hap") == ""
    assert llm._strip_streaming_tags("[mood:happy] [anim:wave] Hey Maxi!") == "Hey Maxi!"


def test_fast_replies_filter_and_instant_voice_cache(tmp_path: Path):
    import numpy as np

    from capri import fast_replies, voice_cache
    from capri.companion import CapriCompanion
    from capri.i18n import LanguagePack

    i18n = LanguagePack("lang", locale="en")
    # Basic standalone prompts hit the 0ms fast-reply filter
    for sample, expected_cat in [
        ("hey", "greeting"),
        ("hi!", "greeting"),
        ("hello capri", "greeting"),
        ("heyyyyy~", "greeting"),
        ("hey wassup?", "wassup"),
        ("whats up", "wassup"),
        ("how are you?", "how_are_you"),
        ("thanks capri!", "thanks"),
        ("bye", "bye"),
        ("gm", "good_morning"),
        ("good night", "good_night"),
        ("lol", "laugh"),
        ("who are you?", "who_are_you"),
        ("test", "test"),
        ("testing 1 2 3", "test"),
        ("can you control t3", "t3_capability"),
        ("can you control t3 code?", "t3_capability"),
    ]:
        hit = fast_replies.match_fast_reply(sample, i18n, user_name="Maxi", enabled=True)
        assert hit is not None, f"Expected fast hit for {sample!r}"
        assert hit["category"] == expected_cat
        assert hit["reply"]

    # Real questions, multi-part prompts, and slash commands must NOT be intercepted
    for real_prompt in [
        "Hey Capri, can you debug my Python script?",
        "What's on my screen right now?",
        "Explain how TCP congestion control works",
        "/capri status",
        "hi please fix the navbar CSS",
    ]:
        assert fast_replies.match_fast_reply(real_prompt, i18n, user_name="Maxi", enabled=True) is None

    # Disabled toggle skips fast replies
    assert fast_replies.match_fast_reply("hey", i18n, user_name="Maxi", enabled=False) is None

    # Pre-cached WAV serves instantly without touching the TTS synthesis engine
    cfg = load_config()
    cfg["tts"] = "chatterbox"
    cfg["voice_cache_dir"] = str(tmp_path / "vcache")
    cfg["use_voice_cache"] = True
    sample_line = "Heya Maxi~ Made myself comfortable on your taskbar."
    cached_dest = voice_cache.cache_path_for(sample_line, cfg)
    cached_dest.parent.mkdir(parents=True, exist_ok=True)
    sf.write(cached_dest, np.zeros(24000, dtype=np.float32), 24000, format="WAV")

    out_wav = tmp_path / "served.wav"
    with patch("capri.tts._render_backend", side_effect=AssertionError("Should hit cache, not synthesize")):
        res = tts.speak(sample_line, cfg, output_path=out_wav)
        assert res["ok"] is True
        assert res["cached"] is True
        assert res["duration"] == 1.0
        assert out_wav.exists()

    # Companion short-circuits "hey capri" without invoking llm.generate_reply
    comp = CapriCompanion(cfg, db_path=str(tmp_path / "fast.sqlite"))
    try:
        with patch("capri.llm.generate_reply", side_effect=AssertionError("Fast reply should bypass LLM")):
            out = comp.handle_input("hey capri", speak_reply=False)
            assert out["ok"] is True
            assert out["fast_reply"] is True
            assert out["reply"]
    finally:
        comp.store.close()
