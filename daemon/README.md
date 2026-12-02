# Agent Sentinel Daemon (`agent_sentinel`)

Async Unix-socket JSON-RPC daemon and multi-agent adapters for **Agent Sentinel** (`v0.1.0-beta`).

## Modules

- `server.py`: Async daemon listening on `$XDG_RUNTIME_DIR/agent-sentineld.sock` (`agent-sentineld` CLI entrypoint).
- `protocol.py` & `store.py`: Normalized session/task/interaction envelopes and in-memory event-sourced state store.
- `activation.py`: Niri window focusing and Kitty/WezTerm terminal tab activation.
- `claude_adapter.py` / `claude_hook.py`: Claude Desktop & Claude Code session watchers and hook forwarder.
- `codex_adapter.py` / `codex_hook.py`: Codex Desktop & CLI rollout watchers and hook forwarder.
- `opencode_adapter.py` / `opencode_plugin.py`: OpenCode SQLite watcher and plugin installer (`agent-sentinel.js`).

## Testing

```bash
PYTHONPATH=. python3 -m unittest discover -s tests -v
```
