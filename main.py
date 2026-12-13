"""Project Capricorn (CAPRI) — Standalone Full-Body 3D Desktop Companion.

Runs as a full-screen transparent click-through desktop companion (not inside a web browser).
Capri walks onto your taskbar from the right on start, hangs out with full-body animations,
drags by her hands/arms with dangling physics, opens her hidden Console & Kit Dev Menu when
you click her head, talks through Claude Haiku CLI + Kokoro blended voice, runs unlimited
modular `.engram` / `.module` packs in `.runtime/`, and prompts T3 Code externally.
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser

from capri import asr, kev_engine, tts
from capri.companion import CapriCompanion
from capri.config import load_config
from capri.overlay import launch_overlay
from capri.viewer import ViewerServer


def _print_diagnostics(diag: dict) -> None:
    print("\n=== Project Capricorn (CAPRI) — System Check ===")
    for name, info in diag.items():
        status = "OK" if info.get("ok") else "WARN"
        detail = info.get("detail") or info.get("summary") or info.get("path") or ""
        print(f"  [{status:4s}] {name:8s}: {detail}")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Project Capricorn (CAPRI) — Standalone 3D Desktop Companion.")
    parser.add_argument("--mode", choices=["desktop", "ptt", "vad", "web", "text"], default="desktop")
    parser.add_argument("--overlay", action="store_true", help="Alias for --mode desktop")
    parser.add_argument("--avatar", choices=["capri_3d", "vrm"], help="Override avatar renderer")
    parser.add_argument("--asr", choices=["colab", "local", "groq", "none"], help="Override STT backend")
    parser.add_argument("--tts", choices=["colab", "chatterbox", "kokoro", "system", "sovits", "edge"], help="Override TTS backend")
    parser.add_argument("--llm", choices=["claude_cli", "agy_cli", "ollama", "openai_compat", "airllm", "t3", "deterministic"], help="Override LLM")
    parser.add_argument("--kev", choices=["colab", "auto", "local", "http", "off"], help="Override Kev System One decision engine mode")
    parser.add_argument("--compute", choices=["colab", "local"], help="Override heavy-lifting compute backend (default: colab)")
    parser.add_argument("--colab-gpu", choices=["L4", "T4", "A100", "H100", "G4", "none"], help="Override Google Colab GPU accelerator")
    parser.add_argument("--model", help="Override model name (e.g. haiku, qwen2.5:3b, deepseek-r1-32b)")
    parser.add_argument("--lang", help="Override locale (e.g. en, sv)")
    parser.add_argument("--port", type=int, help="Override local server port (default 8080)")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-greeting", action="store_true", help="Skip spoken walk-in greeting")
    parser.add_argument("--check", action="store_true", help="Run setup diagnostics and exit")
    args = parser.parse_args()

    mode = "desktop" if args.overlay else args.mode
    cfg = load_config()
    if args.avatar:
        cfg["avatar_mode"] = args.avatar
    if args.asr:
        cfg["asr"] = args.asr
    if args.tts:
        cfg["tts"] = args.tts
    if args.llm:
        cfg["llm_provider"] = args.llm
    if args.kev:
        cfg.setdefault("kev", {})["mode"] = args.kev
    if args.compute:
        cfg["compute_backend"] = args.compute
        cfg.setdefault("colab", {})["enabled"] = (args.compute == "colab")
        if args.compute == "local":
            if cfg.get("tts") == "colab":
                cfg["tts"] = "chatterbox"
            if cfg.get("asr") == "colab":
                cfg["asr"] = "local"
            if cfg.get("kev", {}).get("mode") == "colab":
                cfg["kev"]["mode"] = "auto"
    if args.colab_gpu:
        cfg.setdefault("colab", {})["gpu"] = args.colab_gpu
    if args.model:
        cfg["model"] = args.model
    if args.lang:
        cfg["language"] = args.lang

    companion = CapriCompanion(cfg)
    diag = companion.diagnostics(eager_asr=(mode in ("ptt", "vad") and not args.check))
    _print_diagnostics(diag)

    if args.check:
        sys.exit(0 if diag["avatar"]["ok"] else 1)

    use_native_audio = (mode == "desktop") and bool(cfg.get("overlay", {}).get("native_audio", True))
    viewer = ViewerServer(companion, cfg, port=args.port, native_audio=use_native_audio)
    url = viewer.start()
    companion.set_speech_callback(
        lambda wav_path, mood, subtitle, anim=None: viewer.enqueue_clip(
            wav_path, mood=mood, subtitle=subtitle, animation=anim, wait_for_done=(mode in ("ptt", "vad"))
        )
    )

    print(f"[capri] Ready on {url} (mode={mode}, brain={cfg['llm_provider']}/{cfg['model']}, locale={companion.i18n.locale})")
    if mode in ("desktop", "web"):
        tts.prewarm_async(cfg)
        kev_engine.prewarm_async(cfg, delay_seconds=1.5)

    if mode == "desktop":
        if not args.no_greeting:
            def _delayed_greeting():
                time.sleep(2.4)  # Let Capri walk onto the taskbar first, then speak!
                line = companion.i18n.t("replies.greeting_walk_in", user_name=cfg.get("user_name", "Maxi"))
                companion.speak_line(line, mood="happy", animation="wave")
            threading.Thread(target=_delayed_greeting, daemon=True).start()

        launch_overlay(url, cfg)
        viewer.stop()
        return

    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    if mode == "web":
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            viewer.stop()
            return

    if mode == "text":
        while True:
            try:
                user_text = input("\nYou: ").strip()
                if not user_text:
                    continue
                res = companion.handle_input(user_text, speak_reply=True, source="terminal")
                print(f"Capri [{res.get('mood')}]: {res.get('reply')}")
            except (KeyboardInterrupt, EOFError):
                viewer.stop()
                return

    while True:
        try:
            companion.set_avatar_state("listening", mood="surprised", subtitle=companion.i18n.t("ui.listening"), animation="listening")
            recording = asr.record_vad(cfg) if mode == "vad" else asr.record_push_to_talk()
            if not recording:
                continue
            res = companion.handle_voice_wav(recording, speak_reply=True)
            if not res.get("ok"):
                print(f"[capri] {res.get('error')}")
                continue
            print(f"You:   {res.get('transcript')}")
            print(f"Capri: {res.get('reply')}")
        except (KeyboardInterrupt, EOFError):
            viewer.stop()
            return
        except Exception as exc:
            print(f"[error] {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
