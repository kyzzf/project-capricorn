"""Unified Data-Driven CAPRI Companion Controller — connects voice, Claude Haiku CLI, modular .engram/.module kits, i18n, T3 bridge, and 3D avatar animations."""
from __future__ import annotations

import queue
import re
import threading
import time
from pathlib import Path
from typing import Any

from capri import asr, fast_replies, kev_engine, llm, tts, vision, voice_cache
from capri.airllm_bridge import AirLLMBridge, get_airllm_bridge
from capri.colab_bridge import ColabBridge, get_colab_bridge
from capri.config import load_config, resolve_path, update_config_files
from capri.core.blackwall import classify_action_risk
from capri.core.commands import parse_command
from capri.core.mikoshi import format_memories_for_prompt, select_relevant_memories
from capri.core.orchestrator import CapriOrchestrator
from capri.core.store import CapriStore
from capri.i18n import LanguagePack
from capri.kits import KitManager
from capri.t3_bridge import T3Bridge


class CapriCompanion:
    """Data-driven runtime for standalone Project Capricorn (CAPRI).

    Base conversation stays strictly T3-Code-only (`claude -p --model haiku --tools ""`).
    Modular kits in `engrams/*.engram` and `modules/*.module` unpack to `.runtime/` and
    can attach unlimited custom Python scripts once toggled on per-kit in BLACKWALL / Kit Dev.
    """

    def __init__(self, cfg: dict[str, Any], *, db_path: str | None = None, t3_bridge: T3Bridge | None = None):
        self.cfg = cfg
        paths = cfg.get("app", {}).get("paths", {})
        self.i18n = LanguagePack(
            paths.get("lang_dir", "lang"),
            locale=cfg.get("language", "en"),
            fallback_locale=cfg.get("fallback_language", "en"),
        )
        self.kits = KitManager(cfg)
        self._merge_kit_languages()

        resolved_db = resolve_path(db_path or cfg.get("db_path", "data/capri.sqlite"))
        self.store = CapriStore(resolved_db)
        self.t3 = t3_bridge or T3Bridge(cfg)
        self.colab: ColabBridge = get_colab_bridge(cfg)
        self.airllm: AirLLMBridge = get_airllm_bridge(cfg)
        self.orchestrator = CapriOrchestrator(
            self.store,
            t3_bridge=self.t3,
            default_project=cfg.get("t3", {}).get("default_project", "."),
            engrams_provider=self.kits.list_engrams,
            kev_risk_classifier=lambda txt: kev_engine.assess_blackwall_risk(txt, self.cfg, allow_lazy_load=False)[:2],
            kev_soulkiller_triager=lambda obj, mems, engs: kev_engine.triage_soulkiller_task(
                obj, mems, engs, self.cfg, allow_lazy_load=False
            ),
        )

        self._state_lock = threading.RLock()
        self._behavioral_state: str = "dormant"
        self._mood: str = "relaxed"
        self._animation: str = "walk_in"
        self._animation_nonce: int = 1
        self._subtitle: str = ""
        self._last_updated: float = time.time()
        self._speech_callback: Any = None
        self._tts_queue: queue.Queue[tuple[str, str, str | None, str]] = queue.Queue()
        self._tts_seq = 0
        self._tts_worker = threading.Thread(target=self._tts_worker_loop, daemon=True, name="capri-tts-queue")
        self._tts_worker.start()

        # Fire on_boot for any user-approved kit scripts
        self.kits.invoke_hook("on_boot", self._hook_context())

    def _tts_worker_loop(self) -> None:
        while True:
            text, mood, anim, subtitle = self._tts_queue.get()
            try:
                if self.cfg.get("tts_muted", False) or not text.strip():
                    continue
                self._tts_seq = (self._tts_seq + 1) % 12
                out_wav = tts.VOICE_FILE.parent / f"capri_clip_{self._tts_seq}.wav"
                meta = tts.speak(text, self.cfg, output_path=out_wav)
                if self._speech_callback is not None:
                    self._speech_callback(meta["path"], mood, subtitle, anim)
            except Exception as exc:
                print(f"[tts] async speak failed: {exc}", flush=True)
            finally:
                self._tts_queue.task_done()

    def enqueue_speech_async(
        self,
        text: str,
        *,
        mood: str = "happy",
        animation: str | None = None,
        show_subtitle: bool = True,
    ) -> None:
        if not text or not text.strip() or self.cfg.get("tts_muted", False):
            return
        clean = text.strip()
        self._tts_queue.put((clean, mood, animation, clean if show_subtitle else ""))

    def _merge_kit_languages(self) -> None:
        for overlay in self.kits.collect_language_overlays(self.i18n.locale):
            self.i18n.merge_overlay(overlay)

    def _hook_context(self) -> dict[str, Any]:
        return {
            "companion": self,
            "store": self.store,
            "t3": self.t3,
            "colab": self.colab,
            "airllm": self.airllm,
            "config": self.cfg,
            "i18n": self.i18n,
            "trigger_animation": self.trigger_animation,
            "speak": lambda txt, mood="happy", anim=None: self.speak_line(txt, mood=mood, animation=anim),
            "decide": lambda state, questions: kev_engine.decide(state, questions, self.cfg, purpose="kit_script", allow_lazy_load=True),
        }

    def set_speech_callback(self, callback: Any) -> None:
        self._speech_callback = callback

    def set_avatar_state(
        self,
        behavioral_state: str,
        *,
        mood: str | None = None,
        subtitle: str | None = None,
        animation: str | None = None,
    ) -> None:
        with self._state_lock:
            self._behavioral_state = behavioral_state
            if mood is not None:
                self._mood = mood
            if subtitle is not None:
                self._subtitle = subtitle
            if animation is not None:
                self._animation = animation
                self._animation_nonce += 1
            self._last_updated = time.time()

    def trigger_animation(self, animation: str, *, mood: str | None = None, subtitle: str | None = None) -> None:
        with self._state_lock:
            self._animation = animation
            self._animation_nonce += 1
            if mood is not None:
                self._mood = mood
            if subtitle is not None:
                self._subtitle = subtitle
            self._last_updated = time.time()

    def speak_line(self, text: str, *, mood: str = "happy", animation: str | None = None) -> dict[str, Any]:
        """Speak an arbitrary line (used by reactions, greetings, or custom kits)."""
        self.set_avatar_state("completed", mood=mood, subtitle=text, animation=animation)
        if self.cfg.get("tts_muted", False):
            return {"ok": True, "muted": True}
        try:
            meta = tts.speak(text, self.cfg)
            if self._speech_callback is not None:
                self._speech_callback(meta["path"], mood, text, animation)
            return meta
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def reload_config(self, updates: dict[str, Any] | None = None) -> dict[str, Any]:
        cdir = self.cfg.get("config_dir")
        self.cfg = update_config_files(updates, config_dir=cdir) if updates else load_config(cdir)
        llm.reset_provider_cooldown()
        self.colab.refresh_config(self.cfg)
        self.airllm.refresh_config(self.cfg)
        self.i18n.reload(self.cfg.get("language", "en"))
        self._merge_kit_languages()
        return self.cfg

    def diagnostics(self, *, eager_asr: bool = False) -> dict[str, Any]:
        mode = str(self.cfg.get("avatar_mode", "capri_3d")).lower()
        vrm_path = resolve_path(self.cfg.get("vrm_model", "character_files/sample_avatar.vrm"))
        ref_path = resolve_path(self.cfg.get("reference_image", "character_files/capri_reference.jpg"))
        avatar_ok = True if mode == "capri_3d" else vrm_path.exists()
        kits = self.kits.list_kits()
        return {
            "avatar": {
                "ok": avatar_ok,
                "mode": mode,
                "path": str(ref_path if mode == "capri_3d" else vrm_path),
                "detail": f"Full-body 3D Capri construct (mode: {mode})",
            },
            "kits": {
                "ok": True,
                "count": len(kits),
                "detail": f"{len(self.kits.list_engrams())} .engram + {len(self.kits.list_kits(kind='module'))} .module packs in .runtime/",
            },
            "lang": {
                "ok": True,
                "locale": self.i18n.locale,
                "detail": f"Locale `{self.i18n.locale}` ({len(self.i18n.available_locales())} pack(s))",
            },
            "asr": asr.check(self.cfg, eager_load=eager_asr),
            "llm": llm.check(self.cfg),
            "kev": kev_engine.check(self.cfg),
            "tts": tts.check(self.cfg),
            "colab": self.colab.status(check_remote=False),
            "airllm": self.airllm.status(check_remote=False),
            "t3": self.t3.status(),
        }

    @staticmethod
    def _process_rss_mb() -> float:
        try:
            import platform
            if platform.system() == "Windows":
                import ctypes
                from ctypes import wintypes

                class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                    _fields_ = [
                        ("cb", wintypes.DWORD),
                        ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t),
                    ]

                pmc = PROCESS_MEMORY_COUNTERS()
                pmc.cb = ctypes.sizeof(pmc)
                hproc = ctypes.windll.kernel32.GetCurrentProcess()
                if ctypes.windll.psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
                    return round(pmc.WorkingSetSize / (1024 * 1024), 1)
            else:
                import resource
                rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                div = (1024 * 1024) if platform.system() == "Darwin" else 1024
                return round(rss / div, 1)
        except Exception:
            pass
        return 0.0

    def snapshot(self) -> dict[str, Any]:
        with self._state_lock:
            avatar_state = {
                "behavioral_state": self._behavioral_state,
                "mood": self._mood,
                "animation": self._animation,
                "animation_nonce": self._animation_nonce,
                "subtitle": self._subtitle,
                "updated_at": self._last_updated,
            }
        return {
            "name": self.cfg.get("name", "Capri"),
            "user_name": self.cfg.get("user_name", "Maxi"),
            "avatar_mode": self.cfg.get("avatar_mode", "capri_3d"),
            "avatar": avatar_state,
            "appearance": self.cfg.get("character", {}).get("appearance", {}),
            "interactions": self.cfg.get("character", {}).get("interactions", {}),
            "animations": self.cfg.get("animations", {}),
            "viewer": self.cfg.get("viewer", {}),
            "native_audio": bool(self.cfg.get("overlay", {}).get("native_audio", True)),
            "i18n": self.i18n.export_client_bundle(),
            "config_summary": {
                "language": self.cfg.get("language", "en"),
                "compute_backend": self.cfg.get("compute_backend", "colab"),
                "colab_enabled": bool(self.colab.enabled),
                "colab_gpu": self.colab.gpu,
                "colab_tpu": self.colab.tpu,
                "colab_high_mem": bool(self.colab.high_mem),
                "colab_session_name": self.colab.session_name,
                "colab_auth": self.colab.auth_mode,
                "colab_auto_start": bool(self.colab.auto_start),
                "colab_stop_on_exit": bool(self.colab.stop_on_exit),
                "colab_offload_tts": bool(self.colab.offload.get("tts", True)),
                "colab_offload_kev": bool(self.colab.offload.get("kev", True)),
                "colab_offload_asr": bool(self.colab.offload.get("asr", True)),
                "airllm_mode": self.airllm.mode,
                "airllm_model": self.airllm.model,
                "airllm_compression": self.airllm.compression,
                "airllm_connected": bool(self.airllm._connected),
                "airllm_remote_url": self.airllm.remote_url,
                "llm_provider": self.cfg.get("llm_provider", "agy_cli"),
                "model": self.cfg.get("model", "gemini-4-hydrogen-low"),
                "llm_fallback_provider": self.cfg.get("llm_fallback_provider", "claude_cli"),
                "llm_fallback_model": self.cfg.get("llm_fallback_model", "haiku"),
                "fast_replies_enabled": bool(self.cfg.get("fast_replies_enabled", True)),
                "thinking_voice_enabled": bool(self.cfg.get("thinking_voice_enabled", True)),
                "use_voice_cache": bool(self.cfg.get("use_voice_cache", True)),
                "communication_style": self.cfg.get("communication_style", "wild"),
                "asr": self.cfg.get("asr", "local"),
                "tts": self.cfg.get("tts", "kokoro"),
                "tts_muted": bool(self.cfg.get("tts_muted", False)),
                "voice_speed": self.cfg.get("kokoro", {}).get("speed", 1.13),
                "speech_fade_seconds": self.cfg.get("viewer", {}).get("speech_fade_seconds", 5.5),
                "avatar_mode": self.cfg.get("avatar_mode", "capri_3d"),
                "roaming_enabled": bool(self.cfg.get("animations", {}).get("roaming", {}).get("enabled", False)),
                "roaming_interval": int(self.cfg.get("animations", {}).get("roaming", {}).get("interval_seconds", 120)),
                "vision_enabled": bool(self.cfg.get("vision", {}).get("enabled", True)),
                "kev_mode": kev_engine.get_kev_cfg(self.cfg).get("mode", "auto"),
                "kev_model": kev_engine.get_kev_cfg(self.cfg).get("model", "jaredpalmer/kev-0.8b"),
                "kev_server_url": kev_engine.get_kev_cfg(self.cfg).get("server_url", ""),
                "kev_router_enabled": bool(kev_engine.get_kev_cfg(self.cfg).get("router_enabled", True)),
                "kev_blackwall_enabled": bool(kev_engine.get_kev_cfg(self.cfg).get("blackwall_enabled", True)),
                "kev_soulkiller_enabled": bool(kev_engine.get_kev_cfg(self.cfg).get("soulkiller_enabled", True)),
                "scale": float(self.cfg.get("character", {}).get("appearance", {}).get("scale", 1.0)),
            },
            "kev": kev_engine.status_summary(self.cfg),
            "colab": self.colab.summary(),
            "airllm": self.airllm.summary(),
            "resources": {
                "rss_mb": self._process_rss_mb(),
            },
            "policy": self.store.get_policy(),
            "telemetry": self.store.get_telemetry(),
            "tasks": self.store.list_tasks(limit=50),
            "decisions": self.store.list_decisions(),
            "memories": self.store.list_memories(limit=100),
            "kits": self.kits.list_kits(),
            "engrams": self.kits.list_engrams(),
            "audit": self.store.list_audit(limit=30),
            "messages": self.store.list_messages(limit=40),
            "t3_available": self.t3.is_available(),
        }

    def trigger_interaction(self, part: str, *, speak: bool = False) -> dict[str, Any]:
        """Handle direct body interactions (head_click, grabbed, dropped, poked) using data-driven lang reactions."""
        user = self.cfg.get("user_name", "Maxi")
        reaction_map = {
            "head_click": ("reactions.head_click", "mischievous", "head_click"),
            "headpat": ("reactions.headpat", "happy", "headpat"),
            "grabbed": ("reactions.grabbed", "surprised", "grabbed_hand"),
            "dropped": ("reactions.dropped", "happy", "landing"),
            "thrown": ("reactions.thrown", "surprised", "thrown"),
            "teleport": ("reactions.teleport", "mischievous", "happy_hop"),
            "poked": ("reactions.poked", "mischievous", "poke_torso"),
        }
        key, mood, anim = reaction_map.get(part, ("reactions.poked", "neutral", "poke_torso"))
        line = self.i18n.t(key, user_name=user)
        self.trigger_animation(anim, mood=mood, subtitle=line)
        if speak:
            self.enqueue_speech_async(line, mood=mood, animation=anim)
        return {"ok": True, "part": part, "reply": line, "mood": mood, "animation": anim}

    def handle_input(
        self,
        raw_text: str,
        *,
        speak_reply: bool = True,
        source: str = "chat",
        force_vision: bool = False,
        async_tts: bool = False,
    ) -> dict[str, Any]:
        text = (raw_text or "").strip()
        user = self.cfg.get("user_name", "Maxi")
        if not text:
            return {"ok": False, "error": self.i18n.t("replies.empty_input", user_name=user)}

        self.store.append_message("user", text, mood="neutral", source=source)
        self.store.bump_telemetry(turns=1)

        already_spoken_prefix: list[str] = []

        # 1. Check modular kit slash commands first!
        kit_res = self.kits.dispatch_command(text, self._hook_context())
        if kit_res is not None:
            if kit_res.get("locked"):
                reply = self.i18n.t("replies.kit_scripts_locked", name=kit_res["kit"]["name"])
                outcome = {"reply": reply, "mood": "thinking", "state": "warning", "animation": "annoyed", "source": "kit"}
            else:
                outcome = {
                    "reply": str(kit_res.get("reply") or ""),
                    "mood": str(kit_res.get("mood") or "happy"),
                    "state": str(kit_res.get("state") or "completed"),
                    "animation": kit_res.get("animation") or "happy_hop",
                    "source": f"kit:{kit_res.get('kit_id')}",
                    "data": kit_res,
                }
        else:
            parsed = parse_command(text)
            fast_hit = None
            kev_triage: dict[str, Any] | None = None
            regex_vision = vision.needs_screen_vision(text, self.cfg, force=False)
            if parsed.kind == "chat" and not force_vision and not regex_vision:
                fast_hit = fast_replies.match_fast_reply(
                    text,
                    self.i18n,
                    user_name=user,
                    enabled=bool(self.cfg.get("fast_replies_enabled", True)),
                )
            # Single-pass Kev System One triage (only when already warm / HTTP ready — never stalls chat!)
            if parsed.kind == "chat" and fast_hit is None and kev_engine.is_ready(self.cfg):
                short_standalone = (not text.startswith("/")) and len(text) <= 64 and len(text.split()) <= 10
                vcfg = self.cfg.get("vision", {})
                allow_kev_vision = bool(vcfg.get("enabled", True) and vcfg.get("auto_detect", True) and not force_vision and not regex_vision)
                kev_triage = kev_engine.triage_user_message(
                    text,
                    self.cfg,
                    include_fast_intent=bool(short_standalone and self.cfg.get("fast_replies_enabled", True) and not force_vision and not regex_vision),
                    allow_vision=allow_kev_vision,
                    allow_lazy_load=False,
                )
                if kev_triage and kev_triage.get("fast_category"):
                    cat = str(kev_triage["fast_category"])
                    line = self.i18n.t(f"fast_replies.{cat}", user_name=user)
                    if line and line != f"fast_replies.{cat}":
                        fmood, fanim = kev_triage.get("fast_meta") or ("happy", "wave")
                        fast_hit = {
                            "category": cat,
                            "reply": line,
                            "mood": fmood,
                            "animation": fanim,
                            "state": "completed",
                            "source": f"fast:kev:{cat}",
                            "data": {"kev_triage": kev_triage},
                        }
                if kev_triage and kev_triage.get("should_remember"):
                    self.store.upsert_memory(
                        tier="user",
                        key=f"kev:{text[:36]}",
                        content=text,
                        tags=["kev-auto"],
                        source="kev",
                    )
                    self.store.record_audit("kev.memory", "saved", f"Kev auto-saved Mikoshi note (p={kev_triage.get('remember_prob', 0):.2f})")

            if fast_hit is not None:
                outcome = fast_hit
            else:
                think_mood = (kev_triage.get("avatar_mood") if kev_triage else None) or "thinking"
                think_anim = (kev_triage.get("avatar_anim") if kev_triage else None) or "thinking"
                self.set_avatar_state("thinking", mood=think_mood, subtitle=self.i18n.t("ui.thinking"), animation=think_anim)
                try:
                    outcome = self._execute_parsed(
                        parsed,
                        text,
                        force_vision=force_vision or bool(kev_triage and kev_triage.get("needs_vision")),
                        enable_streaming=async_tts,
                        speak_early=(speak_reply and async_tts and not self.cfg.get("tts_muted", False)),
                        spoken_prefix_out=already_spoken_prefix,
                        kev_triage=kev_triage,
                    )
                except Exception as exc:
                    err_reply = self.i18n.t("replies.generic_error", error=str(exc))
                    self.set_avatar_state("error", mood="sad", subtitle=err_reply, animation="annoyed")
                    self.store.append_message("assistant", err_reply, mood="sad", source="error")
                    return {"ok": False, "reply": err_reply, "mood": "sad", "state": "error", "error": str(exc)}

        reply_text = outcome["reply"]
        mood = outcome.get("mood", "neutral")
        state = outcome.get("state", "completed")
        anim = outcome.get("animation")

        self.store.append_message("assistant", reply_text, mood=mood, source=outcome.get("source", "chat"))
        self.set_avatar_state(state, mood=mood, subtitle=reply_text, animation=anim)

        # Let enabled kits observe messages via on_message hook
        self.kits.invoke_hook("on_message", self._hook_context(), text)

        audio_meta: dict[str, Any] | None = None
        if speak_reply and reply_text and not self.cfg.get("tts_muted", False):
            if async_tts:
                prefix = already_spoken_prefix[0] if already_spoken_prefix else ""
                remaining = reply_text[len(prefix):].strip() if prefix and reply_text.startswith(prefix) else ("" if prefix else reply_text)
                if remaining:
                    self.enqueue_speech_async(remaining, mood=mood, animation=anim, show_subtitle=not bool(prefix))
                is_cached = voice_cache.lookup_cached_wav(remaining or reply_text, self.cfg) is not None
                audio_meta = {
                    "ok": True,
                    "backend": str(self.cfg.get("tts", "chatterbox")),
                    "async": True,
                    "cached": is_cached,
                }
            else:
                try:
                    audio_meta = tts.speak(reply_text, self.cfg)
                    if self._speech_callback is not None:
                        self._speech_callback(audio_meta["path"], mood, reply_text, anim)
                except Exception as exc:
                    audio_meta = {"ok": False, "error": str(exc)}

        return {
            "ok": True,
            "reply": reply_text,
            "mood": mood,
            "animation": anim,
            "state": state,
            "fast_reply": str(outcome.get("source", "")).startswith("fast:"),
            "vision_used": bool(outcome.get("vision_used", False)),
            "audio": {
                "ok": bool(audio_meta and audio_meta.get("ok")),
                "backend": audio_meta.get("backend") if audio_meta else None,
                "duration": audio_meta.get("duration") if audio_meta else None,
                "fallback_used": audio_meta.get("fallback_used") if audio_meta else False,
                "async": bool(audio_meta.get("async", False)) if audio_meta else False,
                "cached": bool(audio_meta.get("cached", False)) if audio_meta else False,
            } if audio_meta else None,
            "data": outcome.get("data"),
        }

    def handle_voice_wav(self, wav_bytes: bytes, *, speak_reply: bool = True) -> dict[str, Any]:
        self.set_avatar_state("listening", mood="surprised", subtitle=self.i18n.t("ui.transcribing"), animation="listening")
        transcript = asr.transcribe(wav_bytes, self.cfg)
        if not transcript:
            msg = self.i18n.t("replies.heard_nothing")
            self.set_avatar_state("dormant", mood="relaxed", subtitle=msg, animation="idle_sit")
            return {"ok": False, "transcript": "", "error": msg}
        result = self.handle_input(transcript, speak_reply=speak_reply, source="voice", async_tts=True)
        result["transcript"] = transcript
        return result

    def _run_llm_t3_action(self, action_spec: dict[str, str]) -> dict[str, Any]:
        policy = self.store.get_policy()
        action = action_spec.get("action", "")

        if action == "status":
            return self.t3.status()
        if action == "threads":
            return self.t3.list_threads(limit=8)

        if policy.get("global_paused"):
            self.store.record_audit("t3.action", "blocked", self.i18n.t("replies.t3_blocked_paused"))
            return {"ok": False, "error": self.i18n.t("replies.t3_blocked_paused")}

        if action == "start":
            prompt = action_spec.get("arg", "").strip()
            if not prompt:
                return {"ok": False, "error": self.i18n.t("replies.t3_start_prompt")}
            risk_cat, risk_reason = classify_action_risk(
                prompt,
                semantic_classifier=lambda txt: kev_engine.assess_blackwall_risk(txt, self.cfg, allow_lazy_load=False)[:2],
            )
            if risk_cat != "none":
                self.store.record_audit("blackwall.risk", "requires_approval", f"{risk_cat}: {risk_reason}")
                created = self.orchestrator.create_task(prompt)
                return {"ok": False, "queued_for_approval": True, "error": risk_reason, "task": created["task"]}
            self.set_avatar_state("dispatching", mood="mischievous", animation="t3_hack")
            res = self.t3.start_thread(message=prompt, title=f"[CAPRI] {prompt[:48]}")
            self.store.record_audit("t3.start", "ok" if res.get("ok") else "failed", f"Prompted T3 Code: {prompt[:80]}")
            self.kits.invoke_hook("on_t3_event", self._hook_context(), {"action": "start", "result": res})
            return res

        if action == "send":
            tid = action_spec.get("thread_id", "").strip()
            msg = action_spec.get("message", "").strip()
            self.set_avatar_state("dispatching", mood="mischievous", animation="t3_hack")
            res = self.t3.send_message(tid, msg)
            self.store.record_audit("t3.send", "ok" if res.get("ok") else "failed", f"Messaged T3 thread {tid}")
            return res

        return {"ok": False, "error": f"Unknown T3 action: {action}"}

    def _execute_parsed(
        self,
        parsed: Any,
        original_text: str,
        *,
        force_vision: bool = False,
        enable_streaming: bool = False,
        speak_early: bool = False,
        spoken_prefix_out: list[str] | None = None,
        kev_triage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        kind = parsed.kind
        user = self.cfg.get("user_name", "Maxi")
        t = self.i18n.t

        if kind == "status":
            tasks = self.store.list_tasks()
            pending_dec = self.store.list_decisions(status="pending")
            t3_state = t("ui.t3_connected") if self.t3.is_available() else t("ui.t3_offline")
            return {
                "reply": t(
                    "replies.status",
                    user_name=user,
                    provider=self.cfg.get("llm_provider"),
                    model=self.cfg.get("model"),
                    kits=len(self.kits.list_kits()),
                    tasks=len(tasks),
                    decisions=len(pending_dec),
                    t3_state=t3_state,
                ),
                "mood": "relaxed",
                "animation": "wave",
                "state": "completed",
            }

        if kind == "pause":
            self.store.update_policy({"global_paused": True})
            self.store.record_audit("blackwall.pause", "paused", "Paused by user.")
            return {"reply": t("replies.paused"), "mood": "neutral", "animation": "annoyed", "state": "warning"}

        if kind == "resume":
            self.store.update_policy({"global_paused": False})
            self.store.record_audit("blackwall.resume", "active", "Resumed by user.")
            return {"reply": t("replies.resumed"), "mood": "happy", "animation": "happy_hop", "state": "completed"}

        if kind == "queue":
            tasks = self.store.list_tasks(limit=10)
            if not tasks:
                return {"reply": t("replies.queue_empty"), "mood": "relaxed", "animation": "idle_sit", "state": "completed", "data": []}
            summary = ", ".join(f"{tk['title']} ({tk['status']})" for tk in tasks[:4])
            return {"reply": t("replies.queue_list", count=len(tasks), summary=summary), "mood": "neutral", "state": "completed", "data": tasks}

        if kind == "decisions":
            pending = self.store.list_decisions(status="pending")
            if not pending:
                return {"reply": t("replies.decisions_empty"), "mood": "happy", "state": "completed", "data": []}
            return {
                "reply": t("replies.decisions_pending", count=len(pending), user_name=user, question=pending[0]["question"]),
                "mood": "thinking",
                "animation": "thinking",
                "state": "awaiting_input",
                "data": pending,
            }

        if kind == "engrams":
            engrams = self.kits.list_engrams()
            enabled = [e["name"] for e in engrams if e.get("enabled", True)]
            return {
                "reply": t("replies.engrams_list", enabled=len(enabled), total=len(engrams), names=", ".join(enabled[:6])),
                "mood": "mischievous",
                "animation": "glitch_eyes",
                "state": "completed",
                "data": engrams,
            }

        if kind == "remember":
            note = parsed.arg.strip()
            if not note:
                return {"reply": t("replies.remember_prompt"), "mood": "thinking", "state": "awaiting_input"}
            saved = self.store.upsert_memory(tier="user", key=note[:40], content=note, tags=["user-note"], source="user")
            return {"reply": t("replies.remember_saved", note=note), "mood": "happy", "animation": "happy_hop", "state": "completed", "data": saved}

        if kind == "memory":
            mems = self.store.list_memories(limit=50)
            relevant = select_relevant_memories(mems, parsed.arg or "", max_items=4) or mems[:4]
            summary = "; ".join(f"{m['key']}: {m['content'][:55]}" for m in relevant[:3])
            return {"reply": t("replies.memory_list", count=len(mems), summary=summary), "mood": "relaxed", "state": "completed", "data": relevant}

        if kind == "budget":
            policy = self.store.get_policy()
            tel = self.store.get_telemetry()
            return {
                "reply": t("replies.budget", used=tel["daily_tokens_used"], limit=policy["max_daily_tokens"], concurrent=policy["max_concurrent_tasks"]),
                "mood": "neutral",
                "state": "completed",
            }

        if kind == "continue_ready":
            self.set_avatar_state("dispatching", mood="mischievous", animation="t3_hack")
            results = self.orchestrator.continue_ready_tasks()
            dispatched = sum(1 for r in results if r.get("dispatched"))
            return {
                "reply": t("replies.continue_ready", dispatched=dispatched),
                "mood": "happy" if dispatched else "neutral",
                "animation": "t3_hack" if dispatched else "idle_sit",
                "state": "executing" if dispatched else "completed",
                "data": results,
            }

        if kind in ("task", "plan", "review", "focus", "ask"):
            self.set_avatar_state("synthesizing", mood="thinking", animation="glitch_eyes")
            created = self.orchestrator.create_task(parsed.arg or original_text, ask_before_architecture=parsed.ask_before_architecture)
            task = created["task"]
            decisions = created["decisions"]
            mode = task["synthesis"]["mode"]
            if decisions:
                return {"reply": t("replies.task_needs_decision", mode=mode, question=decisions[0]["question"]), "mood": "thinking", "animation": "thinking", "state": "awaiting_input", "data": created}
            if task["status"] == "EXECUTING":
                return {"reply": t("replies.task_executing", mode=mode, thread_id=task["t3_thread_id"]), "mood": "happy", "animation": "t3_hack", "state": "executing", "data": created}
            if task["status"] == "BLOCKED":
                return {"reply": t("replies.task_blocked", title=task["title"], reason=task.get("last_error")), "mood": "angry", "animation": "annoyed", "state": "warning", "data": created}
            return {"reply": t("replies.task_queued", title=task["title"], mode=mode), "mood": "happy", "animation": "happy_hop", "state": "completed", "data": created}

        if kind == "colab_status":
            st = self.colab.status(check_remote=bool(parsed.arg.strip().lower() == "remote"))
            if st.get("ok"):
                return {"reply": t("replies.colab_status", detail=st.get("detail", "")), "mood": "happy", "animation": "wave", "state": "completed", "data": st}
            return {"reply": t("replies.colab_error", error=st.get("detail") or st.get("error")), "mood": "sad", "state": "warning", "data": st}

        if kind == "colab_start":
            gpu_arg = parsed.arg.strip().upper() if parsed.arg else None
            self.set_avatar_state("dispatching", mood="mischievous", animation="t3_hack")
            res = self.colab.start_session(gpu=gpu_arg)
            if not res.get("ok"):
                return {"reply": t("replies.colab_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            self.store.record_audit("colab.start", "ok", f"Started Colab {res.get('accelerator')} session {res.get('session_name')}")
            return {
                "reply": t("replies.colab_started", session=res.get("session_name"), accelerator=res.get("accelerator")),
                "mood": "happy",
                "animation": "happy_hop",
                "state": "completed",
                "data": res,
            }

        if kind == "colab_stop":
            all_flag = parsed.arg.strip().lower() == "all"
            res = self.colab.stop_session(all_sessions=all_flag)
            if not res.get("ok"):
                return {"reply": t("replies.colab_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            self.store.record_audit("colab.stop", "ok", "Stopped Colab session(s)")
            return {"reply": t("replies.colab_stopped"), "mood": "relaxed", "animation": "wave", "state": "completed", "data": res}

        if kind == "colab_sessions":
            res = self.colab.sessions()
            if not res.get("ok"):
                return {"reply": t("replies.colab_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            summary = "; ".join(res.get("lines", [])[:4]) or "none"
            return {"reply": t("replies.colab_sessions", summary=summary), "mood": "relaxed", "state": "completed", "data": res}

        if kind == "colab_usage":
            res = self.colab.usage()
            if not res.get("ok"):
                return {"reply": t("replies.colab_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            return {"reply": t("replies.colab_usage", raw=res.get("raw", "")), "mood": "relaxed", "state": "completed", "data": res}

        if kind == "colab_url":
            res = self.colab.session_url()
            if not res.get("ok"):
                return {"reply": t("replies.colab_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            return {"reply": t("replies.colab_url", url=res.get("url", "")), "mood": "happy", "state": "completed", "data": res}

        if kind == "colab_install":
            pkgs = parsed.arg.split()
            if not pkgs:
                return {"reply": t("replies.colab_install_prompt"), "mood": "thinking", "state": "awaiting_input"}
            self.set_avatar_state("dispatching", mood="mischievous", animation="t3_hack")
            res = self.colab.install_packages(pkgs)
            if not res.get("ok"):
                return {"reply": t("replies.colab_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            return {"reply": t("replies.colab_installed", packages=", ".join(pkgs)), "mood": "happy", "animation": "happy_hop", "state": "completed", "data": res}

        if kind == "colab_exec":
            if not parsed.arg:
                return {"reply": t("replies.colab_exec_prompt"), "mood": "thinking", "state": "awaiting_input"}
            self.set_avatar_state("dispatching", mood="mischievous", animation="t3_hack")
            res = self.colab.exec_code(parsed.arg)
            if not res.get("ok"):
                return {"reply": t("replies.colab_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            out = (res.get("stdout") or "Done.").strip()[:280]
            return {"reply": t("replies.colab_exec_ok", output=out), "mood": "happy", "animation": "happy_hop", "state": "completed", "data": res}

        if kind == "colab_run":
            parts = parsed.arg.split()
            if not parts:
                return {"reply": t("replies.colab_exec_prompt"), "mood": "thinking", "state": "awaiting_input"}
            self.set_avatar_state("dispatching", mood="mischievous", animation="t3_hack")
            res = self.colab.run_script(parts[0], parts[1:])
            if not res.get("ok"):
                return {"reply": t("replies.colab_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            out = (res.get("stdout") or "Done.").strip()[:280]
            return {"reply": t("replies.colab_exec_ok", output=out), "mood": "happy", "animation": "happy_hop", "state": "completed", "data": res}

        if kind == "airllm_status":
            check_remote = parsed.arg.strip().lower() in ("probe", "remote")
            st = self.airllm.status(check_remote=check_remote)
            if st.get("ok"):
                return {"reply": t("replies.airllm_status", detail=st.get("detail", "")), "mood": "happy", "animation": "wave", "state": "completed", "data": st}
            return {"reply": t("replies.airllm_error", error=st.get("detail") or st.get("error")), "mood": "sad", "state": "warning", "data": st}

        if kind == "airllm_list":
            snap = self.airllm.summary()
            models = snap.get("models") or []
            items = [
                f"{m['id']} [{'installed' if m.get('installed') else 'not downloaded'}]"
                for m in models
            ]
            return {
                "reply": t("replies.airllm_list", summary=", ".join(items) or "none"),
                "mood": "relaxed",
                "state": "completed",
                "data": snap,
            }

        if kind == "airllm_connect":
            tokens = parsed.arg.split()
            target_model = None
            target_comp = None
            for tok in tokens:
                low = tok.lower()
                if low in ("4bit", "8bit", "none"):
                    target_comp = low
                elif not target_model:
                    target_model = tok
            self.set_avatar_state("dispatching", mood="mischievous", animation="t3_hack")
            res = self.airllm.connect(model=target_model, compression=target_comp, async_load=False)
            if not res.get("ok"):
                return {"reply": t("replies.airllm_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            if res.get("loading"):
                return {
                    "reply": t("replies.airllm_loading", model=res.get("model", self.airllm.model)),
                    "mood": "thinking",
                    "animation": "thinking",
                    "state": "executing",
                    "data": res,
                }
            used_model = str(res.get("model") or target_model or self.airllm.model)
            used_comp = str(res.get("compression") or target_comp or self.airllm.compression)
            self.store.record_audit("airllm.connect", "ok", f"Loaded AirLLM {used_model} ({used_comp})")
            return {
                "reply": t("replies.airllm_connected", model=used_model, compression=used_comp),
                "mood": "happy",
                "animation": "happy_hop",
                "state": "completed",
                "data": res,
            }

        if kind == "airllm_disconnect":
            res = self.airllm.disconnect()
            if not res.get("ok"):
                return {"reply": t("replies.airllm_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            self.store.record_audit("airllm.disconnect", "ok", "Unloaded AirLLM model")
            return {"reply": t("replies.airllm_disconnected"), "mood": "relaxed", "animation": "wave", "state": "completed", "data": res}

        if kind == "airllm_prepare":
            arg_str = parsed.arg.strip()
            if not arg_str:
                return {"reply": t("replies.airllm_prepare_prompt"), "mood": "thinking", "state": "awaiting_input"}
            tokens = arg_str.split()
            target_model = None
            target_comp = None
            for tok in tokens:
                low = tok.lower()
                if low in ("4bit", "8bit", "none"):
                    target_comp = low
                elif not target_model:
                    target_model = tok
            self.set_avatar_state("dispatching", mood="mischievous", animation="t3_hack")
            res = self.airllm.start_prepare(model=target_model, compression=target_comp)
            if not res.get("ok"):
                return {"reply": t("replies.airllm_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            pj = res.get("prepare_job") or {}
            self.store.record_audit("airllm.prepare", "started", f"Preparing {pj.get('model')} ({pj.get('compression')})")
            return {
                "reply": t("replies.airllm_prepare_started", model=pj.get("model", target_model or self.airllm.model), compression=pj.get("compression", self.airllm.compression)),
                "mood": "happy",
                "animation": "t3_hack",
                "state": "executing",
                "data": res,
            }

        if kind == "airllm_use":
            arg_str = parsed.arg.strip()
            if arg_str.lower() in ("off", "disable", "false", "back", "reset"):
                self.reload_config({"app": {"brain": {"provider": "agy_cli", "model": "gemini-4-hydrogen-low"}}})
                self.store.record_audit("airllm.use_brain", "disabled", "Restored brain to agy_cli/gemini-4-hydrogen-low")
                return {
                    "reply": t("replies.airllm_use_disabled", provider="agy_cli", model="gemini-4-hydrogen-low"),
                    "mood": "relaxed",
                    "animation": "wave",
                    "state": "completed",
                }
            model_choice = arg_str or self.airllm.model or "deepseek-r1-32b"
            self.reload_config({
                "app": {
                    "brain": {"provider": "airllm", "model": model_choice},
                    "airllm": {"model": model_choice},
                }
            })
            self.store.record_audit("airllm.use_brain", "ok", f"Switched brain to airllm/{model_choice}")
            return {
                "reply": t("replies.airllm_use_enabled", model=model_choice),
                "mood": "happy",
                "animation": "happy_hop",
                "state": "completed",
            }

        if kind == "airllm_ask":
            prompt_txt = parsed.arg.strip()
            if not prompt_txt:
                return {"reply": t("replies.airllm_ask_prompt"), "mood": "thinking", "state": "awaiting_input"}
            self.set_avatar_state("thinking", mood="thinking", subtitle=t("ui.thinking"), animation="thinking")
            res = self.airllm.ask(prompt_txt, system_prompt="You are a concise, accurate assistant.")
            if not res.get("ok"):
                return {"reply": t("replies.airllm_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            return {
                "reply": t(
                    "replies.airllm_ask_ok",
                    reply=res.get("reply", ""),
                    model=res.get("model", self.airllm.model),
                    tokens=res.get("tokens", 0),
                    elapsed=res.get("elapsed", 0.0),
                ),
                "mood": "happy",
                "animation": "wave",
                "state": "completed",
                "data": res,
            }

        if kind == "t3_status":
            st = self.t3.status()
            if st.get("ok"):
                return {"reply": t("replies.t3_live", binary=st["binary"]), "mood": "happy", "animation": "wave", "state": "completed", "data": st}
            return {"reply": t("replies.t3_offline", reason=st.get("summary")), "mood": "sad", "state": "warning", "data": st}

        if kind == "t3_threads":
            res = self.t3.list_threads(project=parsed.arg or None, limit=8)
            if not res.get("ok"):
                return {"reply": t("replies.t3_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            threads = res.get("threads", [])
            if not threads:
                return {"reply": t("replies.t3_threads_empty"), "mood": "relaxed", "state": "completed", "data": res}
            active = sum(1 for th in threads if th.get("status") in ("running", "starting", "queued"))
            summary = "; ".join(f"{th['title']} ({th['status']})" for th in threads[:3])
            return {"reply": t("replies.t3_threads_list", count=res["count"], active=active, summary=summary), "mood": "happy", "state": "completed", "data": res}

        if kind == "t3_show":
            res = self.t3.show_thread(parsed.target_id, messages=5)
            if not res.get("ok"):
                return {"reply": t("replies.t3_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            return {"reply": t("replies.t3_thread_loaded", thread_id=parsed.target_id), "mood": "relaxed", "state": "completed", "data": res}

        if kind == "t3_start":
            if not parsed.arg:
                return {"reply": t("replies.t3_start_prompt"), "mood": "thinking", "state": "awaiting_input"}
            self.set_avatar_state("dispatching", mood="mischievous", animation="t3_hack")
            res = self.t3.start_thread(message=parsed.arg, title=f"[CAPRI] {parsed.arg[:48]}")
            if not res.get("ok"):
                return {"reply": t("replies.t3_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            return {"reply": t("replies.t3_started", thread_id=res.get("thread_id")), "mood": "happy", "animation": "t3_hack", "state": "executing", "data": res}

        if kind == "t3_send":
            res = self.t3.send_message(parsed.target_id, parsed.arg)
            if not res.get("ok"):
                return {"reply": t("replies.t3_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            return {"reply": t("replies.t3_sent", thread_id=parsed.target_id), "mood": "happy", "animation": "t3_hack", "state": "executing", "data": res}

        if kind == "t3_workflows":
            res = self.t3.list_workflows()
            if not res.get("ok"):
                return {"reply": t("replies.t3_error", error=res.get("error")), "mood": "sad", "state": "error", "data": res}
            return {"reply": t("replies.t3_workflows", count=res.get("count", 0)), "mood": "relaxed", "state": "completed", "data": res}

        # Default: Conversational Capri (Gemini 4 Hydrogen <-> Claude Haiku fallback, live streaming + instant thinking cue + on-demand vision!)
        use_vision = vision.needs_screen_vision(original_text, self.cfg, force=force_vision)
        prompt_text = vision.strip_see_command(original_text) if original_text.lstrip().lower().startswith("/see") else original_text
        thinking_cue = t("ui.peeking_screen") if use_vision else t("thinking_lines")
        if not thinking_cue or thinking_cue == "thinking_lines":
            thinking_cue = t("ui.thinking")
        self.set_avatar_state("thinking", mood="thinking", subtitle=thinking_cue, animation="thinking")

        if (
            speak_early
            and self.cfg.get("thinking_voice_enabled", True)
            and self.cfg.get("use_voice_cache", True)
            and not self.cfg.get("tts_muted", False)
            and voice_cache.lookup_cached_wav(thinking_cue, self.cfg) is not None
        ):
            self.enqueue_speech_async(thinking_cue, mood="thinking", animation="thinking", show_subtitle=False)

        screenshot_path: Path | None = None
        if use_vision:
            screenshot_path = vision.capture_screen_temp(self.cfg)

        memories = select_relevant_memories(self.store.list_memories(), prompt_text, max_items=5)
        mem_ctx = format_memories_for_prompt(memories)
        history = [
            {"role": m["role"], "content": m["content"]}
            for m in self.store.list_messages(limit=int(self.cfg.get("history_limit", 20)))[:-1]
        ]
        t3_note = t("ui.t3_connected") if self.t3.is_available() else t("ui.t3_offline")

        def _on_partial(partial_clean: str) -> None:
            self.set_avatar_state("streaming", mood="happy", subtitle=partial_clean)
            if speak_early and spoken_prefix_out is not None and not spoken_prefix_out:
                m = re.match(r"^(.{18,}?[.!?~])(?:\s|$)", partial_clean)
                if m:
                    first_sentence = m.group(1).strip()
                    spoken_prefix_out.append(first_sentence)
                    self.enqueue_speech_async(first_sentence, mood="happy", show_subtitle=False)

        try:
            res = llm.generate_reply(
                user_text=prompt_text,
                cfg=self.cfg,
                history=history,
                i18n=self.i18n,
                memory_context=mem_ctx,
                t3_summary=t3_note,
                t3_bridge=self.t3,
                image_path=screenshot_path,
                on_partial=_on_partial if enable_streaming else None,
            )
        finally:
            if screenshot_path is not None:
                try:
                    screenshot_path.unlink(missing_ok=True)
                except Exception:
                    pass

        t3_result = None
        state = "completed"
        anim = res.get("animation")
        if res.get("t3_action"):
            t3_result = self._run_llm_t3_action(res["t3_action"])
            if t3_result.get("ok"):
                state = "executing" if res["t3_action"].get("action") in ("start", "send") else "completed"
                anim = "t3_hack"
            elif t3_result.get("queued_for_approval"):
                state = "awaiting_input"
                anim = "thinking"
            else:
                state = "warning"
                anim = "annoyed"

        return {
            "reply": res["text"],
            "mood": res["mood"],
            "animation": anim,
            "state": state,
            "source": res["provider"],
            "vision_used": screenshot_path is not None,
            "data": {**res, "t3_result": t3_result, "kev_triage": kev_triage},
        }
