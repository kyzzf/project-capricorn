"""Tests for CAPRI's standalone external T3 Code bridge (capri/t3_bridge.py)."""
from __future__ import annotations

import json
import subprocess
from unittest.mock import patch

from capri.config import load_config
from capri.t3_bridge import T3Bridge


def test_t3_bridge_mocked_cli_operations():
    cfg = load_config()
    bridge = T3Bridge(cfg)
    bridge._resolved_binary = "/usr/local/bin/t3"

    mock_threads = [
        {
            "threadId": "thr-1",
            "title": "Fix auth bug",
            "status": "running",
            "model": "gemini-4-neon",
            "providerInstanceId": "antigravity",
            "link": "https://app.t3.codes/threads/env/thr-1",
            "updatedAt": "2026-12-05T18:00:00Z",
            "settled": False,
        }
    ]
    fake_proc = subprocess.CompletedProcess(
        args=["t3"], returncode=0, stdout=json.dumps(mock_threads), stderr=""
    )
    with patch("subprocess.run", return_value=fake_proc) as run_mock:
        res = bridge.list_threads(project="/tmp/proj")
        assert res["ok"] is True
        assert res["count"] == 1
        assert res["threads"][0]["thread_id"] == "thr-1"
        called_cmd = run_mock.call_args[0][0]
        assert called_cmd[:3] == ["/usr/local/bin/t3", "thread", "list"]
        assert "--json" in called_cmd

    start_proc = subprocess.CompletedProcess(
        args=["t3"],
        returncode=0,
        stdout=json.dumps({"threadId": "thr-new", "link": "https://app.t3.codes/threads/env/thr-new", "status": "starting"}),
        stderr="",
    )
    with patch("subprocess.run", return_value=start_proc) as run_mock:
        started = bridge.start_thread(project="/tmp/proj", message="Build tests", title="[CAPRI] Build tests")
        assert started["ok"] is True
        assert started["thread_id"] == "thr-new"
        assert run_mock.call_args[1]["input"] == "Build tests"


def test_t3_bridge_live_readonly_status_if_installed():
    cfg = load_config()
    bridge = T3Bridge(cfg)
    st = bridge.status()
    assert "available" in st
    if st["available"]:
        assert st["ok"] is True
        assert st["binary"]
