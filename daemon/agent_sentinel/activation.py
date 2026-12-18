from __future__ import annotations

import asyncio
import contextlib
import glob
import json
import os
import subprocess
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .github_actions import is_valid_github_url
from .protocol import Session


class SessionActivator:
    def focus(self, session: Session) -> dict[str, Any]:
        if session.provider == "github-actions" and is_valid_github_url(session.workspace_hint or ""):
            url = session.workspace_hint or ""
            subprocess.Popen(
                ["xdg-open", url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return {"accepted": True, "opened_url": url}

        window = self._matching_niri_window(session)
        if window is None:
            wez_result = self._activate_wezterm_pane(session)
            kitty_result = self._activate_kitty_tab(session)
            return {
                "accepted": False,
                "reason": "window_not_found",
                "session": asdict(session),
                "pane_activated": kitty_result or wez_result,
            }

        window_id = window.get("id")
        if not isinstance(window_id, int):
            return {"accepted": False, "reason": "invalid_window_id"}

        focus = subprocess.run(
            ["niri", "msg", "action", "focus-window", "--id", str(window_id)],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self._niri_env(),
        )

        wez_result = self._activate_wezterm_pane(session)
        kitty_result = self._activate_kitty_tab(session)
        pane_result = kitty_result or wez_result

        return {
            "accepted": focus.returncode == 0,
            "window_id": window_id,
            "window_title": window.get("title"),
            "pane_activated": pane_result,
            "stderr": focus.stderr.strip(),
        }

    def _activate_wezterm_pane(self, session: Session) -> dict[str, Any] | None:
        if not session.terminal_socket or not session.terminal_pane:
            return None
        if "wezterm" not in (session.terminal_app or "").lower():
            return None

        env = dict(os.environ)
        env["WEZTERM_UNIX_SOCKET"] = session.terminal_socket
        result = subprocess.run(
            ["wezterm", "cli", "activate-pane", "--pane-id", session.terminal_pane],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        return {"accepted": result.returncode == 0, "stderr": result.stderr.strip()}

    def _activate_kitty_tab(self, session: Session) -> dict[str, Any] | None:
        if not session.terminal_pane:
            return None
        if "kitty" not in (session.terminal_app or "").lower():
            return None

        cmd = ["kitty", "@"]
        sock_candidate = f"/tmp/kitty-{session.terminal_pid}" if session.terminal_pid else ""
        if sock_candidate and os.path.exists(sock_candidate):
            cmd.extend(["--to", f"unix:{sock_candidate}"])
        elif not os.environ.get("KITTY_LISTEN_ON"):
            return None
        cmd.extend(["focus-window", "--match", f"id:{session.terminal_pane}"])
        try:
            result = subprocess.run(
                cmd,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=1.0,
            )
            return {"accepted": result.returncode == 0, "stderr": result.stderr.strip()}
        except Exception as exc:
            return {"accepted": False, "stderr": str(exc)}

    def _matching_niri_window(self, session: Session) -> dict[str, Any] | None:
        windows = self._niri_windows()
        return self._match_window_in_list(session, windows)

    def _match_window_in_list(self, session: Session, windows: list[dict[str, Any]]) -> dict[str, Any] | None:
        if session.terminal_pid is not None:
            for window in windows:
                if window.get("pid") == session.terminal_pid:
                    return window

        project_root = session.project_root or ""
        project_name = Path(project_root).name if project_root else ""
        if project_name and self._allows_project_title_fallback(project_name):
            project_name_lower = project_name.lower()
            candidates: list[dict[str, Any]] = []
            for window in windows:
                title = str(window.get("title") or "").lower()
                if project_name_lower in title and self._window_matches_terminal(window, session):
                    candidates.append(window)
            if len(candidates) == 1:
                return candidates[0]

        if session.provider in ("agy", "antigravity") or (session.terminal_app or "").lower() == "antigravity":
            for window in windows:
                if str(window.get("app_id") or "").lower() == "antigravity":
                    return window

        return None

    def _niri_env(self) -> dict[str, str]:
        """Return environment with a valid NIRI_SOCKET, probing XDG_RUNTIME_DIR if unset."""
        env = dict(os.environ)
        existing = env.get("NIRI_SOCKET", "")
        if existing and os.path.exists(existing):
            return env
        runtime_dir = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        candidates = [p for p in glob.glob(os.path.join(runtime_dir, "niri.*.sock")) if os.path.exists(p)]
        if candidates:
            env["NIRI_SOCKET"] = max(candidates, key=os.path.getmtime)
        return env

    def _niri_windows(self) -> list[dict[str, Any]]:
        result = subprocess.run(
            ["niri", "msg", "-j", "windows"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self._niri_env(),
        )
        if result.returncode != 0:
            return []
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:
            return []
        return [item for item in payload if isinstance(item, dict)] if isinstance(payload, list) else []

    async def _niri_windows_async(self) -> list[dict[str, Any]]:
        if type(self)._niri_windows is not SessionActivator._niri_windows:
            return self._niri_windows()
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                "niri", "msg", "-j", "windows",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._niri_env(),
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=0.8)
            if proc.returncode != 0:
                return []
            payload = json.loads(stdout.decode("utf-8", errors="ignore"))
            return [item for item in payload if isinstance(item, dict)] if isinstance(payload, list) else []
        except TimeoutError:
            if proc:
                with contextlib.suppress(Exception):
                    proc.kill()
                    await proc.wait()
            return []
        except Exception:
            if proc:
                with contextlib.suppress(Exception):
                    proc.kill()
            return []

    @staticmethod
    def _window_matches_terminal(window: dict[str, Any], session: Session) -> bool:
        app_id = str(window.get("app_id") or "").lower()
        terminal_app = (session.terminal_app or "").lower()
        return not terminal_app or terminal_app in app_id or app_id in terminal_app or "term" in app_id

    @staticmethod
    def _allows_project_title_fallback(project_name: str) -> bool:
        normalized = project_name.strip().lower()
        if len(normalized) < 3:
            return False
        if normalized in {"home", "tmp", "var", "opt", "src", "workspace", "projects", "documents"}:
            return False
        user_name = os.environ.get("USER")
        return not user_name or normalized != user_name.lower()
