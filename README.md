# Project Capricorn (CAPRI)

**An on-screen 3D anime AI companion and persistent cognitive construct that runs locally on your PC — with 100% free local voice, real-time VRM lip-sync, and an external bridge to T3 Code.**

> Inspired by and built on the MIT-licensed core concepts and sample avatar assets of [rayenfeng/riko_project](https://github.com/rayenfeng/riko_project) (Rayen Feng) and [three-vrm](https://github.com/pixiv/three-vrm) (pixiv Inc.), completely redesigned for Project Capricorn (CAPRI) with 100% local free defaults, full cognitive orchestration, and standalone external T3 Code integration.
>
> CAPRI is **not** built from or inside T3 Code. The earlier T3 Code fork is archived on the `legacy/t3code-fork` branch.

---

## What CAPRI Can Do

| Capability | Default | Optional Alternatives |
| --- | --- | --- |
| **3D Desktop Companion** | Native transparent always-on-top taskbar-perched desktop app (`pywebview`, no browser tab) rendering a custom 3D neon-green/black **CAPRI** construct (`character_files/capri_reference.jpg`) with live zigzag mouth lip-sync | Optional `.vrm` humanoid mode (`--avatar vrm`) using `character_files/sample_avatar.vrm` from `rayenfeng/riko_project` |
| **Brain (Sandboxed)** | **Claude Haiku via terminal CLI** (`claude -p --model haiku --tools ""`) — cannot touch files or run commands; ONLY chats and optionally prompts **T3 Code** | Local free **Ollama** (`--llm ollama`), LM Studio / `llama-server` (`openai_compat`), or offline deterministic mode |
| **Ears (Speech-to-Text)** | **Faster-Whisper** (`base.en`, local CPU `int8` or CUDA) — native desktop mic button, terminal push-to-talk, or hands-free VAD | Free Groq Whisper (`--asr groq`) or text-only (`--mode text`) |
| **Voice (Text-to-Speech)** | **Kokoro-82M ONNX** (100% local, free CPU neural voice) with automatic **System OS TTS** fallback and native speaker playback (no browser autoplay click needed) | Local **GPT-SoVITS** voice cloning (`character_files/main_sample.wav`) or free **Edge Neural TTS** (`--tts edge`) |
| **Cognitive Core** | **SOULKILLER** (11 Engrams, `REFLEX`→`COUNCIL`), **MIKOSHI** (6-tier SQLite memory), **BLACKWALL** (4 autonomy levels, budgets, audit log), 12-state Task Queue & Decision Queue | Everything persisted locally in `data/capri.sqlite` |
| **T3 Code Bridge** | Standalone external adapter (`capri/t3_bridge.py`) calling the official `t3` CLI (`t3 status`, `t3 thread list/show/start/send`, `t3 workflow list`) — the **only** real action CAPRI can trigger | Works alongside any installed T3 Code desktop app or server |

---

## Architecture

```mermaid
flowchart LR
    mic["🎙️ Voice / Text<br/>Browser Mic · PTT · VAD"] --> asr["👂 Ears<br/>Faster-Whisper (Local)"]
    asr --> core["🧠 CAPRI Companion<br/>SOULKILLER · MIKOSHI · BLACKWALL"]
    core <--> llm["🤖 Local Brain<br/>Ollama / llama.cpp"]
    core <--> t3["⚡ External T3 Code Bridge<br/>t3 CLI (threads & workflows)"]
    core --> db[("SQLite<br/>data/capri.sqlite")]
    core --> tts["🗣️ Local Voice<br/>Kokoro-82M / System / SoVITS"]
    tts --> avatar["💃 3D VRM Avatar<br/>Three.js + Multi-Viseme Lip-Sync<br/>Browser or Floating --overlay"]
```

---

## Quick Start (Zero Paid API Keys)

### 1. Prerequisites
- **[uv](https://docs.astral.sh/uv/)** (automatically manages Python 3.12 and dependencies)
- Optional for full open-ended local conversation: **[Ollama](https://ollama.com/)** (`ollama pull qwen2.5:3b`)
- Optional for coding agent dispatch: **[T3 Code](https://t3.codes/)** installed with the `t3` CLI on `PATH` or `~/.local/bin/t3`

### 2. Install & Verify
```bash
uv sync
uv run main.py --check
```

### 3. Run CAPRI
```bash
# Default: 3D avatar page + terminal push-to-talk (Enter to speak)
uv run main.py

# Web mode: use the on-screen mic button & chat bar in the browser
uv run main.py --mode web

# Hands-free voice activity detection
uv run main.py --mode vad

# Instant offline voice without downloading Kokoro (uses OS voice)
uv run main.py --mode web --tts system

# True floating transparent always-on-top desktop companion window
uv sync --extra overlay
uv run --extra overlay main.py --overlay
```

Open **http://127.0.0.1:8080**, click once to unlock browser audio, and talk or type. Press **`Cmd+Shift+K`** (macOS) or **`Ctrl+Shift+K`** (Windows/Linux) to toggle the **Relic Console**.

---

## Commands & T3 Code Interaction

Speak naturally or type in the on-screen chat bar:

- **`/capri status`** — autonomy level, queue count, pending decisions, T3 Code link
- **`/capri task <objective>`** — synthesize with SOULKILLER Engrams and queue for T3 Code
- **`/capri queue`** / **`/capri decisions`** / **`/capri continue`** — inspect & dispatch tasks
- **`/capri remember <fact>`** / **`/capri memory`** — store & recall persistent MIKOSHI memories
- **`/capri pause`** / **`/capri resume`** — BLACKWALL kill-switch
- **`/t3 status`** — check live external `t3` CLI connection
- **`/t3 threads`** — list active and recent T3 Code threads
- **`/t3 show <thread-id>`** — inspect a T3 Code thread's messages
- **`/t3 start <instruction>`** — launch a new T3 Code thread directly
- **`/t3 send <thread-id> <message>`** — send a follow-up message to a T3 Code thread
- **`/t3 workflows`** — inspect T3 Code durable workflow runs

---

## Customize CAPRI

Everything lives in [`character_config.yaml`](./character_config.yaml):
- **Avatar:** replace `vrm_model` with any `.vrm` file exported from [VRoid Studio](https://vroid.com/en/studio).
- **Personality:** edit `system_prompt` and `user_name`.
- **Voice:** switch `tts` between `kokoro`, `system`, `sovits`, and `edge`, or pick any Kokoro voice (`af_heart`, `af_bella`, `af_sky`, `jf_alpha`).
- **Brain:** switch `llm_provider` between `ollama`, `openai_compat` (LM Studio / `llama-server`), `t3`, or `deterministic`.
- **T3 Code target:** set `t3.default_project` to the workspace path you want CAPRI to orchestrate.

---

## Tests

```bash
uv run --extra dev pytest -v
```

---

## License

MIT License — see [`LICENSE`](./LICENSE).
