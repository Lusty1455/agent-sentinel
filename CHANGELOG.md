# Changelog

All notable changes to **Agent Sentinel** are documented in this file.

## [v0.1.0-beta] - 2026-12-02

Initial public beta release of **Agent Sentinel** as a standalone Linux Wayland AI session monitor and dynamic overlay (`agent-sentineld` + `agent-sentinel-ui`).

### Highlights
- **Standalone Wayland Overlay (`agent-sentinel-ui`)**: Built with Rust, GTK4, and `gtk4-layer-shell` (`Layer::Top`, `exclusive_zone = 0`, 8px top margin), rendering cleanly below top bars across Wayland compositors without stealing workspace layout.
- **3-Second Auto-Hide Toast & Focus-Aware Alerts**: Completion transitions surface a compact toast for 3 seconds (pausing when hovered); unexpected interruptions (`failed` / `error` / `cancelled`) surface alerts when the focused window is not the agent itself.
- **Interactive Approvals & Inline Replies**: Expands automatically for pending approvals and questions with keyboard shortcuts (`Esc`, `1`–`4`, `a`/`d`), inline reply boxes, and click-isolated card action bars.
- **Desktop-First Multi-Agent Settings**: Integrated settings view (`⚙`) stored at `~/.config/agent-sentinel/config.json` with per-agent enable switches (`Antigravity`, `Claude`, `Codex`, `Pi Agent`, `OpenCode`, and `Other CLI`), `Desktop First` / `CLI First` preference toggles, and native `gtk4::FileDialog` folder pickers.
- **PipeWire Audio Engine**: Synthesized 48kHz stereo WAV chimes (`agent-sentinel-{complete,attention,error}.wav`) played via `pw-play` / `paplay` with transition debouncing and `~/.config/agent-sentinel/sounds/` override support.
- **Decoupled Status Output & Optional Bar Integrations**: Exports `$XDG_RUNTIME_DIR/agent-sentinel-status.json` and `agent-sentinel-ui status --format waybar`, alongside optional integration examples under `integrations/waybar/` and `integrations/dms/`.
- **Packaging & Documentation**: Includes Arch Linux `PKGBUILD` (`agent-sentinel-git`), PEP 621 `daemon/pyproject.toml`, and bilingual English / Simplified Chinese documentation.
