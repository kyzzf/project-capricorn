"""Project Capricorn (CAPRI) — Standalone On-Screen 3D Desktop Companion.

Sits directly on your desktop / taskbar as a transparent native window (no browser tab needed).
Talk or type -> local Faster-Whisper ears -> Claude Haiku via terminal CLI (zero file/shell tools) ->
local voice + lip-synced 3D CAPRI construct -> prompts T3 Code externally when you ask.

Usage:
  uv run main.py                   # Native transparent taskbar-perched desktop companion [default]
  uv run main.py --mode ptt        # Terminal push-to-talk + desktop/web avatar
  uv run main.py --mode vad        # Hands-free voice activity detection
  uv run main.py --mode text       # Terminal text chat + avatar
  uv run main.py --mode web        # Browser-only server mode (http://127.0.0.1:8080)
  uv run main.py --check           # Print setup diagnostics and exit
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
    parser = argparse.ArgumentParser(description="Project Capricorn (CAPRI) — Standalone On-Screen 3D Desktop Companion.")
    parser.add_argument(
        "--mode",
        choices=["desktop", "ptt", "vad", "web", "text"],
        default="desktop",
        help="Run mode (default: desktop transparent taskbar companion)",
    )
    parser.add_argument("--overlay", action="store_true", help="Alias for --mode desktop")
    parser.add_argument("--avatar", choices=["capri_3d", "vrm"], help="Override avatar renderer")
    parser.add_argument("--asr", choices=["local", "groq", "none"], help="Override speech-to-text backend")
    parser.add_argument("--tts", choices=["kokoro", "system", "sovits", "edge"], help="Override text-to-speech backend")
    parser.add_argument("--llm", choices=["claude_cli", "ollama", "openai_compat", "t3", "deterministic"], help="Override LLM backend")
    parser.add_argument("--model", help="Override model name (e.g. haiku, qwen2.5:3b)")
    parser.add_argument("--port", type=int, help="Override local server port (default 8080)")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser window in web/ptt/text modes")
    parser.add_argument("--check", action="store_true", help="Print setup diagnostics and exit")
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
    if args.model:
        cfg["model"] = args.model

    companion = CapriCompanion(cfg)
    diag = companion.diagnostics(eager_asr=(mode in ("ptt", "vad") and not args.check))
    _print_diagnostics(diag)

    if args.check:
        sys.exit(0 if diag["avatar"]["ok"] else 1)

    use_native_audio = (mode == "desktop") and bool(cfg.get("overlay", {}).get("native_audio", True))
    viewer = ViewerServer(companion, cfg, port=args.port, native_audio=use_native_audio)
    url = viewer.start()
    companion.set_speech_callback(
        lambda wav_path, mood, subtitle: viewer.enqueue_clip(
            wav_path, mood=mood, subtitle=subtitle, wait_for_done=(mode in ("ptt", "vad"))
        )
    )

    print(f"[capri] Companion server ready on {url} (mode: {mode}, brain: {cfg['llm_provider']}/{cfg['model']})")

    if mode == "desktop":
        print("[capri] Launching native transparent taskbar-perched CAPRI companion...")
        launch_overlay(url, cfg)
        viewer.stop()
        return

    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    if mode == "web":
        print("[capri] Running in web mode. Press Ctrl+C to quit.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\nCAPRI offline.")
            viewer.stop()
            return

    if mode == "text":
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

    print(f"[capri] Voice mode ({mode}) active. Ctrl+C to quit.")
    while True:
        try:
            companion.set_avatar_state("listening", mood="surprised", subtitle="Listening...")
            recording = asr.record_vad(cfg) if mode == "vad" else asr.record_push_to_talk()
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
