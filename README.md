# Project Capricorn (CAPRI)

**A standalone, full-screen click-through 3D desktop companion modeled on Capri (*Cyberpunk: Edgerunners 2*) — completely data-driven, modular via `.engram` / `.module` packs, voiced locally with Kokoro-82M voice blending, powered by sandboxed Claude Haiku CLI, and bridged externally to T3 Code.**

> Core desktop voice companion architecture adapted from [rayenfeng/riko_project](https://github.com/rayenfeng/riko_project) (MIT, Rayen Feng); visual rig styled after CD PROJEKT RED & Studio Trigger's official *Capri Cosplay Guide* (`character_files/references/`). CAPRI is completely standalone and **not** built from or inside T3 Code (`legacy/t3code-fork` holds the earlier fork).

---

## Highlights

- **Full-Body 3D Capri + Dedicated Interaction Animations** ([client/capri_rig.js](./client/capri_rig.js)):
  - Fine-grain white-speckled hot-pink polygonal hair with electric-purple rim outlines & floating shards, spiky black bangs, neon-green V-visor, sparkling winged cyan anime eyes + cheeky X-wink + Page-7 Soulkiller multi-eye glitch burst, audio-synced white `▽` smile / fang grin / zigzag mouth, asymmetric green/pink/black hourglass body, pinstripe hip wrap, stiletto heels, and floating leg shards.
  - **Walks onto the screen from the right** on startup and settles onto your taskbar edge.
  - **True click-through** transparent desktop overlay: empty space passes clicks straight to your apps behind Capri.
  - **Grab & drag Capri by her hands or arms** anywhere across your monitor with dangling pendulum physics and a gravity spring landing.
  - **Zero visible menu clutter**: only her spoken bubble appears when she talks (auto-fading after `speech_fade_seconds`); **click her head** to open/close the Console & Kit Creation Dev Menu.
- **100% Data-Driven Config & Language Packs**:
  - Settings: [`config/app.yaml`](./config/app.yaml), [`config/character.yaml`](./config/character.yaml), [`config/animations.yaml`](./config/animations.yaml).
  - Languages: [`lang/en.yaml`](./lang/en.yaml) and [`lang/sv.yaml`](./lang/sv.yaml) (hot-switchable in the Config tab; zero hardcoded UI or reply messages).
- **Unlimited Modular `.engram` & `.module` Packs (`engrams/`, `modules/` → `.runtime/`)**:
  - Plug-in zip archives in `engrams/*.engram` (all 11 CAPRI Engrams included) and `modules/*.module` (e.g. `desk-vibes.module`) automatically unpack to `.runtime/<id>/` at startup.
  - Attach any Python script, skill, slash command, lifecycle hook (`on_boot`, `on_command`, `on_message`, `on_idle`, `on_t3_event`), or language overlay—no capability limits once enabled via the per-kit BLACKWALL toggle in the **Kit Dev** tab.
- **Sandboxed Claude Haiku CLI + External T3 Code Bridge**:
  - Default chat runs `claude -p --model haiku --tools "" --no-session-persistence` so base conversation never touches files or runs shell commands—only prompts T3 Code via [`capri/t3_bridge.py`](./capri/t3_bridge.py) (`t3` CLI). Also supports local free Ollama, LM Studio/`llama-server`, and deterministic offline fallback.
- **100% Local Free Voice & Ears**:
  - **Ears:** Faster-Whisper (`base.en`, CPU `int8` or CUDA) via native desktop mic, terminal PTT, or VAD.
  - **Voice:** Kokoro-82M ONNX linear voice blend (`af_bella` + `af_sky` + `af_nova`, speed `1.13`) played natively on speakers with 30 fps frame-synced lip-sync, plus System OS TTS fallback, GPT-SoVITS voice cloning, and optional Edge TTS.

---

## Quick Start

```bash
uv sync
uv run main.py --check
uv run main.py                   # Full-screen transparent click-through desktop companion
uv run --extra dev pytest -v     # Run full test suite (19 tests)
```

Double-click `launchers/Project Capricorn (CAPRI).command` from Finder on macOS to launch Capri directly onto your taskbar.

---

## License

MIT License — see [`LICENSE`](./LICENSE).
