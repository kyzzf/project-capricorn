"""CAPRI's Voice — 100% local free TTS: Chatterbox Turbo (Capri LoRA + GPU) -> Kokoro-82M -> System fallback."""
from __future__ import annotations

import asyncio
import io
import json
import platform
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

import numpy as np
import requests
import soundfile as sf

from capri.config import ROOT, resolve_path

VOICE_FILE = ROOT / "client" / "audio" / "capri.wav"

_kokoro_instance: Any = None
_kokoro_paths: tuple[str, str] | None = None
_chatterbox_instance: Any = None
_chatterbox_key: tuple[str, str, str, str] | None = None
_chatterbox_lock = threading.Lock()
_prewarm_started = False


def prewarm_async(cfg: dict[str, Any]) -> None:
    """Load the active TTS model onto GPU/CPU in a background thread so the first spoken reply is fast."""
    global _prewarm_started
    if _prewarm_started or cfg.get("tts_muted", False):
        return
    backend = str(cfg.get("tts", "kokoro")).lower()
    if backend not in ("chatterbox", "kokoro"):
        return
    _prewarm_started = True

    def _worker() -> None:
        try:
            if backend == "chatterbox":
                with _chatterbox_lock:
                    _ensure_chatterbox(cfg)
            elif backend == "kokoro":
                _ensure_kokoro(cfg)
        except Exception as exc:
            print(f"[tts] background prewarm skipped ({exc})", flush=True)

    threading.Thread(target=_worker, daemon=True, name="capri-tts-prewarm").start()


def _download_file(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"[tts] downloading {dest.name}...")
    with requests.get(url, stream=True, timeout=180) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as handle:
            for chunk in resp.iter_content(chunk_size=1024 * 256):
                if chunk:
                    handle.write(chunk)
    tmp.replace(dest)
    print(f"[tts] saved {dest}")


def _ensure_kokoro(cfg: dict[str, Any]):
    global _kokoro_instance, _kokoro_paths
    kcfg = cfg.get("kokoro", {})
    model_path = resolve_path(kcfg.get("model_path", "models/kokoro/kokoro-v1.0.onnx"))
    voices_path = resolve_path(kcfg.get("voices_path", "models/kokoro/voices-v1.0.bin"))

    if not model_path.exists() or not voices_path.exists():
        if not kcfg.get("auto_download", True):
            raise FileNotFoundError(f"Kokoro model files missing at {model_path.parent}")
        if not model_path.exists():
            _download_file(kcfg["model_url"], model_path)
        if not voices_path.exists():
            _download_file(kcfg["voices_url"], voices_path)

    key = (str(model_path), str(voices_path))
    if _kokoro_instance is None or _kokoro_paths != key:
        from kokoro_onnx import Kokoro
        _kokoro_instance = Kokoro(str(model_path), str(voices_path))
        _kokoro_paths = key
    return _kokoro_instance


def _resolve_kokoro_voice(kokoro: Any, kcfg: dict[str, Any]) -> Any:
    """Support either a single voice name OR a data-driven linear blend dict from config/character.yaml."""
    blend = kcfg.get("voice_blend")
    if isinstance(blend, dict) and blend:
        available = set(kokoro.get_voices())
        acc: np.ndarray | None = None
        total_w = 0.0
        for name, weight in blend.items():
            if name in available and float(weight) > 0:
                vec = kokoro.get_voice_style(name)
                w = float(weight)
                acc = (vec * w) if acc is None else (acc + vec * w)
                total_w += w
        if acc is not None and total_w > 0:
            return (acc / total_w).astype(np.float32)
    return str(kcfg.get("voice", "af_bella"))


def _resolve_chatterbox_device(requested: str) -> str:
    req = (requested or "auto").strip().lower()
    if req in ("cuda", "cpu", "mps"):
        return req
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
        if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            return "mps"
    except Exception:
        pass
    return "cpu"


