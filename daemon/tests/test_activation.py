from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_sentinel.activation import SessionActivator
from agent_sentinel.protocol import Session


def make_session(*, project_root: str | None, terminal_pid: int | None = None, terminal_app: str | None = "WezTerm") -> Session:
    return Session(
        session_id="session-1",
        provider="claude",
        project_root=project_root,
        title="session",
        status="running",
        current_task_id=None,
        workspace_hint=None,
        terminal_app=terminal_app,
        terminal_pid=terminal_pid,
        terminal_pane=None,
        terminal_socket=None,
        cli_pid=None,
        created_at="2026-05-12T00:00:00Z",
        updated_at="2026-05-12T00:00:00Z",
        last_event_at="2026-05-12T00:00:00Z",
        ended_at=None,
    )


class FakeSessionActivator(SessionActivator):
    def __init__(self, windows: list[dict]) -> None:
        self.windows = windows

    def _niri_windows(self) -> list[dict]:
        return self.windows


class SessionActivatorTests(unittest.TestCase):
    def test_exact_terminal_pid_wins_for_generic_project_name(self) -> None:
        activator = FakeSessionActivator(
            [
                {"id": 1, "title": "jk", "app_id": "org.wezfurlong.wezterm", "pid": 111},
                {"id": 2, "title": "Free Code", "app_id": "org.wezfurlong.wezterm", "pid": 222},
            ]
        )

        window = activator._matching_niri_window(make_session(project_root="/home/jk", terminal_pid=222))

        self.assertIsNotNone(window)
        self.assertEqual(window["id"], 2)

    def test_generic_home_project_name_does_not_guess_by_title(self) -> None:
        activator = FakeSessionActivator(
            [
                {"id": 1, "title": "jk", "app_id": "org.wezfurlong.wezterm", "pid": 111},
            ]
        )

        with patch.dict(os.environ, {"USER": "jk"}):
            window = activator._matching_niri_window(make_session(project_root="/home/jk"))

        self.assertIsNone(window)

    def test_title_fallback_requires_unique_candidate(self) -> None:
        activator = FakeSessionActivator(
            [
                {"id": 1, "title": "Folo", "app_id": "org.wezfurlong.wezterm", "pid": 111},
                {"id": 2, "title": "Folo logs", "app_id": "org.wezfurlong.wezterm", "pid": 222},
            ]
        )

        window = activator._matching_niri_window(make_session(project_root="/home/jk/Projects/life/Folo"))

        self.assertIsNone(window)

    def test_focus_calls_activate_kitty_tab_after_niri_focus(self) -> None:
        activator = FakeSessionActivator(
            [
                {"id": 42, "title": "kitty win", "app_id": "kitty", "pid": 555},
            ]
        )
        session = make_session(project_root="/home/jk/project", terminal_pid=555, terminal_app="kitty")
        session.terminal_pane = "3"

        calls = []

        def fake_run(cmd, *args, **kwargs):
            class Res:
                returncode = 0
                stdout = ""
                stderr = ""
            calls.append(cmd)
            return Res()

        with patch("subprocess.run", side_effect=fake_run), patch("os.path.exists", return_value=True):
            res = activator.focus(session)
            self.assertTrue(res["accepted"])
            self.assertIsNotNone(res.get("pane_activated"))
            # Check call order: niri msg action focus-window first, then kitty @ --to unix:/tmp/kitty-555 focus-window
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0], ["niri", "msg", "action", "focus-window", "--id", "42"])
            self.assertEqual(calls[1], ["kitty", "@", "--to", "unix:/tmp/kitty-555", "focus-window", "--match", "id:3"])

    def test_niri_env_discovers_newest_socket_when_unset(self) -> None:
        activator = SessionActivator()
        with tempfile.TemporaryDirectory() as tmpdir:
            old_sock = Path(tmpdir) / "niri.wayland-1.100.sock"
            new_sock = Path(tmpdir) / "niri.wayland-1.200.sock"
            old_sock.touch()
            new_sock.touch()
            os.utime(old_sock, (1000, 1000))
            os.utime(new_sock, (2000, 2000))

            with patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmpdir}, clear=True):
                env = activator._niri_env()
                self.assertEqual(env.get("NIRI_SOCKET"), str(new_sock))

            with patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmpdir, "NIRI_SOCKET": str(old_sock)}, clear=True):
                env = activator._niri_env()
                self.assertEqual(env.get("NIRI_SOCKET"), str(old_sock))


if __name__ == "__main__":
    unittest.main()
