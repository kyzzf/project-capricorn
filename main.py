"""Project Capricorn (CAPRI) — Standalone On-Screen Anime AI Companion.

Talk out loud or type. She hears you locally (Faster-Whisper), thinks locally (Ollama + SOULKILLER
Engrams + MIKOSHI memory + BLACKWALL guardrails), interacts externally with T3 Code via the `t3` CLI,
speaks locally (Kokoro-82M ONNX / System OS TTS / GPT-SoVITS), and lip-syncs on a 3D VRM avatar.

Usage:
  uv run main.py                   # Push-to-talk terminal + 3D avatar web stage
  uv run main.py --mode vad        # Hands-free voice activity detection + 3D avatar
  uv run main.py --mode web        # Web / browser mic & chat mode (no terminal mic needed)
  uv run main.py --mode text       # Terminal text chat + 3D avatar
  uv run main.py --overlay         # Native floating always-on-top transparent window (requires --extra overlay)
  uv run main.py --check           # Run setup diagnostics and exit
"""
from __future__ import annotations

import argparse
import sys
import time
import webbrowser

from capri import asr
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
    parser = argparse.ArgumentParser(description="Project Capricorn (CAPRI) — Standalone On-Screen Anime AI Companion.")
    parser.add_argument("--mode", choices=["ptt", "vad", "web", "text"], default="ptt", help="Interaction loop mode")
    parser.add_argument("--overlay", action="store_true", help="Launch as a floating transparent desktop overlay window")
    parser.add_argument("--asr", choices=["local", "groq", "none"], help="Override speech-to-text backend")
    parser.add_argument("--tts", choices=["kokoro", "system", "sovits", "edge"], help="Override text-to-speech backend")
    parser.add_argument("--llm", choices=["ollama", "openai_compat", "t3", "deterministic"], help="Override LLM backend")
    parser.add_argument("--model", help="Override local LLM model name (e.g. qwen2.5:3b)")
    parser.add_argument("--port", type=int, help="Override local web server port (default 8080)")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser window")
    parser.add_argument("--check", action="store_true", help="Print setup diagnostics and exit")
    args = parser.parse_args()

    cfg = load_config()
    if args.asr:
        cfg["asr"] = args.asr
    if args.tts:
        cfg["tts"] = args.tts
    if args.llm:
        cfg["llm_provider"] = args.llm
    if args.model:
        cfg["model"] = args.model
    if args.mode in ("text", "web") and not args.asr:
        # Don't block startup loading Whisper until voice is actually used
        pass

    companion = CapriCompanion(cfg)
    diag = companion.diagnostics(eager_asr=(args.mode in ("ptt", "vad") and not args.check))
    _print_diagnostics(diag)

    if args.check:
        sys.exit(0 if diag["avatar"]["ok"] else 1)

    viewer = ViewerServer(companion, cfg, port=args.port)
    url = viewer.start()
    companion.set_speech_callback(
        lambda wav_path, mood, subtitle: viewer.enqueue_clip(
            wav_path, mood=mood, subtitle=subtitle, wait_for_done=(args.mode in ("ptt", "vad"))
        )
    )

    print(f"[viewer] CAPRI 3D companion stage: {url}")
    print("[viewer] Click once on the avatar page to unlock browser audio. Press Cmd/Ctrl+Shift+K for the Relic Console.")

    if args.overlay:
        launch_overlay(url, cfg)
        viewer.stop()
        return

    if cfg.get("viewer", {}).get("auto_open_browser", True) and not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    if args.mode == "web":
        print("[capri] Running in web mode (use the on-screen mic or chat bar). Press Ctrl+C to quit.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\nCAPRI offline.")
            viewer.stop()
            return

    if args.mode == "text":
        print("[capri] Text mode ready. Type a message, /capri ..., or /t3 ... (Ctrl+C to quit).")
        while True:
            try:
                user_text = input("\nYou: ").strip()
                if not user_text:
                    continue
                res = companion.handle_input(user_text, speak_reply=True, source="terminal")
                print(f"CAPRI [{res.get('mood', 'neutral')}]: {res.get('reply')}")
            except (KeyboardInterrupt, EOFError):
                print("\nCAPRI offline.")
                viewer.stop()
                return

    # Voice loop: push-to-talk (ptt) or hands-free (vad)
    print(f"[capri] Voice mode ({args.mode}) active. Ctrl+C to quit.")
    while True:
        try:
            companion.set_avatar_state("listening", mood="relaxed", subtitle="Listening...")
            recording = asr.record_vad(cfg) if args.mode == "vad" else asr.record_push_to_talk()
            if not recording:
                continue
            res = companion.handle_voice_wav(recording, speak_reply=True)
            if not res.get("ok"):
                print(f"[capri] {res.get('error')}")
                continue
            print(f"You:   {res.get('transcript')}")
            print(f"CAPRI: {res.get('reply')}")
        except (KeyboardInterrupt, EOFError):
            print("\nCAPRI offline.")
            viewer.stop()
            return
        except Exception as exc:
            print(f"[error] {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