def _merge_chatterbox_lora(t3_module: Any, adapter_path: Path, adapter_cfg_path: Path | None = None) -> int:
    """Merge a rank-r safetensors LoRA adapter into Chatterbox Turbo's T3 transformer weights in-place."""
    import torch
    from safetensors.torch import load_file

    rank = 8.0
    alpha = 16.0
    if adapter_cfg_path and adapter_cfg_path.exists():
        try:
            meta = json.loads(adapter_cfg_path.read_text(encoding="utf-8"))
            acfg = meta.get("adapter") or {}
            rank = float(acfg.get("rank", rank))
            alpha = float(acfg.get("alpha", alpha))
        except Exception:
            pass
    scale = alpha / max(1.0, rank)

    tensors = load_file(str(adapter_path), device="cpu")
    pairs: dict[str, dict[str, Any]] = {}
    for key, tensor in tensors.items():
        if key.endswith(".lora_A"):
            pairs.setdefault(key[:-7], {})["A"] = tensor
        elif key.endswith(".lora_B"):
            pairs.setdefault(key[:-7], {})["B"] = tensor

    merged = 0
    with torch.no_grad():
        for prefix, ab in pairs.items():
            if "A" not in ab or "B" not in ab:
                continue
            target = t3_module
            found = True
            for part in prefix.split("."):
                if hasattr(target, part):
                    target = getattr(target, part)
                elif part.isdigit() and isinstance(target, (list, tuple, torch.nn.ModuleList)):
                    target = target[int(part)]
                else:
                    found = False
                    break
            if not found or not hasattr(target, "weight") or target.weight is None:
                continue
            weight = target.weight
            delta = (ab["B"].to(dtype=torch.float32) @ ab["A"].to(dtype=torch.float32)) * scale
            if tuple(delta.shape) == tuple(weight.shape):
                weight.add_(delta.to(device=weight.device, dtype=weight.dtype))
                merged += 1
            elif tuple(delta.T.shape) == tuple(weight.shape):
                weight.add_(delta.T.to(device=weight.device, dtype=weight.dtype))
                merged += 1
    return merged


def _ensure_chatterbox(cfg: dict[str, Any]):
    global _chatterbox_instance, _chatterbox_key
    ccfg = cfg.get("chatterbox", {})
    model_dir = resolve_path(ccfg.get("model_dir", "models/chatterbox/turbo"))
    ref_path = resolve_path(ccfg.get("ref_audio_path", "models/chatterbox/capri-en-v1/references/neutral.wav"))
    adapter_path = resolve_path(ccfg.get("adapter_path", "models/chatterbox/capri-en-v1/adapter.safetensors"))
    adapter_cfg_path = resolve_path(ccfg.get("adapter_config_path", "models/chatterbox/capri-en-v1/adapter.json"))
    device = _resolve_chatterbox_device(str(ccfg.get("device", "auto")))

    if not ref_path.exists():
        raise FileNotFoundError(f"Chatterbox Capri voice reference missing: {ref_path}")

    required_weights = ("t3_turbo_v1.safetensors", "s3gen_meanflow.safetensors", "ve.safetensors")
    if not all((model_dir / f).exists() for f in required_weights):
        if not ccfg.get("auto_download", True):
            raise FileNotFoundError(f"Chatterbox Turbo weights missing at {model_dir}")
        from huggingface_hub import snapshot_download
        import huggingface_hub.constants as hf_constants

        model_dir.mkdir(parents=True, exist_ok=True)
        cache_dir = model_dir.parent / ".hf_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        dl_kwargs = dict(
            repo_id=str(ccfg.get("repo_id", "ResembleAI/chatterbox-turbo")),
            revision=str(ccfg.get("revision", "749d1c1a46eb10492095d68fbcf55691ccf137cd")),
            local_dir=str(model_dir),
            cache_dir=str(cache_dir),
            allow_patterns=["*.safetensors", "*.pt", "*.json", "*.txt", "*.md"],
        )
        print(f"[tts] downloading ResembleAI/chatterbox-turbo to {model_dir}...", flush=True)
        try:
            snapshot_download(**dl_kwargs)
        except Exception as exc:
            if "xet" in str(exc).lower() or "hex hash" in str(exc).lower():
                hf_constants.HF_HUB_DISABLE_XET = True
                snapshot_download(**dl_kwargs)
            else:
                raise

    key = (str(model_dir), str(ref_path), str(adapter_path) if adapter_path.exists() else "", device)
    if _chatterbox_instance is None or _chatterbox_key != key:
        from chatterbox.tts_turbo import ChatterboxTurboTTS

        print(f"[tts] loading Chatterbox Turbo on {device}...", flush=True)
        model = ChatterboxTurboTTS.from_local(model_dir, device=device)
        if adapter_path.exists():
            count = _merge_chatterbox_lora(model.t3, adapter_path, adapter_cfg_path)
            print(f"[tts] merged Capri LoRA adapter ({count} layers) from {adapter_path.name}", flush=True)
        # NumPy 2.x promotes float32 * Python float to float64 inside norm_loudness; keep float32 for CUDA S3Tokenizer.
        _orig_norm = model.norm_loudness
        model.norm_loudness = lambda wav, sr, target_lufs=-27: np.asarray(
            _orig_norm(wav, sr, target_lufs=target_lufs), dtype=np.float32
        )
        model.prepare_conditionals(str(ref_path), norm_loudness=True)
        _chatterbox_instance = model
        _chatterbox_key = key
    return _chatterbox_instance


