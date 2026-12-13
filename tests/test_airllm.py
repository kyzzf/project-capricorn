"""Tests for AirLLM (`kyzzf/airllm-local`) worker, bridge, LLM provider, commands, API, and i18n."""
from __future__ import annotations

import json
import shutil
import struct
import sys
import threading
import time
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

import numpy as np
import requests
import yaml

from capri import airllm_bridge, airllm_worker, llm
from capri.airllm_bridge import AirLLMBridge
from capri.companion import CapriCompanion
from capri.config import load_config
from capri.core.commands import parse_command
from capri.i18n import LanguagePack
from capri.viewer import ViewerServer


def _isolated_cfg(tmp_path: Path) -> dict:
    cfg_dir = tmp_path / "config"
    shutil.copytree(Path(__file__).resolve().parent.parent / "config", cfg_dir)
    cfg = load_config(cfg_dir)
    cfg["tts"] = "system"
    cfg["tts_muted"] = True
    cfg["asr"] = "none"
    cfg["airllm"]["storage_dir"] = str(tmp_path / "airllm_store")
    return cfg


def test_layout_resolution_slugging_shard_scan_and_thinking(tmp_path: Path):
    # 1. Explicit/detected airllm-local repo layout
    repo_dir = tmp_path / "airllm-local"
    (repo_dir / "models" / "shards" / "deepseek-r1-32b" / "splitted_model.4bit").mkdir(parents=True)
    (repo_dir / "models" / "shards" / "deepseek-r1-32b" / "splitted_model.4bit" / "layer0.safetensors").write_bytes(b"x" * 1024)
    (repo_dir / "models" / "shards" / "org__custom-14b" / "splitted_model.4bit").mkdir(parents=True)
    (repo_dir / "run_airllm.py").write_text("# marker\n", encoding="utf-8")

    layout_repo = airllm_worker.resolve_layout(repo_path=str(repo_dir), base_root=tmp_path)
    assert layout_repo["layout"] == "airllm_local"
    assert layout_repo["hf_home"] == repo_dir / "models" / "hf_cache"
    assert layout_repo["shards_root"] == repo_dir / "models" / "shards"
    assert layout_repo["tmp_dir"] == repo_dir / "cache" / "tmp"

    models = airllm_worker.scan_models(layout_repo)
    by_id = {m["id"]: m for m in models}
    assert by_id["deepseek-r1-32b"]["installed"] is True
    assert by_id["deepseek-r1-32b"]["variants"] == ["splitted_model.4bit"]
    assert by_id["deepseek-r1-70b"]["installed"] is False
    assert by_id["org__custom-14b"]["preset"] is False
    assert by_id["org__custom-14b"]["repo_id"] == "org/custom-14b"

    # 2. Standalone layout
    standalone_dir = tmp_path / "standalone_airllm"
    layout_sa = airllm_worker.resolve_layout(repo_path="", storage_dir=str(standalone_dir), base_root=tmp_path)
    assert layout_sa["layout"] == "standalone"
    assert layout_sa["shards_root"] == standalone_dir / "shards"

    # 3. Model slugging
    rid, slug, sdir = airllm_worker.resolve_model("qwen3-32b", layout_sa["shards_root"])
    assert rid == "Qwen/Qwen3-32B"
    assert slug == "qwen3-32b"
    assert sdir == layout_sa["shards_root"] / "qwen3-32b"

    rid2, slug2, _ = airllm_worker.resolve_model("NousResearch/Hermes-3", layout_sa["shards_root"])
    assert rid2 == "NousResearch/Hermes-3"
    assert slug2 == "nousresearch__hermes-3"

    # 4. <think>...</think> splitting (complete, streaming, truncated)
    th, ans = airllm_worker.split_thinking("<think>step 1\nstep 2</think>\n[mood:happy] Ready!")
    assert th == "step 1\nstep 2"
    assert ans == "[mood:happy] Ready!"

    _, vis_stream = airllm_worker.split_thinking("<think>still thinking...", streaming=True)
    assert vis_stream == ""

    _, vis_stream2 = airllm_worker.split_thinking("<think>done</think> Hello Maxi", streaming=True)
    assert vis_stream2 == "Hello Maxi"

    th_trunc, ans_trunc = airllm_worker.split_thinking("<think>Truncated reasoning only", streaming=False)
    assert th_trunc == "Truncated reasoning only"
    assert ans_trunc == "Truncated reasoning only"


