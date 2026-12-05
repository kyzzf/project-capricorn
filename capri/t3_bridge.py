"""External T3 Code Bridge — interacts with a running T3 Code server strictly via the `t3` CLI.

CAPRI is completely standalone and NOT built from or inside T3 Code.
All communication goes through T3 Code's official CLI (`t3 thread`, `t3 workflow`, `t3 project`, `t3 status`).
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any


class T3Bridge:
    """External adapter around the official `t3` CLI."""

    def __init__(self, cfg: dict[str, Any]):
        t3_cfg = cfg.get("t3", {})
        self.enabled: bool = bool(t3_cfg.get("enabled", True))
        self.binary_name: str = str(t3_cfg.get("binary", "t3"))
        self.default_project: str = str(t3_cfg.get("default_project", "."))
        self.base_dir: str = str(t3_cfg.get("base_dir", "") or "").strip()
        self.timeout: int = int(t3_cfg.get("timeout", 45))
        self._resolved_binary: str | None = self._find_binary()

    def _find_binary(self) -> str | None:
        if not self.enabled:
            return None
        found = shutil.which(self.binary_name)
        if found:
            return found
        candidates = [
            Path.home() / ".local" / "bin" / "t3",
            Path.home() / ".local" / "bin" / "t3.exe",
            Path.home() / ".local" / "bin" / "t3.cmd",
            Path("/usr/local/bin/t3"),
            Path("/opt/homebrew/bin/t3"),
        ]
        if platform.system() == "Windows":
            appdata = os.environ.get("APPDATA")
            local_appdata = os.environ.get("LOCALAPPDATA")
            if appdata:
                candidates.extend([
                    Path(appdata) / "npm" / "t3.cmd",
                    Path(appdata) / "npm" / "t3.exe",
                ])
            if local_appdata:
                candidates.extend([
                    Path(local_appdata) / "Programs" / "T3 Code" / "t3.exe",
                    Path(local_appdata) / "Programs" / "t3" / "t3.exe",
                    Path(local_appdata) / "t3" / "t3.exe",
                    Path(local_appdata) / "Microsoft" / "WinGet" / "Links" / "t3.exe",
                ])
        for candidate in candidates:
            if candidate.exists() and (platform.system() == "Windows" or os.access(candidate, os.X_OK)):
                return str(candidate)
        return None

    def is_available(self) -> bool:
        if not self.enabled:
            return False
        if not self._resolved_binary:
            self._resolved_binary = self._find_binary()
        return self._resolved_binary is not None

    def _run(self, args: list[str], *, input_text: str | None = None, timeout: int | None = None) -> dict[str, Any]:
        if not self.is_available():
            return {
                "ok": False,
                "error": "T3 Code CLI (`t3`) not found. Install T3 Code or set `t3.binary` in config/app.yaml.",
            }
        cmd = [self._resolved_binary, *args]
        extra: dict[str, Any] = {}
        if platform.system() == "Windows":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if flags:
                extra["creationflags"] = flags
        try:
            proc = subprocess.run(
                cmd,
                input=input_text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout or self.timeout,
                check=False,
                **extra,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"`t3 {' '.join(args[:2])}` timed out after {timeout or self.timeout}s."}
        except OSError as exc:
            return {"ok": False, "error": f"Failed to execute `t3`: {exc}"}

        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        if proc.returncode != 0:
            return {
                "ok": False,
                "returncode": proc.returncode,
                "error": stderr or stdout or f"`t3` exited with code {proc.returncode}",
                "stdout": stdout,
            }

        data: Any = None
        if stdout:
            try:
                data = json.loads(stdout)
            except json.JSONDecodeError:
                data = stdout
        return {"ok": True, "data": data, "raw": stdout}

    def _base_dir_flags(self) -> list[str]:
        return ["--base-dir", self.base_dir] if self.base_dir else []

    def status(self) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "available": False, "enabled": False, "summary": "T3 bridge disabled in config."}
        if not self.is_available():
            return {
                "ok": False,
                "available": False,
                "enabled": True,
                "binary": None,
                "summary": "T3 Code CLI (`t3`) not found on PATH or ~/.local/bin.",
            }
        res = self._run(["status"])
        return {
            "ok": res["ok"],
            "available": True,
            "enabled": True,
            "binary": self._resolved_binary,
            "default_project": self.default_project,
            "summary": res.get("raw") if res["ok"] else res.get("error"),
        }

    def list_threads(self, project: str | None = None, limit: int = 20) -> dict[str, Any]:
        target = project or self.default_project
        args = ["thread", "list", *self._base_dir_flags(), "--project", target, "--json"]
        res = self._run(args)
        if not res["ok"]:
            return res
        threads = res.get("data") if isinstance(res.get("data"), list) else []
        trimmed = [
            {
                "thread_id": t.get("threadId"),
                "title": t.get("title"),
                "status": t.get("status"),
                "model": t.get("model"),
                "provider": t.get("providerInstanceId"),
                "link": t.get("link"),
                "updated_at": t.get("updatedAt"),
                "settled": bool(t.get("settled", False)),
            }
            for t in threads[:limit]
        ]
        return {"ok": True, "project": target, "count": len(threads), "threads": trimmed}

    def show_thread(self, thread_id: str, messages: int = 8) -> dict[str, Any]:
        if not thread_id.strip():
            return {"ok": False, "error": "thread_id is required."}
        args = ["thread", "show", *self._base_dir_flags(), "--messages", str(messages), "--json", thread_id.strip()]
        return self._run(args)

    def start_thread(
        self,
        *,
        project: str | None = None,
        message: str,
        title: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        worktree: str | None = None,
        branch: str | None = None,
        wait: bool = False,
    ) -> dict[str, Any]:
        target = project or self.default_project
        args = ["thread", "start", *self._base_dir_flags(), "--json"]
        if title:
            args.extend(["--title", title])
        if provider and model:
            args.extend(["--provider", provider, "--model", model])
        elif model:
            args.extend(["--model", model])
        if worktree:
            args.extend(["--worktree", worktree])
        if branch:
            args.extend(["--branch", branch])
        if wait:
            args.append("--wait")
        args.extend([target, "-"])

        res = self._run(args, input_text=message, timeout=180 if wait else self.timeout)
        if not res["ok"]:
            return res
        data = res.get("data")
        if isinstance(data, dict):
            return {
                "ok": True,
                "thread_id": data.get("threadId") or data.get("id"),
                "link": data.get("link"),
                "status": data.get("status"),
                "reply": data.get("reply") or data.get("output"),
                "data": data,
            }
        return {"ok": True, "thread_id": str(data), "data": data}

    def send_message(self, thread_id: str, message: str, *, wait: bool = False) -> dict[str, Any]:
        if not thread_id.strip():
            return {"ok": False, "error": "thread_id is required."}
        args = ["thread", "send", *self._base_dir_flags(), "--json"]
        if wait:
            args.append("--wait")
        args.extend([thread_id.strip(), "-"])
        return self._run(args, input_text=message, timeout=180 if wait else self.timeout)

    def list_workflows(self) -> dict[str, Any]:
        args = ["workflow", "list", *self._base_dir_flags(), "--json"]
        res = self._run(args)
        if not res["ok"]:
            return res
        runs = res.get("data") if isinstance(res.get("data"), list) else []
        return {"ok": True, "count": len(runs), "workflows": runs[:20]}

    def list_workflow_questions(self) -> dict[str, Any]:
        args = ["workflow", "questions", *self._base_dir_flags(), "--json"]
        return self._run(args)

    def add_project(self, path: str) -> dict[str, Any]:
        args = ["project", "add", *self._base_dir_flags(), path]
        return self._run(args)
