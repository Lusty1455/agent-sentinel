from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from agent_sentinel.client import rpc_call
from agent_sentinel.protocol import from_json_line, to_json_line
from agent_sentinel.server import Phase0Daemon


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.socket_path = str(Path(self.temp_dir.name) / "agent-sentineld.sock")
        self.daemon = Phase0Daemon(self.socket_path)
        await self.daemon.start()
        self.serve_task = asyncio.create_task(self.daemon.serve_forever())
        await asyncio.sleep(0.05)

    async def asyncTearDown(self) -> None:
        self.serve_task.cancel()
        try:
            await self.serve_task
        except asyncio.CancelledError:
            pass
        await self.daemon.shutdown()
        self.temp_dir.cleanup()

    async def test_subscribe_receives_full_snapshot_then_patch(self) -> None:
        reader, writer = await asyncio.open_unix_connection(self.socket_path)
        writer.write(to_json_line({"id": "sub-1", "method": "subscribe", "params": {"topics": ["sessions"]}}))
        await writer.drain()

        first = from_json_line(await reader.readline())
        self.assertEqual(first["kind"], "snapshot.full")
        self.assertIn("activities", first["payload"])
        self.assertIn("session_states", first["payload"])
        self.assertIn("island_state", first["payload"])
        self.assertEqual(first["payload"]["island_state"]["surface"], "collapsed")

        result = await rpc_call(
            self.socket_path,
            "ingest_event",
            {
                "event_id": "evt_session",
                "session_id": "ses_a",
                "kind": "session.started",
                "payload": {"title": "A", "project_root": "/tmp/a"},
                "ts": "2026-04-22T10:00:00Z",
            },
            request_id="req-ingest",
        )
        self.assertTrue(result["ok"])

        next_message = from_json_line(await reader.readline())
        self.assertIn(next_message["kind"], {"session.status.changed", "interaction.opened", "snapshot.patch"})
        writer.close()
        await writer.wait_closed()

    async def test_interaction_response_round_trip(self) -> None:
        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_session",
            "session_id": "ses_b",
            "kind": "session.started",
            "payload": {"title": "B", "project_root": "/tmp/b"},
            "ts": "2026-04-22T10:00:00Z",
        })
        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_task",
            "session_id": "ses_b",
            "task_id": "task_b",
            "kind": "task.started",
            "payload": {"task_id": "task_b", "prompt": "approve me"},
            "ts": "2026-04-22T10:00:01Z",
        })
        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_interaction",
            "session_id": "ses_b",
            "task_id": "task_b",
            "kind": "interaction.approval.requested",
            "payload": {"interaction_id": "int_b", "prompt_text": "Allow?", "options": ["approve", "deny"]},
            "ts": "2026-04-22T10:00:02Z",
        })

        response = await rpc_call(self.socket_path, "interaction_respond", {
            "interaction_id": "int_b",
            "action": "approve",
            "answer": None,
        }, request_id="req-respond")
        self.assertTrue(response["ok"])

        session_result = await rpc_call(self.socket_path, "get_session", {"session_id": "ses_b"}, request_id="req-get")
        self.assertEqual(session_result["result"]["session"]["status"], "running")
        self.assertIn("activities", session_result["result"])
        self.assertIn("session_state", session_result["result"])
        self.assertIn("permission.resolved", [item["kind"] for item in session_result["result"]["activities"]])
        self.assertEqual(session_result["result"]["session_state"]["effective_status"], "running")

    async def test_interaction_respond_emits_resolved_event_to_subscriber(self) -> None:
        reader, writer = await asyncio.open_unix_connection(self.socket_path)
        writer.write(to_json_line({"id": "sub-resolved", "method": "subscribe", "params": {"topics": ["interactions"]}}))
        await writer.drain()
        _ = from_json_line(await reader.readline())

        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_session",
            "session_id": "ses_resolve",
            "kind": "session.started",
            "payload": {"title": "Resolve", "project_root": "/tmp/resolve"},
            "ts": "2026-04-22T10:00:00Z",
        })
        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_task",
            "session_id": "ses_resolve",
            "task_id": "task_resolve",
            "kind": "task.started",
            "payload": {"task_id": "task_resolve", "prompt": "approve me"},
            "ts": "2026-04-22T10:00:01Z",
        })
        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_interaction",
            "session_id": "ses_resolve",
            "task_id": "task_resolve",
            "kind": "interaction.approval.requested",
            "payload": {"interaction_id": "int_resolve", "prompt_text": "Allow?", "options": ["approve", "deny"]},
            "ts": "2026-04-22T10:00:02Z",
        })

        await rpc_call(self.socket_path, "interaction_respond", {
            "interaction_id": "int_resolve",
            "action": "approve",
            "answer": None,
        }, request_id="req-respond")

        seen_resolved = False
        for _ in range(8):
            message = from_json_line(await reader.readline())
            if message.get("kind") == "interaction.resolved":
                self.assertEqual(message["payload"]["interaction_id"], "int_resolve")
                self.assertEqual(message["payload"]["answer_payload"]["action"], "approve")
                seen_resolved = True
                break

        self.assertTrue(seen_resolved)
        writer.close()
        await writer.wait_closed()

    async def test_question_deny_emits_resolved_event_to_subscriber(self) -> None:
        reader, writer = await asyncio.open_unix_connection(self.socket_path)
        writer.write(to_json_line({"id": "sub-question-deny", "method": "subscribe", "params": {"topics": ["interactions"]}}))
        await writer.drain()
        _ = from_json_line(await reader.readline())

        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_session_q",
            "session_id": "ses_question",
            "kind": "session.started",
            "payload": {"title": "Question", "project_root": "/tmp/question"},
            "ts": "2026-04-22T10:00:00Z",
        })
        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_question_q",
            "session_id": "ses_question",
            "kind": "interaction.question.requested",
            "payload": {"interaction_id": "int_question", "prompt_text": "Which branch?", "options": ["main", "feature"]},
            "ts": "2026-04-22T10:00:01Z",
        })

        response = await rpc_call(self.socket_path, "interaction_respond", {
            "interaction_id": "int_question",
            "action": "deny",
            "answer": None,
        }, request_id="req-question-deny")
        self.assertTrue(response["ok"])

        seen_resolved = False
        for _ in range(8):
            message = from_json_line(await reader.readline())
            if message.get("kind") == "interaction.resolved":
                self.assertEqual(message["payload"]["interaction_id"], "int_question")
                self.assertEqual(message["payload"]["answer_payload"]["action"], "deny")
                self.assertIsNone(message["payload"]["answer_payload"]["answer"])
                seen_resolved = True
                break

        self.assertTrue(seen_resolved)
        writer.close()
        await writer.wait_closed()

    async def test_malformed_ingest_event_returns_structured_error(self) -> None:
        response = await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_bad",
            "session_id": "ses_bad",
            "payload": {},
        }, request_id="req-bad")

        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "invalid_request")

    async def test_create_cancel_and_retry_task_methods(self) -> None:
        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_session",
            "session_id": "ses_c",
            "kind": "session.started",
            "payload": {"title": "C", "project_root": "/tmp/c"},
            "ts": "2026-04-22T10:00:00Z",
        })

        created = await rpc_call(self.socket_path, "create_task", {
            "session_id": "ses_c",
            "prompt": "do work",
        }, request_id="req-create")
        self.assertTrue(created["ok"])
        task_id = created["result"]["task_id"]

        cancelled = await rpc_call(self.socket_path, "cancel_task", {"task_id": task_id}, request_id="req-cancel")
        self.assertTrue(cancelled["ok"])

        retried = await rpc_call(self.socket_path, "retry_task", {"task_id": task_id}, request_id="req-retry")
        self.assertTrue(retried["ok"])

    async def test_open_interaction_emitted_once(self) -> None:
        reader, writer = await asyncio.open_unix_connection(self.socket_path)
        writer.write(to_json_line({"id": "sub-open", "method": "subscribe", "params": {"topics": ["interactions"]}}))
        await writer.drain()
        _ = from_json_line(await reader.readline())

        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_session",
            "session_id": "ses_i",
            "kind": "session.started",
            "payload": {"title": "I", "project_root": "/tmp/i"},
            "ts": "2026-04-22T10:00:00Z",
        })
        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_task",
            "session_id": "ses_i",
            "task_id": "task_i",
            "kind": "task.started",
            "payload": {"task_id": "task_i", "prompt": "hello"},
            "ts": "2026-04-22T10:00:01Z",
        })
        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_interaction",
            "session_id": "ses_i",
            "task_id": "task_i",
            "kind": "interaction.approval.requested",
            "payload": {"interaction_id": "int_i", "prompt_text": "Allow?", "options": ["approve", "deny"]},
            "ts": "2026-04-22T10:00:02Z",
        })

        seen_open_events = 0
        for _ in range(4):
            message = from_json_line(await reader.readline())
            if message["kind"] == "interaction.opened":
                seen_open_events += 1

        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_progress",
            "session_id": "ses_i",
            "task_id": "task_i",
            "kind": "task.progress",
            "payload": {"message": "still blocked"},
            "ts": "2026-04-22T10:00:03Z",
        })

        for _ in range(2):
            message = from_json_line(await reader.readline())
            if message["kind"] == "interaction.opened":
                seen_open_events += 1

        self.assertEqual(seen_open_events, 1)
        writer.close()
        await writer.wait_closed()

    async def test_snapshot_patch_includes_phase1_activity_fields(self) -> None:
        reader, writer = await asyncio.open_unix_connection(self.socket_path)
        writer.write(to_json_line({"id": "sub-phase1", "method": "subscribe", "params": {"topics": ["sessions"]}}))
        await writer.drain()
        _ = from_json_line(await reader.readline())
        try:
            await rpc_call(self.socket_path, "ingest_event", {
                "event_id": "evt_session_phase1",
                "session_id": "ses_phase1",
                "kind": "session.started",
                "payload": {"title": "Phase1", "project_root": "/tmp/phase1"},
                "ts": "2026-04-22T10:00:00Z",
            })
            await rpc_call(self.socket_path, "ingest_event", {
                "event_id": "evt_task_phase1",
                "session_id": "ses_phase1",
                "task_id": "task_phase1",
                "kind": "task.started",
                "payload": {"task_id": "task_phase1", "prompt": "hello"},
                "ts": "2026-04-22T10:00:01Z",
            })
            await rpc_call(self.socket_path, "ingest_event", {
                "event_id": "evt_prompt_phase1",
                "session_id": "ses_phase1",
                "task_id": "task_phase1",
                "kind": "prompt.submitted",
                "payload": {"task_id": "task_phase1", "prompt": "hello"},
                "ts": "2026-04-22T10:00:02Z",
            })

            seen_patch = None
            for _ in range(20):
                try:
                    message = from_json_line(await asyncio.wait_for(reader.readline(), timeout=0.2))
                except TimeoutError:
                    break
                if message.get("kind") == "snapshot.patch" and any(item["session_id"] == "ses_phase1" for item in message["payload"]["sessions"]):
                    seen_patch = message

            self.assertIsNotNone(seen_patch)
            self.assertIn("activities", seen_patch["payload"])
            self.assertIn("session_states", seen_patch["payload"])
            self.assertIn("prompt.submitted", [item["kind"] for item in seen_patch["payload"]["activities"]])
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_broadcast_survives_subscriber_set_mutation(self) -> None:
        class MutatingWriter:
            def __init__(self, daemon: Phase0Daemon) -> None:
                self.daemon = daemon
                self.writes: list[bytes] = []

            def write(self, payload: bytes) -> None:
                self.writes.append(payload)

            async def drain(self) -> None:
                self.daemon.subscribers.discard(self)

        writer = MutatingWriter(self.daemon)
        self.daemon.subscribers.add(writer)

        await self.daemon._broadcast([{"kind": "snapshot.patch", "payload": {}}])

        self.assertEqual(len(writer.writes), 1)
        self.assertNotIn(writer, self.daemon.subscribers)

    async def test_kitty_tab_alive_and_aggregation(self) -> None:
        from unittest.mock import AsyncMock, patch

        with patch.object(self.daemon, "_fetch_kitty_active_panes", new=AsyncMock(return_value={101, 102})):
            self.assertTrue(await self.daemon._is_kitty_tab_alive("101", terminal_pid=12345))
            self.assertFalse(await self.daemon._is_kitty_tab_alive("999", terminal_pid=12345))

    async def test_prune_stale_sessions_prunes_closed_kitty_tab(self) -> None:
        from unittest.mock import AsyncMock, patch

        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_kitty_session_start",
            "session_id": "ses_kitty_tab",
            "kind": "session.started",
            "payload": {
                "title": "Kitty Tab Test",
                "terminal_app": "kitty",
                "terminal_pid": 99999,
                "terminal_pane": "888",
            },
            "ts": "2026-04-22T10:00:00Z",
        })

        session = self.daemon.store.sessions["ses_kitty_tab"]
        self.assertIsNone(session.ended_at)

        # Mock: terminal_pid is alive in OS, but Kitty ls only has pane 101, not 888
        with (
            patch("os.kill", return_value=None),
            patch.object(self.daemon.activator, "_niri_windows_async", new=AsyncMock(return_value=[{"pid": 99999, "id": 1, "app_id": "kitty"}])),
            patch.object(self.daemon, "_fetch_kitty_active_panes", new=AsyncMock(return_value={101}))
        ):
            ended = await self.daemon.prune_stale_sessions()
            self.assertIn("ses_kitty_tab", ended)
            self.assertIsNotNone(self.daemon.store.sessions["ses_kitty_tab"].ended_at)

    async def test_prune_stale_sessions_memory_cleanup_for_old_ended_sessions(self) -> None:
        from unittest.mock import AsyncMock, patch
        from agent_sentinel.protocol import Task, Interaction, EventEnvelope

        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_old_session",
            "session_id": "ses_ancient",
            "kind": "session.started",
            "payload": {"title": "Ancient Session"},
            "ts": "2020-01-01T00:00:00Z",
        })
        # Add task, interaction, activity associated with ses_ancient
        self.daemon.store.tasks["task_ancient"] = Task(task_id="task_ancient", session_id="ses_ancient", prompt="p", status="running", started_at="2020-01-01T00:00:00Z", ended_at=None, error_code=None, error_message=None)
        self.daemon.store.interactions["int_ancient"] = Interaction(interaction_id="int_ancient", session_id="ses_ancient", task_id="task_ancient", type="approval", prompt_text="pr", options=None, state="pending", asked_at="2020-01-01T00:00:00Z", answered_at=None, answer_payload=None)
        self.daemon.store.activities.append(EventEnvelope(event_id="act_ancient", session_id="ses_ancient", kind="activity.test", payload={}, ts="2020-01-01T00:00:00Z", seq=999))

        # Test naive datetime handling (ended_at without Z or +00:00 offset)
        self.daemon.store.sessions["ses_ancient"].ended_at = "2020-01-01T01:00:00"
        self.assertIn("ses_ancient", self.daemon.store.sessions)

        with patch.object(self.daemon.activator, "_niri_windows_async", new=AsyncMock(return_value=[])):
            await self.daemon.prune_stale_sessions()
            self.assertNotIn("ses_ancient", self.daemon.store.sessions)
            self.assertNotIn("task_ancient", self.daemon.store.tasks)
            self.assertNotIn("int_ancient", self.daemon.store.interactions)
            self.assertFalse(any(a.session_id == "ses_ancient" for a in self.daemon.store.activities))

    async def test_fetch_kitty_active_panes_skips_when_no_socket(self) -> None:
        from unittest.mock import patch
        with patch.dict("os.environ", {}, clear=True), patch("os.path.exists", return_value=False):
            # No socket file and no KITTY_LISTEN_ON in env
            panes = await self.daemon._fetch_kitty_active_panes(terminal_pid=99999)
            self.assertIsNone(panes)

    async def test_clear_sessions_by_target_id_ends_target(self) -> None:
        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_target_1",
            "session_id": "ses_target_1",
            "kind": "session.started",
            "payload": {"title": "Target 1"},
            "ts": "2026-04-22T10:00:00Z",
        })
        await rpc_call(self.socket_path, "ingest_event", {
            "event_id": "evt_target_2",
            "session_id": "ses_target_2",
            "kind": "session.started",
            "payload": {"title": "Target 2"},
            "ts": "2026-04-22T10:00:00Z",
        })

        res = await rpc_call(self.socket_path, "clear_sessions", {"session_id": "ses_target_1"})
        self.assertTrue(res["ok"])
        self.assertIn("ses_target_1", res["result"]["cleared_sessions"])
        self.assertNotIn("ses_target_2", res["result"]["cleared_sessions"])

        self.assertIsNotNone(self.daemon.store.sessions["ses_target_1"].ended_at)
        self.assertIsNone(self.daemon.store.sessions["ses_target_2"].ended_at)

    async def test_load_v3_agents_config_and_scan_recent_jsonl(self) -> None:
        import json as _json
        import os
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as cfg_dir:
            sentinel_dir = Path(cfg_dir) / "agent-sentinel"
            sentinel_dir.mkdir(parents=True)
            cfg_file = sentinel_dir / "config.json"
            cfg_file.write_text(
                _json.dumps({
                    "agents": {
                        "claude": {"enabled": True, "path": cfg_dir, "priority_mode": "desktop"},
                        "other_cli": False,
                    }
                }),
                encoding="utf-8",
            )
            recent = sentinel_dir / "session.jsonl"
            recent.write_text("{}\n", encoding="utf-8")
            old = sentinel_dir / "old.jsonl"
            old.write_text("{}\n", encoding="utf-8")
            os.utime(old, (1000, 1000))

            with patch.dict("os.environ", {"XDG_CONFIG_HOME": cfg_dir}):
                self.daemon._v3_cfg_cache = None
                agents = self.daemon._load_v3_agents_config()
                self.assertTrue(agents["claude"]["enabled"])
                self.assertEqual(agents["claude"]["priority_mode"], "desktop")
                self.assertFalse(agents["other_cli"])

            found = self.daemon._scan_recent_jsonl([Path(cfg_dir)], max_age_secs=60.0)
            self.assertIn(recent, found)
            self.assertNotIn(old, found)