def test_safetensors_seek_read_from_synthetic_shard(tmp_path: Path):
    arr_a = np.array([[1.5, -2.25], [3.0, 4.75]], dtype=np.float32)
    arr_b = np.array([10, 20, 30], dtype=np.int32)
    bytes_a = arr_a.tobytes()
    bytes_b = arr_b.tobytes()

    header = {
        "__metadata__": {"format": "pt"},
        "layer.weight": {"dtype": "F32", "shape": [2, 2], "data_offsets": [0, len(bytes_a)]},
        "layer.ids": {"dtype": "I32", "shape": [3], "data_offsets": [len(bytes_a), len(bytes_a) + len(bytes_b)]},
    }
    header_bytes = json.dumps(header).encode("utf-8")
    shard_path = tmp_path / "model-00001-of-00001.safetensors"
    with open(shard_path, "wb") as fp:
        fp.write(struct.pack("<Q", len(header_bytes)))
        fp.write(header_bytes)
        fp.write(bytes_a)
        fp.write(bytes_b)

    class _FakeTensor:
        def __init__(self, np_arr: np.ndarray):
            self.arr = np_arr

        def reshape(self, shape: tuple[int, ...]) -> np.ndarray:
            return self.arr.reshape(shape)

    fake_torch = SimpleNamespace(
        bfloat16="bf16",
        float16=np.float16,
        float32=np.float32,
        float64=np.float64,
        int8=np.int8,
        uint8=np.uint8,
        int16=np.int16,
        int32=np.int32,
        int64=np.int64,
        bool=np.bool_,
        empty=lambda shape, dtype=None: np.empty(shape, dtype=dtype),
        frombuffer=lambda raw, dtype=None: _FakeTensor(np.frombuffer(raw, dtype=dtype).copy()),
    )

    with patch.dict(sys.modules, {"torch": fake_torch}):
        data_start, parsed_header = airllm_worker._read_safetensors_header(shard_path)
        assert data_start == 8 + len(header_bytes)
        assert "layer.weight" in parsed_header
        tensors = airllm_worker._read_tensors_from_shard(shard_path, ["layer.ids"])
        assert list(tensors.keys()) == ["layer.ids"]
        np.testing.assert_array_equal(tensors["layer.ids"], arr_b)


def test_local_stdio_worker_roundtrip_streaming_and_prepare_cancel(tmp_path: Path):
    mock_worker = tmp_path / "mock_worker.py"
    mock_worker.write_text(
        """
import json, sys, time

PREFIX = "__CAPRI_AIRLLM_EVENT__:"
argv = sys.argv[1:]

def emit(obj):
    sys.stdout.write(PREFIX + json.dumps(obj) + "\\n")
    sys.stdout.flush()

if "--probe" in argv:
    emit({
        "type": "probe",
        "ok": True,
        "airllm_installed": True,
        "cuda_available": True,
        "device_name": "NVIDIA GeForce RTX 3080",
        "vram_total_gb": 10.0,
        "free_gb": 220.0,
        "packages": {"airllm": True, "torch": True, "transformers": True},
        "models": [{"id": "deepseek-r1-32b", "repo_id": "deepseek-ai/DeepSeek-R1-Distill-Qwen-32B", "notes": "mock", "preset": True, "installed": True, "variants": ["splitted_model.4bit"], "size_gb": 18.2, "shard_dir": "/tmp/mock"}],
    })
    sys.exit(0)

if "--prepare" in argv:
    emit({"type": "progress", "stage": "splitting_start", "completed_layers": 0, "total_layers": 4, "percent": 0.0})
    for i in range(1, 5):
        time.sleep(0.15)
        emit({"type": "progress", "stage": "layer_split", "layer": f"model.layers.{i}.", "completed_layers": i, "total_layers": 4, "percent": i * 25.0})
    emit({"type": "progress", "stage": "done", "completed_layers": 4, "total_layers": 4, "percent": 100.0, "size_gb": 18.2})
    sys.exit(0)

if "--stdio" in argv:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        rid = req.get("id", "")
        op = req.get("op", "")
        if op == "load":
            print("NOISY_LIBRARY_BANNER_SHOULD_NOT_BREAK_PROTOCOL", flush=True)
            emit({"id": rid, "type": "response", "op": "load", "ok": True, "model": req.get("model"), "repo_id": "deepseek-ai/DeepSeek-R1-Distill-Qwen-32B", "compression": req.get("compression", "4bit")})
        elif op == "generate":
            for chunk in ["<think>internal", " chain</think>", "[mood:happy] ", "Layer streaming ", "works!"]:
                emit({"id": rid, "type": "token", "chunk": chunk})
            emit({
                "id": rid,
                "type": "response",
                "op": "generate",
                "ok": True,
                "model": "deepseek-r1-32b",
                "raw_reply": "<think>internal chain</think>[mood:happy] Layer streaming works!",
                "thinking": "internal chain",
                "reply": "[mood:happy] Layer streaming works!",
                "tokens": 6,
                "elapsed": 0.4,
                "sec_per_tok": 0.067,
                "peak_vram_gb": 3.4,
            })
        elif op == "unload":
            emit({"id": rid, "type": "response", "op": "unload", "ok": True, "unloaded": True})
        elif op == "shutdown":
            emit({"id": rid, "type": "response", "op": "shutdown", "ok": True})
            break
""",
        encoding="utf-8",
    )

    airllm_bridge.reset_airllm_bridge()
    cfg = _isolated_cfg(tmp_path)
    bridge = AirLLMBridge(cfg)

    with patch("capri.airllm_bridge.WORKER_SCRIPT", mock_worker):
        probed = bridge.probe()
        assert probed["ok"] is True
        assert probed["cuda_available"] is True
        assert "RTX 3080" in probed["device_name"]

        conn = bridge.connect(model="deepseek-r1-32b", compression="4bit", async_load=False)
        assert conn["ok"] is True
        assert bridge.summary()["connected"] is True

        partials: list[str] = []
        gen = bridge.ask("Hello AirLLM", on_partial=partials.append)
        assert gen["ok"] is True
        assert gen["reply"] == "[mood:happy] Layer streaming works!"
        assert gen["thinking"] == "internal chain"
        assert gen["peak_vram_gb"] == 3.4
        assert any("Layer streaming" in p for p in partials)
        assert all("<think>" not in p for p in partials)
        assert any("NOISY_LIBRARY_BANNER" in log for log in bridge.summary()["worker_logs"])

        disc = bridge.disconnect()
        assert disc["ok"] is True
        assert bridge.summary()["connected"] is False

        # Background prepare + cancel
        started = bridge.start_prepare(model="deepseek-r1-32b", compression="4bit")
        assert started["ok"] is True
        time.sleep(0.25)
        cancelled = bridge.cancel_prepare()
        assert cancelled["ok"] is True
        assert cancelled["cancelled"] is True
        assert bridge.summary()["prepare_job"]["running"] is False

        bridge.shutdown()


