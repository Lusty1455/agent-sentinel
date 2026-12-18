from __future__ import annotations

import json
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from unittest.mock import patch

from agent_sentinel.activation import SessionActivator
from agent_sentinel.github_actions import (
    GitHubActionsAdapter,
    GitHubActionsClient,
    GitHubActionsConfig,
    is_valid_github_url,
    map_run_status,
    parse_github_actions_config,
)
from agent_sentinel.protocol import Session
from agent_sentinel.store import ContractError, InMemoryDaemonStore


def make_run(
    run_id: int,
    *,
    status: str = "in_progress",
    conclusion: str | None = None,
    name: str = "CI",
    run_number: int = 1,
    html_url: str | None = None,
) -> dict[str, Any]:
    return {
        "id": run_id,
        "name": name,
        "run_number": run_number,
        "status": status,
        "conclusion": conclusion,
        "head_branch": "main",
        "event": "push",
        "display_title": "fix ci",
        "html_url": html_url or f"https://github.com/acme/widget/actions/runs/{run_id}",
        "run_attempt": 1,
    }


class _MockGitHubHandler(BaseHTTPRequestHandler):
    server_version = "MockGitHub/1.0"
    requests_seen: list[dict[str, Any]] = []
    responses: list[tuple[int, dict[str, str], dict[str, Any] | None]] = []

    def do_GET(self) -> None:  # noqa: N802
        type(self).requests_seen.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}})
        if not type(self).responses:
            self.send_response(404)
            self.end_headers()
            return
        code, headers, body = type(self).responses.pop(0)
        self.send_response(code)
        for key, value in headers.items():
            self.send_header(key, value)
        payload = json.dumps(body or {}).encode("utf-8")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if code != 304:
            self.wfile.write(payload)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class GitHubActionsConfigTests(unittest.TestCase):
    def test_parse_from_repos_list_and_token_fallbacks(self) -> None:
        cfg = parse_github_actions_config(
            {
                "github_actions": {
                    "enabled": True,
                    "repos": ["acme/widget", "bad repo", "acme/api", "acme/widget"],
                    "poll_interval_secs": 3,
                    "per_page": 99,
                    "api_base": "http://127.0.0.1:8765",
                }
            },
            environ={"GITHUB_TOKEN": "ghp_env"},
        )
        self.assertTrue(cfg.enabled)
        self.assertEqual(cfg.repos, ["acme/widget", "acme/api"])
        self.assertEqual(cfg.poll_interval_secs, 15)
        self.assertEqual(cfg.per_page, 20)
        self.assertEqual(cfg.api_base, "http://127.0.0.1:8765")
        self.assertEqual(cfg.token, "ghp_env")

    def test_parse_path_string_and_gh_token_fallback(self) -> None:
        cfg = parse_github_actions_config(
            {"github_actions": {"enabled": True, "path": "acme/widget, acme/api"}},
            environ={"GH_TOKEN": "gh_alt"},
        )
        self.assertEqual(cfg.repos, ["acme/widget", "acme/api"])
        self.assertEqual(cfg.token, "gh_alt")

    def test_env_repos_enable_polling_unless_explicitly_disabled(self) -> None:
        cfg = parse_github_actions_config({}, environ={"AGENT_SENTINEL_GITHUB_REPOS": "acme/widget"})
        self.assertTrue(cfg.enabled)
        self.assertEqual(cfg.repos, ["acme/widget"])

        disabled = parse_github_actions_config(
            {"github_actions": {"enabled": False}},
            environ={"AGENT_SENTINEL_GITHUB_REPOS": "acme/widget"},
        )
        self.assertFalse(disabled.enabled)
        self.assertEqual(disabled.repos, ["acme/widget"])

    def test_api_base_validation_rejects_remote_http(self) -> None:
        cfg = parse_github_actions_config(
            {"github_actions": {"enabled": True, "repos": ["a/b"], "api_base": "http://evil.example.com"}},
            environ={},
        )
        self.assertEqual(cfg.api_base, "https://api.github.com")

        local = parse_github_actions_config(
            {"github_actions": {"enabled": True, "repos": ["a/b"], "api_base": "http://localhost:9000/"}},
            environ={},
        )
        self.assertEqual(local.api_base, "http://localhost:9000")


