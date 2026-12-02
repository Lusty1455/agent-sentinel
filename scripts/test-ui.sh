#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BRIDGE="$HOME/.local/bin/agent-sentinel-bridge.py"
ACTION="${1:-seed}"

if [[ "$ACTION" == "clean" ]]; then
    python3 "$BRIDGE" --clear-all
    echo "[OK] Cleared all UI test sessions"
    exit 0
fi

echo "==> [1/3] Checking daemon and overlay services..."
systemctl --user is-active --quiet agent-sentineld.service agent-sentinel-ui.service || {
    systemctl --user restart agent-sentineld.service agent-sentinel-ui.service
    sleep 1.0
}

echo "==> [2/3] Seeding sample 4-state events into agent-sentineld..."
PYTHONPATH="$REPO/daemon" python3 - <<'PY'
import asyncio, time
from agent_sentinel.client import rpc_call
from agent_sentinel.protocol import default_socket_path, now_iso

async def seed_real_ui():
    sock = default_socket_path()
    await rpc_call(sock, "clear_sessions", {"scope": "all"})
    ms = int(time.time() * 1000)
    ts = now_iso()

    # 1. agents-spy critical failure alert
    await rpc_call(sock, "ingest_event", {
        "event_id": f"evt-ui-spy-{ms}",
        "session_id": "ui-test-spy",
        "kind": "session.started",
        "payload": {
            "provider": "agents-spy",
            "title": "[SPY] Upstream model mismatch detected",
            "project_root": "/tmp/projects/agents-spy",
        },
        "ts": ts,
    })
    await rpc_call(sock, "ingest_event", {
        "event_id": f"evt-ui-spy-task-start-{ms}",
        "session_id": "ui-test-spy",
        "task_id": f"task-spy-{ms}",
        "kind": "task.started",
        "payload": {
            "task_id": f"task-spy-{ms}",
            "prompt": "[SPY] Upstream model mismatch detected",
        },
        "ts": ts,
    })
    await rpc_call(sock, "ingest_event", {
        "event_id": f"evt-ui-spy-task-{ms}",
        "session_id": "ui-test-spy",
        "task_id": f"task-spy-{ms}",
        "kind": "task.failed",
        "payload": {
            "task_id": f"task-spy-{ms}",
            "prompt": "[SPY] Upstream model mismatch detected",
            "error_message": "Requested primary model but received fallback payload",
        },
        "ts": ts,
    })

    # 2. AGY completed session
    await rpc_call(sock, "ingest_event", {
        "event_id": f"evt-ui-agy-{ms}",
        "session_id": "ui-test-agy",
        "kind": "session.started",
        "payload": {
            "provider": "agy",
            "project_root": "/tmp/projects/agent-sentinel",
            "terminal_app": "antigravity",
        },
        "ts": ts,
    })
    await rpc_call(sock, "ingest_event", {
        "event_id": f"evt-ui-agy-task-start-{ms}",
        "session_id": "ui-test-agy",
        "task_id": f"task-agy-{ms}",
        "kind": "task.started",
        "payload": {
            "task_id": f"task-agy-{ms}",
            "prompt": "Refactor protocol.rs and session panel layout",
        },
        "ts": ts,
    })
    await rpc_call(sock, "ingest_event", {
        "event_id": f"evt-ui-agy-task-{ms}",
        "session_id": "ui-test-agy",
        "task_id": f"task-agy-{ms}",
        "kind": "task.completed",
        "payload": {
            "task_id": f"task-agy-{ms}",
            "prompt": "Refactor protocol.rs and session panel layout",
            "summary": "Completed icon resolution and toast alignment",
        },
        "ts": ts,
    })

    # 3. Claude running session
    await rpc_call(sock, "ingest_event", {
        "event_id": f"evt-ui-claude-{ms}",
        "session_id": "ui-test-claude",
        "kind": "session.started",
        "payload": {
            "provider": "claude",
            "project_root": "/tmp/projects/agent-operate",
            "terminal_app": "kitty",
        },
        "ts": ts,
    })
    await rpc_call(sock, "ingest_event", {
        "event_id": f"evt-ui-claude-task-{ms}",
        "session_id": "ui-test-claude",
        "task_id": f"task-claude-{ms}",
        "kind": "task.started",
        "payload": {
            "task_id": f"task-claude-{ms}",
            "prompt": "Analyze Btrfs snapshot retention and incremental sync policy",
        },
        "ts": ts,
    })

    # 4. Pi waiting approval session
    await rpc_call(sock, "ingest_event", {
        "event_id": f"evt-ui-pi-{ms}",
        "session_id": "ui-test-pi",
        "kind": "session.started",
        "payload": {
            "provider": "pi",
            "project_root": "/tmp/projects/agent-sentinel",
            "terminal_app": "kitty",
        },
        "ts": ts,
    })
    await rpc_call(sock, "ingest_event", {
        "event_id": f"evt-ui-pi-task-{ms}",
        "session_id": "ui-test-pi",
        "task_id": f"task-pi-{ms}",
        "kind": "task.started",
        "payload": {
            "task_id": f"task-pi-{ms}",
            "prompt": "Run cargo test and verify systemd service health",
        },
        "ts": ts,
    })
    await rpc_call(sock, "ingest_event", {
        "event_id": f"evt-ui-pi-itr-{ms}",
        "session_id": "ui-test-pi",
        "task_id": f"task-pi-{ms}",
        "kind": "interaction.approval.requested",
        "payload": {
            "interaction_id": f"itr-ui-pi-{ms}",
            "task_id": f"task-pi-{ms}",
            "prompt_text": "Allow running scripts/install.sh?",
            "options": ["approve", "deny"],
        },
        "ts": ts,
    })

    res = await rpc_call(sock, "list_sessions", {})
    sessions = res.get("result", {}).get("sessions", [])
    active_sessions = [s for s in sessions if s.get("ended_at") is None]
    running = [s for s in active_sessions if s.get("status") == "running"]
    completed = [s for s in active_sessions if s.get("status") == "completed"]
    waiting = [s for s in active_sessions if s.get("status") in {"waiting_approval", "waiting_answer"}]
    print(f"==> Seeded: total={len(active_sessions)} running={len(running)} completed={len(completed)} waiting={len(waiting)}")

asyncio.run(seed_real_ui())
PY

echo "==> [3/3] Opening overlay panel and verifying UI status..."
agent-sentinel-ui show
agent-sentinel-ui status
echo "[OK] Test data active. Clean up with: bash $REPO/scripts/test-ui.sh clean"