def test_remote_http_server_and_bearer_auth(tmp_path: Path):
    layout = airllm_worker.resolve_layout(storage_dir=str(tmp_path / "remote_store"), base_root=tmp_path)

    class _FakeRuntime:
        def __init__(self):
            self.loaded = False
            self.model_id = ""

        def state_dict(self):
            return {
                "loaded": self.loaded,
                "model": self.model_id,
                "repo_id": "Qwen/Qwen3-32B" if self.loaded else "",
                "compression": "4bit" if self.loaded else "none",
            }

        def load(self, model_name, layout, **kwargs):
            self.loaded = True
            self.model_id = model_name
            return {"ok": True, **self.state_dict()}

        def unload(self):
            self.loaded = False
            self.model_id = ""
            return {"ok": True, "unloaded": True}

        def generate(self, messages, *, max_new_tokens=256, on_token=None):
            if on_token is not None:
                on_token("<think>check</think>")
                on_token("Remote 3080 reply!")
            return {
                "ok": True,
                "model": self.model_id,
                "repo_id": "Qwen/Qwen3-32B",
                "raw_reply": "<think>check</think>Remote 3080 reply!",
                "thinking": "check",
                "reply": "Remote 3080 reply!",
                "tokens": 4,
                "elapsed": 0.2,
                "sec_per_tok": 0.05,
                "peak_vram_gb": 4.1,
            }

    rt = _FakeRuntime()
    server = airllm_worker.make_http_server("127.0.0.1", 0, runtime=rt, layout=layout, api_key="secret-3080")
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        base_url = f"http://127.0.0.1:{port}"
        # Missing / wrong bearer token rejected
        unauth = requests.get(f"{base_url}/health", timeout=5)
        assert unauth.status_code == 401

        # OpenAI-compat endpoint also rejects without key, accepts with key
        headers = {"Authorization": "Bearer secret-3080"}
        oai_load = requests.post(f"{base_url}/load", json={"model": "qwen3-32b"}, headers=headers, timeout=5)
        assert oai_load.status_code == 200 and oai_load.json()["ok"] is True

        oai_chat = requests.post(
            f"{base_url}/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers=headers,
            timeout=5,
        )
        assert oai_chat.status_code == 200
        assert oai_chat.json()["choices"][0]["message"]["content"] == "Remote 3080 reply!"

        # Bridge in remote mode
        airllm_bridge.reset_airllm_bridge()
        cfg = _isolated_cfg(tmp_path)
        cfg["airllm"]["mode"] = "remote"
        cfg["airllm"]["remote_url"] = base_url
        with patch.dict("os.environ", {"AIRLLM_API_KEY": "secret-3080"}):
            bridge = AirLLMBridge(cfg)
            probed = bridge.probe()
            assert probed["ok"] is True
            assert bridge.summary()["connected"] is True

            partials: list[str] = []
            gen = bridge.ask("Ping remote", on_partial=partials.append)
            assert gen["ok"] is True
            assert gen["reply"] == "Remote 3080 reply!"
            assert any("Remote 3080 reply!" in p for p in partials)

            disc = bridge.disconnect()
            assert disc["ok"] is True
            assert bridge.summary()["connected"] is False
    finally:
        server.shutdown()
        server.server_close()
        airllm_bridge.reset_airllm_bridge()