class StatusAndUrlTests(unittest.TestCase):
    def test_map_run_status(self) -> None:
        for status in ("queued", "in_progress", "waiting", "requested", "pending"):
            self.assertEqual(map_run_status(status, None), "running")
        for conclusion in ("success", "neutral", "skipped"):
            self.assertEqual(map_run_status("completed", conclusion), "completed")
        for conclusion in ("cancelled", "stale"):
            self.assertEqual(map_run_status("completed", conclusion), "cancelled")
        for conclusion in ("failure", "timed_out", "action_required", "startup_failure", "weird"):
            self.assertEqual(map_run_status("completed", conclusion), "failed")
        self.assertEqual(map_run_status("completed", None), "failed")

    def test_is_valid_github_url(self) -> None:
        self.assertTrue(is_valid_github_url("https://github.com/acme/widget/actions/runs/1"))
        self.assertTrue(is_valid_github_url("https://www.github.com/acme/widget"))
        for bad in (
            "http://github.com/acme/widget",
            "https://github.com.evil.com/acme/widget",
            "https://evil.com/github.com",
            "https://user@github.com/acme/widget",
            "https://github.com:8443/acme/widget",
            "javascript:alert(1)",
            "https://github.com/",
            "",
        ):
            self.assertFalse(is_valid_github_url(bad), bad)


class GitHubActionsClientTests(unittest.TestCase):
    def setUp(self) -> None:
        _MockGitHubHandler.requests_seen = []
        _MockGitHubHandler.responses = []
        self.server = HTTPServer(("127.0.0.1", 0), _MockGitHubHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def _cfg(self, token: str = "ghp_test") -> GitHubActionsConfig:
        return GitHubActionsConfig(
            enabled=True,
            repos=["acme/widget"],
            api_base=f"http://127.0.0.1:{self.port}",
            token=token,
        )

    def test_headers_etag_and_304(self) -> None:
        runs = {"workflow_runs": [make_run(1)]}
        _MockGitHubHandler.responses = [
            (200, {"ETag": '"etag-1"'}, runs),
            (304, {"ETag": '"etag-1"'}, None),
        ]
        client = GitHubActionsClient(self._cfg(), clock=lambda: 1000.0)

        first = client.fetch_workflow_runs("acme/widget", per_page=5)
        self.assertIsNotNone(first)
        self.assertEqual(first[0]["id"], 1)
        second = client.fetch_workflow_runs("acme/widget", per_page=5)
        self.assertIsNone(second)

        first_headers = _MockGitHubHandler.requests_seen[0]["headers"]
        self.assertEqual(first_headers["accept"], "application/vnd.github+json")
        self.assertEqual(first_headers["x-github-api-version"], "2022-11-28")
        self.assertEqual(first_headers["user-agent"], "Agent-Sentinel/0.1.0-beta")
        self.assertEqual(first_headers["authorization"], "Bearer ghp_test")
        self.assertNotIn("if-none-match", first_headers)
        second_headers = _MockGitHubHandler.requests_seen[1]["headers"]
        self.assertEqual(second_headers["if-none-match"], '"etag-1"')

    def test_empty_token_omits_authorization(self) -> None:
        _MockGitHubHandler.responses = [(200, {}, {"workflow_runs": []})]
        client = GitHubActionsClient(self._cfg(token=""), clock=lambda: 1000.0)
        self.assertEqual(client.fetch_workflow_runs("acme/widget"), [])
        self.assertNotIn("authorization", _MockGitHubHandler.requests_seen[0]["headers"])

    def test_rate_limit_backoff_prevents_second_request(self) -> None:
        _MockGitHubHandler.responses = [
            (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "2000"}, {"message": "rate limited"}),
        ]
        now = [1000.0]
        client = GitHubActionsClient(self._cfg(), clock=lambda: now[0])

        self.assertIsNone(client.fetch_workflow_runs("acme/widget"))
        self.assertEqual(client._rate_limited_until, 2000.0)
        # Within the backoff window no HTTP request is made.
        self.assertIsNone(client.fetch_workflow_runs("acme/widget"))
        self.assertEqual(len(_MockGitHubHandler.requests_seen), 1)

        # After reset, polling resumes.
        _MockGitHubHandler.responses = [(200, {}, {"workflow_runs": [make_run(2)]})]
        now[0] = 2001.0
        runs = client.fetch_workflow_runs("acme/widget")
        self.assertEqual(len(runs or []), 1)
        self.assertEqual(len(_MockGitHubHandler.requests_seen), 2)

    def test_429_retry_after_sets_backoff(self) -> None:
        _MockGitHubHandler.responses = [(429, {"Retry-After": "30"}, {"message": "too many"})]
        client = GitHubActionsClient(self._cfg(), clock=lambda: 500.0)
        self.assertIsNone(client.fetch_workflow_runs("acme/widget"))
        self.assertEqual(client._rate_limited_until, 530.0)


class GitHubActionsAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        _MockGitHubHandler.requests_seen = []
        _MockGitHubHandler.responses = []
        self.server = HTTPServer(("127.0.0.1", 0), _MockGitHubHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.cfg = GitHubActionsConfig(
            enabled=True,
            repos=["acme/widget"],
            per_page=5,
            api_base=f"http://127.0.0.1:{self.port}",
        )

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_first_poll_seeds_latest_and_running_only_then_live_transition(self) -> None:
        _MockGitHubHandler.responses = [
            (
                200,
                {"ETag": '"seed"'},
                {
                    "workflow_runs": [
                        make_run(103, status="queued", run_number=3),
                        make_run(102, status="in_progress", run_number=2),
                        make_run(101, status="completed", conclusion="success", run_number=1),
                    ]
                },
            ),
            (
                200,
                {"ETag": '"poll2"'},
                {
                    "workflow_runs": [
                        make_run(103, status="completed", conclusion="failure", run_number=3),
                        make_run(102, status="in_progress", run_number=2),
                        make_run(104, status="queued", run_number=4),
                        make_run(101, status="completed", conclusion="success", run_number=1),
                    ]
                },
            ),
        ]

        adapter = GitHubActionsAdapter()
        store = InMemoryDaemonStore()

        seed_events = adapter.poll_once(self.cfg, now_ts=1000.0)
        seed_kinds = [ev.kind for ev in seed_events]
        # Run 103 (latest) and run 102 (still running) get started; run 101 is
        # historical and must be recorded silently in _run_states only.
        self.assertIn("gha-acme-widget-103", {ev.session_id for ev in seed_events})
        self.assertIn("gha-acme-widget-102", {ev.session_id for ev in seed_events})
        self.assertNotIn("gha-acme-widget-101", {ev.session_id for ev in seed_events})
        self.assertEqual(seed_kinds.count("session.started"), 2)
        self.assertEqual(seed_kinds.count("task.started"), 2)
        self.assertEqual(seed_kinds.count("task.completed"), 0)
        self.assertEqual(adapter._run_states["acme/widget#101"], "completed")

        for ev in seed_events:
            store.apply_event(ev)

        live_events = adapter.poll_once(self.cfg, now_ts=1060.0)
        live_kinds = [(ev.session_id, ev.kind) for ev in live_events]
        self.assertIn(("gha-acme-widget-103", "task.failed"), live_kinds)
        self.assertIn(("gha-acme-widget-104", "session.started"), live_kinds)
        self.assertIn(("gha-acme-widget-104", "task.started"), live_kinds)
        # Runs 101 and 102 unchanged -> no events.
        self.assertNotIn("gha-acme-widget-101", {ev.session_id for ev in live_events})
        self.assertNotIn("gha-acme-widget-102", {ev.session_id for ev in live_events})

        for ev in live_events:
            store.apply_event(ev)

        session_103 = store.sessions["gha-acme-widget-103"]
        self.assertEqual(session_103.provider, "github-actions")
        self.assertEqual(session_103.status, "failed")
        self.assertEqual(session_103.project_root, "acme/widget")
        self.assertEqual(session_103.terminal_app, "GitHub")
        self.assertEqual(
            session_103.workspace_hint,
            "https://github.com/acme/widget/actions/runs/103",
        )
        self.assertEqual(session_103.title, "CI #3")
        self.assertEqual(store.sessions["gha-acme-widget-102"].status, "running")
        self.assertEqual(store.sessions["gha-acme-widget-104"].status, "running")

    def test_cancelled_run_ends_session_in_store(self) -> None:
        _MockGitHubHandler.responses = [
            (200, {}, {"workflow_runs": [make_run(201, status="in_progress", run_number=1)]}),
            (200, {}, {"workflow_runs": [make_run(201, status="completed", conclusion="cancelled", run_number=1)]}),
        ]
        adapter = GitHubActionsAdapter()
        store = InMemoryDaemonStore()
        for ev in adapter.poll_once(self.cfg, now_ts=1000.0):
            store.apply_event(ev)
        events = adapter.poll_once(self.cfg, now_ts=1060.0)
        kinds = [ev.kind for ev in events]
        self.assertNotIn("task.cancelled", kinds)
        self.assertEqual(kinds, ["session.ended"])
        self.assertEqual(events[0].payload, {"reason": "cancelled"})
        contract_errors = 0
        for ev in events:
            try:
                store.apply_event(ev)
            except ContractError:
                contract_errors += 1
        self.assertEqual(contract_errors, 0)
        session = store.sessions["gha-acme-widget-201"]
        self.assertEqual(session.status, "cancelled")
        self.assertEqual(store.tasks["gha-acme-widget-201-task"].status, "cancelled")
        self.assertIsNotNone(session.ended_at)

    def test_disabled_config_returns_no_events(self) -> None:
        adapter = GitHubActionsAdapter()
        cfg = GitHubActionsConfig(enabled=False, repos=["acme/widget"])
        self.assertEqual(adapter.poll_once(cfg), [])

    def test_invalid_html_url_is_dropped(self) -> None:
        _MockGitHubHandler.responses = [
            (200, {}, {"workflow_runs": [make_run(301, html_url="https://evil.example.com/x")]}),
        ]
        adapter = GitHubActionsAdapter()
        events = adapter.poll_once(self.cfg, now_ts=1000.0)
        started = [ev for ev in events if ev.kind == "session.started"]
        self.assertEqual(len(started), 1)
        self.assertIsNone(started[0].payload["workspace_hint"])


class GitHubActionsFocusTests(unittest.TestCase):
    @staticmethod
    def _session(provider: str, workspace_hint: str | None) -> Session:
        return Session(
            session_id="gha-acme-widget-1",
            provider=provider,
            project_root="acme/widget",
            title="CI #1",
            status="running",
            current_task_id=None,
            workspace_hint=workspace_hint,
            terminal_app="GitHub",
            terminal_pid=None,
            terminal_pane=None,
            terminal_socket=None,
            cli_pid=None,
            created_at="2026-05-12T00:00:00Z",
            updated_at="2026-05-12T00:00:00Z",
            last_event_at="2026-05-12T00:00:00Z",
            ended_at=None,
        )

    def test_focus_opens_valid_github_url(self) -> None:
        activator = SessionActivator()
        session = self._session("github-actions", "https://github.com/acme/widget/actions/runs/1")
        with patch("subprocess.Popen") as popen:
            result = activator.focus(session)
        self.assertEqual(result, {"accepted": True, "opened_url": session.workspace_hint})
        popen.assert_called_once_with(
            ["xdg-open", "https://github.com/acme/widget/actions/runs/1"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

    def test_focus_rejects_unsafe_github_url(self) -> None:
        activator = SessionActivator()
        session = self._session("github-actions", "https://evil.example.com/phish")
        with patch("subprocess.Popen") as popen, patch.object(activator, "_niri_windows", return_value=[]):
            result = activator.focus(session)
        popen.assert_not_called()
        self.assertFalse(result["accepted"])
        self.assertEqual(result["reason"], "window_not_found")


if __name__ == "__main__":
    unittest.main()