def check(cfg: dict[str, Any]) -> dict[str, Any]:
    backend = str(cfg.get("tts", "kokoro")).lower()
    if backend == "colab":
        from capri.colab_bridge import get_colab_bridge

        bridge = get_colab_bridge(cfg)
        if not bridge.is_available():
            return {
                "ok": False,
                "backend": "colab",
                "ready": False,
                "detail": f"Colab CLI unavailable or disabled; will fall back to {cfg.get('tts_fallback', 'kokoro')}.",
            }
        accel = bridge.tpu or (bridge.gpu if bridge.gpu.lower() != "none" else "CPU")
        state_lbl = "active" if bridge.is_session_active() else "auto-start on demand"
        return {
            "ok": True,
            "backend": "colab",
            "ready": bridge.is_session_active(),
            "detail": f"Google Colab GPU Chatterbox Turbo ({accel}, {state_lbl}; fallback: {cfg.get('tts_fallback', 'kokoro')})",
        }

    if backend == "chatterbox":
        ccfg = cfg.get("chatterbox", {})
        model_dir = resolve_path(ccfg.get("model_dir", "models/chatterbox/turbo"))
        ref_path = resolve_path(ccfg.get("ref_audio_path", "models/chatterbox/capri-en-v1/references/neutral.wav"))
        adapter_path = resolve_path(ccfg.get("adapter_path", "models/chatterbox/capri-en-v1/adapter.safetensors"))
        device = _resolve_chatterbox_device(str(ccfg.get("device", "auto")))
        try:
            import chatterbox.tts_turbo  # noqa: F401
            has_pkg = True
        except ImportError:
            has_pkg = False
        weights_ok = all((model_dir / f).exists() for f in ("t3_turbo_v1.safetensors", "s3gen_meanflow.safetensors", "ve.safetensors"))
        ref_ok = ref_path.exists()
        lora_note = " + Capri LoRA" if adapter_path.exists() else ""
        if not has_pkg or not ref_ok:
            return {
                "ok": False,
                "backend": "chatterbox",
                "ready": False,
                "detail": f"Chatterbox unavailable (pkg={has_pkg}, ref={ref_ok}); will fall back to {cfg.get('tts_fallback', 'kokoro')}.",
            }
        cached_note = ""
        try:
            from capri import voice_cache

            cdir = voice_cache.voice_cache_dir(cfg)
            if cdir.exists():
                n_cached = sum(1 for p in cdir.glob("*.wav") if p.stat().st_size > 1000)
                if n_cached > 0:
                    cached_note = f" ({n_cached} instant cached)"
        except Exception:
            pass
        detail = (
            f"Chatterbox Turbo{lora_note} ready on {device}{cached_note}"
            if weights_ok
            else f"Chatterbox Turbo{lora_note} configured on {device} (auto-downloads base weights on first reply)"
        )
        return {"ok": True, "backend": "chatterbox", "ready": weights_ok, "detail": detail}

    if backend == "kokoro":
        kcfg = cfg.get("kokoro", {})
        model_path = resolve_path(kcfg.get("model_path", "models/kokoro/kokoro-v1.0.onnx"))
        voices_path = resolve_path(kcfg.get("voices_path", "models/kokoro/voices-v1.0.bin"))
        ready = model_path.exists() and voices_path.exists()
        blend = kcfg.get("voice_blend")
        label = "+".join(blend.keys()) if isinstance(blend, dict) and blend else str(kcfg.get("voice", "af_bella"))
        detail = (
            f"Kokoro-82M ONNX ready ({label}, speed {kcfg.get('speed', 1.13)})"
            if ready
            else "Kokoro-82M ONNX (auto-downloads ~80MB once; falls back to system TTS if offline)"
        )
        return {"ok": True, "backend": "kokoro", "ready": ready, "detail": detail}

    if backend == "system":
        return {"ok": True, "backend": "system", "ready": True, "detail": f"System OS TTS ({platform.system()})"}

    if backend == "sovits":
        scfg = cfg.get("sovits", {})
        ref = resolve_path(scfg.get("ref_audio_path", "character_files/main_sample.wav"))
        if not ref.exists():
            return {"ok": False, "backend": "sovits", "ready": False, "detail": f"Voice sample not found: {ref}"}
        try:
            requests.head(scfg["url"], timeout=2)
            return {"ok": True, "backend": "sovits", "ready": True, "detail": f"GPT-SoVITS running at {scfg['url']}"}
        except requests.RequestException:
            return {"ok": False, "backend": "sovits", "ready": False, "detail": f"GPT-SoVITS unreachable at {scfg['url']}"}

    if backend == "edge":
        try:
            import edge_tts  # noqa: F401
            return {"ok": True, "backend": "edge", "ready": True, "detail": f"Edge Neural TTS ({cfg.get('edge', {}).get('voice', 'en-US-AnaNeural')})"}
        except ImportError:
            return {"ok": False, "backend": "edge", "ready": False, "detail": "edge-tts not installed (`uv sync --extra edge`)."}

    return {"ok": False, "backend": backend, "ready": False, "detail": f"Unknown TTS backend: {backend}"}