def test_llm_provider_airllm_tags_and_fallback(tmp_path: Path):
    airllm_bridge.reset_airllm_bridge()
    cfg = _isolated_cfg(tmp_path)
    cfg["llm_provider"] = "airllm"
    cfg["model"] = "deepseek-r1-32b"
    cfg["llm_fallback_provider"] = ""

    bridge = airllm_bridge.get_airllm_bridge(cfg)
    bridge._connected = True
    bridge._active_model = "deepseek-r1-32b"

    chk = llm.check(cfg)
    assert chk["ok"] is True
    assert chk["provider"] == "airllm"

    with patch.object(
        bridge,
        "generate",
        return_value={
            "ok": True,
            "model": "deepseek-r1-32b",
            "reply": "[mood:mischievous] [anim:t3_hack] Streaming on RTX 3080~ [t3:threads]",
            "thinking": "checked local GPU",
            "tokens": 11,
            "elapsed": 0.9,
            "sec_per_tok": 0.08,
            "peak_vram_gb": 3.2,
        },
    ):
        res = llm.generate_reply(user_text="show threads", cfg=cfg, history=[])
        assert res["fallback"] is False
        assert res["provider"] == "airllm"
        assert res["mood"] == "mischievous"
        assert res["animation"] == "t3_hack"
        assert res["t3_action"] == {"action": "threads", "arg": ""}
        assert res["text"] == "Streaming on RTX 3080~"
        assert res["thinking"] == "checked local GPU"

    # When disconnected and auto_connect is False -> graceful fallback
    bridge._connected = False
    fb = llm.generate_reply(user_text="Hey Capri!", cfg=cfg, history=[])
    assert fb["fallback"] is True
    assert fb["provider"] == "deterministic"
    airllm_bridge.reset_airllm_bridge()


