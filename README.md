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
  - Default chat runs `claude -p --model haiku --tools "" --no-session-persistence` so base conversation never touches files or runs shell commands—only prompts T3 Code via [`capri/t3_bridge.py`](./capri/t3_bridge.py) (`t3` CLI). Also supports local free Ollama, LM Studio/`llama-server`, **AirLLM local layer-streaming**, and deterministic offline fallback.
- **AirLLM Local Layer-Streaming (`kyzzf/airllm-local`)**:
  - Dedicated **AirLLM** tab in Capri's head-click Relic Console + `/airllm` commands + `provider: airllm` brain toggle.
  - Connect directly to an existing `airllm-local` repo & `.venv` (reusing split 4-bit shards and HF cache without heavy-ML bloat in CAPRI's core `.venv`), run CAPRI's built-in low-RAM 4-bit safetensors stream-splitter (`--prepare`), or bridge across machines (e.g., macOS CAPRI -> Windows RTX 3080 over Tailscale) using `python -m capri.airllm_worker --serve --host 0.0.0.0 --port 8099`.
  - Built-in presets (`deepseek-r1-32b`, `deepseek-r1-70b`, `qwen3-32b`, `qwen3-30b-a3b`) plus custom Hugging Face repo IDs, with automatic `<think>...</think>` stripping for Capri chat and TTS.
- **100% Local Free Voice & Ears**:
  - **Ears:** Faster-Whisper (`base.en`, CPU `int8` or CUDA) via native desktop mic, terminal PTT, or VAD.
  - **Voice:** Kokoro-82M ONNX linear voice blend (`af_bella` + `af_sky` + `af_nova`, speed `1.13`) played natively on speakers with 30 fps frame-synced lip-sync, plus System OS TTS fallback, GPT-SoVITS voice cloning, and optional Edge TTS.

---

## Quick Start (Windows, macOS & Linux)

```bash
uv sync
uv run main.py --check
uv run main.py                   # Transparent click-through desktop companion
uv run --extra dev pytest -v     # Run full test suite
```

### AirLLM Setup (Local GPU & Remote Host)

- **Baseline + Colab:** Run `uv sync` and `uv run main.py --check` (`uv sync --extra airllm` only if not reusing an existing `airllm-local` `.venv`). For Google Colab GPU offload, run `colab sessions` once in a terminal to sign in.
- **Local GPU (reusing `kyzzf/airllm-local`):** Click Capri's head → **AirLLM**, set **airllm-local repo path** (e.g. `M:\airllm-local` or `<path-to-airllm-local>`) and click **Save Settings** → **Detect / Probe** (or set `AIRLLM_LOCAL_DIR` in `.env`). Use **Prepare (Split)** (`/airllm prepare <model> 4bit`) if shards aren't downloaded yet, then **Connect / Load** (`/airllm connect <model>`) and optionally **Use as Capri Brain** (`/airllm use <model>`). Toggle **Low-VRAM mode** (`low_vram: true`) when sharing VRAM with other apps.
- **Remote GPU host (cross-machine / Tailscale):** On the GPU host, start the worker server (`<airllm-venv-python> -m capri.airllm_worker --serve --host 0.0.0.0 --port 8099 --repo-path <path-to-airllm-local>`, optionally setting `AIRLLM_API_KEY` for Bearer auth). On the client machine, open **AirLLM**, switch **Connection mode** to **Remote HTTP worker**, enter `http://<gpu-host>:8099` (plus matching `AIRLLM_API_KEY` in `.env` if enabled), then click **Save Settings** → **Detect / Probe** → **Connect / Load**.

### Platform Launchers & Notes

- **Windows 10 / 11:**
  - Double-click [`launch_windows.bat`](./launch_windows.bat) (background, no terminal window) or run `.\launch_windows.ps1` in PowerShell for live logs.
  - Uses Edge WebView2 (`pywebview`) with Win32 `WS_EX_LAYERED` + 30Hz `WS_EX_TRANSPARENT` DPI-aware click-through, `winsound` / `sounddevice` native audio, `CREATE_NO_WINDOW` subprocess execution, and auto-detects `claude.exe`/`claude.cmd` + `t3.exe`/`t3.cmd`.
  - Requires Microsoft Edge WebView2 Runtime (pre-installed on Windows 11 and modern Windows 10).
- **macOS (Apple Silicon & Intel x86_64):**
  - Double-click [`launch_macos.command`](./launch_macos.command) (or `launchers/Project Capricorn (CAPRI).command` in the vault).
  - Uses Cocoa AppKit main-thread `NSRunLoop.mainRunLoop()` 30Hz `setIgnoresMouseEvents_` click-through and `afplay` native audio.
- **Linux (X11 & Wayland):**
  - Run `./launch_linux.sh`.
  - For true compositor-level click-through via GTK3 + WebKitGTK (`input_shape_combine_region`), install system GTK/WebKitGTK Python bindings (e.g. Debian/Ubuntu: `sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 python3-cairo espeak-ng`). If GTK/cairo input-shape is unavailable, CAPRI automatically falls back to a safe bottom-right corner overlay window so desktop clicks are never blocked.

---

## License

MIT License — see [`LICENSE`](./LICENSE).
