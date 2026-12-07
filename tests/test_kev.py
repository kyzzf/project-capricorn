"""Tests for CAPRI's Kev (jaredpalmer/kev) System One decision engine integration."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import requests

from capri import kev_engine
from capri.companion import CapriCompanion
from capri.config import load_config
from capri.core.blackwall import classify_action_risk, evaluate_dispatch_permission
from capri.core.engrams import DEFAULT_CAPRI_ENGRAMS
from capri.core.soulkiller import synthesize
from capri.viewer import ViewerServer


def _base_cfg() -> dict[str, Any]:
    cfg = load_config()
    cfg["language"] = "en"
    cfg["llm_provider"] = "deterministic"
    cfg["tts"] = "system"
    cfg["tts_muted"] = True
    cfg["asr"] = "none"
    cfg["kev"] = {**kev_engine.DEFAULT_KEV_CONFIG, "mode": "off"}
    return cfg


def test_blackwall_semantic_risk_with_kev_classifier():
    # Paraphrased threat that bypasses literal regexes
    text = "nuke the live customer database and clear every user account"
    assert classify_action_risk(text)[0] == "none"

    cat, reason = classify_action_risk(
        text,
        semantic_classifier=lambda t: ("destructive", "Kev BLACKWALL detected destructive risk (p=0.81)"),
    )
    assert cat == "destructive"
    assert "Kev BLACKWALL" in (reason or "")

    policy = {
        "autonomy_level": "AUTONOMOUS",
        "global_paused": False,
        "max_concurrent_tasks": 3,
        "max_tokens_per_task": 16000,
        "max_daily_tokens": 250000,
        "max_loop_depth": 4,
        "require_approval_for_destructive": True,
        "require_approval_for_external": True,
        "custom_restrictions": [],
    }
    verdict = evaluate_dispatch_permission(
        policy=policy,
        daily_tokens_used=0,
        task_text=text,
        prompt_approved=True,
        estimated_tokens=1000,
        active_executions=0,
        semantic_risk_classifier=lambda t: ("destructive", "Kev flagged destructive operation"),
    )
    assert verdict.outcome == "requires_approval"
    assert verdict.risk_category == "destructive"


def test_soulkiller_blends_kev_triage():
    triage = {
        "ok": True,
        "backend": "local",
        "model": "jaredpalmer/kev-0.8b",
        "latency_ms": 142.0,
        "recommended_mode": "CONVERGENCE",
        "complexity_score": 76,
        "complexity_confidence": 0.65,
        "needs_clarification": True,
        "clarification_prob": 0.81,
        "lead_engram": "visionary",
        "engram_probabilities": {"visionary": 0.72, "engineer": 0.28},
        "ranked_engrams": ["visionary", "engineer"],
    }
    out = synthesize(
        request="Rework how desktop notifications behave",
        engrams=DEFAULT_CAPRI_ENGRAMS,
        memories=[],
        kev_triage=triage,
    )
    assert out["synthesis"]["mode"] == "CONVERGENCE"
    assert "Visionary" in out["synthesis"]["selected_engrams"]
    assert out["synthesis"]["kev_triage"]["model"] == "jaredpalmer/kev-0.8b"
    assert len(out["clarifications"]) == 1
    assert "Kev flagged" in out["clarifications"][0]["question"]


def test_companion_kev_fast_reply_and_systemone_http_endpoint(monkeypatch, tmp_path: Path):
    cfg = _base_cfg()
    cfg["kev"] = {**kev_engine.DEFAULT_KEV_CONFIG, "mode": "http", "server_url": "http://127.0.0.1:9999"}

    def _fake_decide(state, questions, cfg_in=None, *, purpose="systemone", allow_lazy_load=True):
        answers: dict[str, Any] = {}
        for qid, q in questions.items():
            qtype = q.get("type")
            if qid == "fast_intent":
                answers[qid] = {
                    "type": "choice",
                    "choice": "t3_capability",
                    "confidence": 0.88,
                    "probabilities": {"t3_capability": 0.90, "none": 0.10},
                }
            elif qid == "needs_vision":
                answers[qid] = {"type": "noul", "noul": 0.12}
            elif qid == "user_mood":
                answers[qid] = {
                    "type": "choice",
                    "choice": "playful",
                    "confidence": 0.75,
                    "probabilities": {"playful": 0.80, "curious": 0.20},
                }
            elif qtype == "noul":
                answers[qid] = {"type": "noul", "noul": 0.91}
            elif qtype == "choice":
                keys = list((q.get("criteria") or {}).keys()) or ["a"]
                answers[qid] = {
                    "type": "choice",
                    "choice": keys[0],
                    "confidence": 0.85,
                    "probabilities": {keys[0]: 0.90},
                }
            else:
                answers[qid] = {
                    "type": "score",
                    "score": 1.5,
                    "confidence": 0.70,
                    "legend": {"0": "low", "1": "mid", "2": "high"},
                    "probabilities": {"0": 0.0, "1": 0.5, "2": 0.5},
                }
        return {
            "ok": True,
            "backend": "http",
            "model": "kev-mock",
            "answers": answers,
            "usage": {"input_tokens": 24, "output_tokens": 18},
            "latency_ms": 19.4,
            "request_id": "req-test-1",
        }

    monkeypatch.setattr(kev_engine, "decide", _fake_decide)
    monkeypatch.setattr(kev_engine, "is_ready", lambda c: True)

    companion = CapriCompanion(cfg, db_path=str(tmp_path / "capri.sqlite"))
    viewer = ViewerServer(companion, cfg, host="127.0.0.1", port=0, native_audio=False)
    base = viewer.start()
    try:
        # 1. Natural phrasing that misses regex fast-replies gets routed by Kev to instant cached T3 capability reply
        res = companion.handle_input("are you able to drive t3 for me?", speak_reply=False)
        assert res["ok"] is True
        assert res["fast_reply"] is True
        assert "t3 code" in res["reply"].lower()

        # 2. TypeSafe-compatible POST /v1/systemone and GET /v1/models on Capri's server
        models_resp = requests.get(f"{base}/v1/models", timeout=5)
        assert models_resp.status_code == 200
        assert "models" in models_resp.json()

        sys1_resp = requests.post(
            f"{base}/v1/systemone",
            json={
                "state": "Shoes arrived late",
                "model": "kev-latest",
                "questions": {
                    "urgent": {"type": "noul", "instructions": "Is this urgent?"},
                    "team": {"type": "choice", "instructions": "Which team?", "criteria": {"shipping": None, "billing": None}},
                },
            },
            timeout=5,
        )
        assert sys1_resp.status_code == 200
        assert sys1_resp.headers.get("x-typesafe-request-id") == "req-test-1"
        body = sys1_resp.json()
        assert body["answers"]["urgent"]["noul"] == 0.91
        assert body["answers"]["team"]["choice"] == "shipping"

        # 3. Diagnostics & status endpoints include Kev
        st = requests.get(f"{base}/api/kev/status", timeout=5).json()
        assert st["ok"] is True
        assert st["backend"] == "http"

        # 4. Kit hook context exposes `decide`
        ctx = companion._hook_context()
        kit_dec = ctx["decide"]("hello", {"ok": {"type": "noul", "instructions": "Ok?"}})
        assert kit_dec["ok"] is True
        assert kit_dec["answers"]["ok"]["noul"] == 0.91
    finally:
        viewer.stop()
        companion.store.close()