def test_airllm_commands_companion_and_viewer_api(tmp_path: Path):
    airllm_bridge.reset_airllm_bridge()
    assert parse_command("/airllm").kind == "airllm_status"
    assert parse_command("/airllm probe").kind == "airllm_status"
    assert parse_command("/airllm list").kind == "airllm_list"
    cmd_conn = parse_command("/airllm connect qwen3-32b 4bit")
    assert cmd_conn.kind == "airllm_connect" and cmd_conn.arg == "qwen3-32b 4bit"
    assert parse_command("/airllm disconnect").kind == "airllm_disconnect"
    assert parse_command("/airllm prepare deepseek-r1-32b 4bit").kind == "airllm_prepare"
    assert parse_command("/airllm use deepseek-r1-70b").kind == "airllm_use"
    assert parse_command("/airllm ask hello world").kind == "airllm_ask"
    assert parse_command("/capri airllm list").kind == "airllm_list"

    cfg = _isolated_cfg(tmp_path)
    cfg["llm_provider"] = "deterministic"
    comp = CapriCompanion(cfg, db_path=str(tmp_path / "capri.sqlite"))
    viewer = ViewerServer(comp, cfg, host="127.0.0.1", port=0, native_audio=False)
    base = viewer.start()

    try:
        # /api/state exposes airllm
        st = requests.get(f"{base}/api/state", timeout=5).json()
        assert "airllm" in st
        assert st["config_summary"]["airllm_mode"] == "local"

        # GET /api/airllm/models & /api/airllm/status
        models_res = requests.get(f"{base}/api/airllm/models", timeout=5).json()
        assert models_res["ok"] is True
        assert any(m["id"] == "deepseek-r1-32b" for m in models_res["models"])

        status_res = requests.get(f"{base}/api/airllm/status", timeout=5).json()
        assert "summary" in status_res

        # POST /api/airllm/config persists to isolated config
        cfg_res = requests.post(
            f"{base}/api/airllm/config",
            json={"model": "qwen3-32b", "low_vram": True},
            timeout=5,
        ).json()
        assert cfg_res["ok"] is True
        assert cfg_res["airllm"]["model"] == "qwen3-32b"
        assert cfg_res["airllm"]["low_vram"] is True

        # Mock connect / ask / disconnect / prepare endpoints
        with (
            patch.object(comp.airllm, "connect", return_value={"ok": True, "model": "qwen3-32b", "compression": "4bit"}),
            patch.object(comp.airllm, "ask", return_value={"ok": True, "model": "qwen3-32b", "reply": "AirLLM online!", "thinking": "", "tokens": 3, "elapsed": 0.2, "sec_per_tok": 0.06, "peak_vram_gb": 2.8}),
            patch.object(comp.airllm, "disconnect", return_value={"ok": True, "unloaded": True}),
            patch.object(comp.airllm, "start_prepare", return_value={"ok": True, "prepare_job": {"running": True, "model": "qwen3-32b", "compression": "4bit"}}),
            patch.object(comp.airllm, "cancel_prepare", return_value={"ok": True, "cancelled": True}),
        ):
            c_res = requests.post(f"{base}/api/airllm/connect", json={"model": "qwen3-32b"}, timeout=5).json()
            assert c_res["ok"] is True and c_res["model"] == "qwen3-32b"

            a_res = requests.post(f"{base}/api/airllm/ask", json={"prompt": "Hello"}, timeout=5).json()
            assert a_res["ok"] is True and a_res["reply"] == "AirLLM online!"

            p_res = requests.post(f"{base}/api/airllm/prepare", json={"model": "qwen3-32b"}, timeout=5).json()
            assert p_res["ok"] is True

            pc_res = requests.post(f"{base}/api/airllm/prepare/cancel", json={}, timeout=5).json()
            assert pc_res["ok"] is True

            d_res = requests.post(f"{base}/api/airllm/disconnect", json={}, timeout=5).json()
            assert d_res["ok"] is True

            # Companion slash command smoke check
            chat_conn = comp.handle_input("/airllm connect qwen3-32b 4bit", speak_reply=False)
            assert chat_conn["ok"] is True and "qwen3-32b" in chat_conn["reply"]

        # POST /api/airllm/use_brain toggles brain provider cleanly
        use_on = requests.post(f"{base}/api/airllm/use_brain", json={"enabled": True, "model": "qwen3-32b"}, timeout=5).json()
        assert use_on["ok"] is True
        assert use_on["state"]["config_summary"]["llm_provider"] == "airllm"
        assert use_on["state"]["config_summary"]["model"] == "qwen3-32b"

        use_off = requests.post(f"{base}/api/airllm/use_brain", json={"enabled": False}, timeout=5).json()
        assert use_off["ok"] is True
        assert use_off["state"]["config_summary"]["llm_provider"] == "agy_cli"
    finally:
        viewer.stop()
        comp.store.close()
        airllm_bridge.reset_airllm_bridge()


def test_airllm_i18n_en_and_sv_parity():
    repo_root = Path(__file__).resolve().parent.parent
    en_raw = yaml.safe_load((repo_root / "lang" / "en.yaml").read_text(encoding="utf-8"))
    sv_raw = yaml.safe_load((repo_root / "lang" / "sv.yaml").read_text(encoding="utf-8"))

    assert en_raw["ui"]["tabs"]["airllm"] == "AirLLM"
    assert sv_raw["ui"]["tabs"]["airllm"] == "AirLLM"

    en_tab_keys = set(en_raw["ui"]["airllm_tab"].keys())
    sv_tab_keys = set(sv_raw["ui"]["airllm_tab"].keys())
    assert en_tab_keys == sv_tab_keys and len(en_tab_keys) >= 25

    en_air_replies = {k for k in en_raw["replies"].keys() if k.startswith("airllm_")}
    sv_air_replies = {k for k in sv_raw["replies"].keys() if k.startswith("airllm_")}
    assert en_air_replies == sv_air_replies and len(en_air_replies) >= 10

    pack_sv = LanguagePack("lang", locale="sv")
    assert "airllm-local" in pack_sv.t("ui.airllm_tab.subtitle")