def speak(
    text: str,
    cfg: dict[str, Any],
    output_path: Path | None = None,
    *,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Synthesize `text` to a clean WAV file with instant disk cache lookup and automatic fallback."""
    cleaned = _sanitize_for_speech(text) or "Heya."
    target = output_path or VOICE_FILE
    target.parent.mkdir(parents=True, exist_ok=True)

    primary = str(cfg.get("tts", "kokoro")).lower()
    if use_cache and cfg.get("use_voice_cache", True):
        try:
            from capri import voice_cache

            cached_path = voice_cache.lookup_cached_wav(cleaned, cfg)
            if cached_path is not None:
                if cached_path.resolve() != target.resolve():
                    shutil.copy2(cached_path, target)
                duration = float(sf.info(target).duration)
                return {
                    "ok": True,
                    "backend": primary,
                    "path": target,
                    "duration": round(duration, 2),
                    "fallback_used": False,
                    "cached": True,
                }
        except Exception as exc:
            print(f"[tts] voice cache read skipped ({exc})", flush=True)

    fallback = str(cfg.get("tts_fallback", "system")).lower()
    attempts = [primary] + ([fallback] if fallback and fallback != primary else [])
    if "system" not in attempts:
        attempts.append("system")

    last_error: Exception | None = None
    for backend in attempts:
        try:
            duration = _render_backend(backend, cleaned, cfg, target)
            return {
                "ok": True,
                "backend": backend,
                "path": target,
                "duration": round(duration, 2),
                "fallback_used": backend != primary,
                "cached": False,
            }
        except Exception as exc:
            last_error = exc
            print(f"[tts] {backend} failed ({exc}); trying fallback...")

    raise RuntimeError(f"All TTS backends failed. Last error: {last_error}")


def _sanitize_for_speech(text: str) -> str:
    cleaned = text.replace("`", "").replace("*", "").replace("#", "").replace("~", "")
    return " ".join(cleaned.split()).strip()


def _render_backend(backend: str, text: str, cfg: dict[str, Any], target: Path) -> float:
    if backend == "colab":
        from capri.colab_bridge import get_colab_bridge

        bridge = get_colab_bridge(cfg)
        res = bridge.synthesize_tts(text, cfg)
        if not res.get("ok") or not res.get("wav_bytes"):
            raise RuntimeError(res.get("error") or "Colab GPU TTS failed")
        target.write_bytes(res["wav_bytes"])
        return float(res.get("duration") or sf.info(target).duration)

    if backend == "chatterbox":
        ccfg = cfg.get("chatterbox", {})
        with _chatterbox_lock:
            model = _ensure_chatterbox(cfg)
            wav_tensor = model.generate(
                text,
                temperature=float(ccfg.get("temperature", 0.8)),
                top_p=float(ccfg.get("top_p", 0.95)),
                top_k=int(ccfg.get("top_k", 1000)),
                repetition_penalty=float(ccfg.get("repetition_penalty", 1.2)),
            )
        samples = wav_tensor.squeeze(0).detach().cpu().numpy().astype(np.float32)
        sr = int(getattr(model, "sr", 24000))
        sf.write(target, samples, sr, format="WAV")
        return len(samples) / float(sr)

    if backend == "kokoro":
        kokoro = _ensure_kokoro(cfg)
        kcfg = cfg.get("kokoro", {})
        voice_style = _resolve_kokoro_voice(kokoro, kcfg)
        samples, sr = kokoro.create(
            text,
            voice=voice_style,
            speed=float(kcfg.get("speed", 1.13)),
            lang=str(kcfg.get("lang", "en-us")),
        )
        sf.write(target, samples, sr, format="WAV")
        return len(samples) / float(sr)

    if backend == "sovits":
        scfg = cfg.get("sovits", {})
        resp = requests.post(
            scfg["url"],
            json={
                "text": text,
                "text_lang": scfg.get("text_lang", "en"),
                "ref_audio_path": str(resolve_path(scfg["ref_audio_path"])),
                "prompt_text": scfg.get("prompt_text", ""),
                "prompt_lang": scfg.get("prompt_lang", "en"),
            },
            timeout=120,
        )
        resp.raise_for_status()
        data, sr = sf.read(io.BytesIO(resp.content))
        sf.write(target, data, sr, format="WAV")
        return len(data) / float(sr)

    if backend == "edge":
        import edge_tts
        voice = str(cfg.get("edge", {}).get("voice", "en-US-AnaNeural"))
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            mp3_path = Path(tmp.name)
        try:
            async def _gen():
                await edge_tts.Communicate(text, voice).save(str(mp3_path))
            asyncio.run(_gen())
            ffmpeg = shutil.which("ffmpeg")
            if ffmpeg:
                subprocess.run(
                    [ffmpeg, "-y", "-i", str(mp3_path), "-ar", "24000", "-ac", "1", str(target)],
                    check=True,
                    capture_output=True,
                )
            else:
                data, sr = sf.read(mp3_path)
                sf.write(target, data, sr, format="WAV")
        finally:
            mp3_path.unlink(missing_ok=True)
        return float(sf.info(target).duration)

    if backend == "system":
        return _render_system_tts(text, cfg.get("system_tts", {}), target)

    raise ValueError(f"Unsupported TTS backend: {backend}")


def _render_system_tts(text: str, scfg: dict[str, Any], target: Path) -> float:
    system = platform.system()
    if system == "Darwin":
        say = shutil.which("say")
        afconvert = shutil.which("afconvert")
        if not say:
            raise RuntimeError("macOS `say` binary not found")
        with tempfile.NamedTemporaryFile(suffix=".aiff", delete=False) as tmp:
            aiff_path = Path(tmp.name)
        try:
            voice = str(scfg.get("macos_voice", "Samantha"))
            rate = str(scfg.get("macos_rate", 205))
            proc = subprocess.run([say, "-v", voice, "-r", rate, "-o", str(aiff_path), text], capture_output=True, text=True)
            if proc.returncode != 0:
                subprocess.run([say, "-r", rate, "-o", str(aiff_path), text], check=True, capture_output=True)
            if afconvert:
                subprocess.run(
                    [afconvert, "-f", "WAVE", "-d", "LEI16@22050", str(aiff_path), str(target)],
                    check=True,
                    capture_output=True,
                )
            else:
                data, sr = sf.read(aiff_path)
                sf.write(target, data, sr, format="WAV")
        finally:
            aiff_path.unlink(missing_ok=True)
        return float(sf.info(target).duration)

    if system == "Windows":
        rate = int(scfg.get("windows_rate", 1))
        escaped_text = text.replace("'", "''")
        escaped_path = str(target).replace("'", "''")
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$v = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Gender -eq 'Female' -or $_.VoiceInfo.Name -match 'Zira|Hazel|Eva|Jenny' } | Select-Object -First 1; "
            "if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }; "
            f"$s.Rate = {rate}; $s.SetOutputToWaveFile('{escaped_path}'); "
            f"$s.Speak('{escaped_text}'); $s.Dispose();"
        )
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        extra = {"creationflags": flags} if flags else {}
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            check=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            **extra,
        )
        return float(sf.info(target).duration)

    espeak = shutil.which("espeak-ng") or shutil.which("espeak")
    if espeak:
        voice = str(scfg.get("linux_voice", "en+f3"))
        subprocess.run([espeak, "-v", voice, "-w", str(target), text], check=True, capture_output=True)
        return float(sf.info(target).duration)

    pico = shutil.which("pico2wave")
    if pico:
        subprocess.run([pico, "-w", str(target), text], check=True, capture_output=True)
        return float(sf.info(target).duration)

    raise RuntimeError("No system TTS engine found (install espeak-ng on Linux or keep Kokoro enabled).")
