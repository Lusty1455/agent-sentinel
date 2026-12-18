# Architecture Overview

Agent Sentinel splits backend state aggregation from the Wayland UI overlay into two independent user services communicating over a Unix Domain Socket (`$XDG_RUNTIME_DIR/agent-sentineld.sock`).

## Components

1. **Session Daemon (`daemon/agent_sentinel/`)**
   - `server.py`: Async Unix socket JSON-RPC server (`subscribe`, `ingest_event`, `focus_session`, `interaction_respond`, `cancel_task`, `clear_sessions`, `prune_sessions`).
   - Background loops:
     - `_antigravity_watcher_loop`: Backward-scans Antigravity `transcript.jsonl` files, resolves conversation titles & workspace URIs from `conversation_summaries.db`, enforces monotonic turn-step constraints, and retires paused turns after `AGY_IDLE_TIMEOUT`.
     - `_other_agents_watcher_loop`: Hot-reloads `~/.config/agent-sentinel/config.json` and tails recent `.jsonl` logs from user-configured Claude and Codex paths via `ClaudeSessionAdapter` and `CodexSessionAdapter` with desktop-first window binding.
     - `_github_actions_watcher_loop`: Polls GitHub Actions workflow runs via `github_actions.py` using the GitHub REST API (`/repos/{owner}/{repo}/actions/runs`) with `ETag`/`If-None-Match` conditional requests, `GITHUB_TOKEN`/`GH_TOKEN` auth, and rate-limit backoff; clicking a session opens the run URL in the browser via `xdg-open`.
     - `_lifecycle_monitor_loop`: Prunes closed Niri windows, closed Kitty tabs, and expired completed sessions.
   - `activation.py`: Discovers `NIRI_SOCKET` dynamically if missing from systemd user env, focuses matching Niri windows, and activates Kitty tabs / WezTerm panes.
   - `store.py`: In-memory event-sourced session/task/interaction/activity store.

2. **Wayland Overlay Client (`agent-sentinel-ui/`)**
   - `ui.rs`: GTK4 + `gtk4-layer-shell` surface anchored to `Edge::Top` (`Layer::Top`, `exclusive_zone = 0`, `8px` top margin) so it always sits cleanly beneath top bars without obscuring bar widgets.
   - Supports two modes:
     - **Toast mode (`OverlayMode::Toast`)**: `Edge::Top`-only, `KeyboardMode::None`, transparent backdrop, auto-hides after `auto_hide_secs` (default `3s`, paused on pointer hover).
     - **Panel mode (`OverlayMode::Panel`)**: Interactive tab filter (`All`/`Running`/`Completed`/`Waiting`), inline approvals/question replies, card click-to-focus, and integrated Settings (`⚙`) with `gtk4::FileDialog` folder picker.
   - `sound.rs`: Plays synthesized 48kHz stereo chimes via PipeWire `pw-play` (`paplay` fallback) on real state transitions with debounce and `~/.config/agent-sentinel/sounds/` user overrides.
   - `control.rs` & `main.rs`: Local control socket (`$XDG_RUNTIME_DIR/agent-sentinel-ui.sock`) powering `agent-sentinel-ui toggle|show|hide|status [--format waybar]`.

3. **Bridge & Optional External Integrations**
   - `scripts/agent-sentinel-bridge.py`: CLI/Hook bridge respecting per-agent enable flags in `~/.config/agent-sentinel/config.json`, falling back to `kitty-notify.py` only when `agent-sentineld` is offline.
   - `integrations/waybar/`: Ready-to-use `custom/agent-sentinel` module calling `agent-sentinel-ui status --format waybar`.
   - `integrations/dms/`: Minimal decoupled `FileView`-backed DankBar status pill reading `$XDG_RUNTIME_DIR/agent-sentinel-status.json` and calling `agent-sentinel-ui toggle`.
