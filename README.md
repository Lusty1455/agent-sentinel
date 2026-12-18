<div align="center">
  # Agent Sentinel

  **Standalone Linux Wayland AI Agent Sentinel & Dynamic Overlay built with Rust, GTK4 (`gtk4-layer-shell`), and an async Python session daemon.**  
  Runs completely independently of any desktop shell while exposing standard JSON status and optional external bar integrations.

  <p>
    <a href="https://github.com/Lusty1455/agent-sentinel/releases">
      <img src="https://img.shields.io/badge/Release-v0.1.0--beta-7c3aed?style=flat-square" alt="Release v0.1.0-beta" />
    </a>
    <a href="LICENSE">
      <img src="https://img.shields.io/badge/License-MIT-10b981?style=flat-square" alt="MIT License" />
    </a>
    <img src="https://img.shields.io/badge/UI-Rust%20%2B%20GTK4%20Layer--Shell-f97316?style=flat-square" alt="Rust + GTK4" />
    <img src="https://img.shields.io/badge/Daemon-Python%203.11%2B-3b82f6?style=flat-square" alt="Python 3.11+" />
    <img src="https://img.shields.io/badge/Platform-Linux%20Wayland-0ea5e9?style=flat-square" alt="Linux Wayland" />
  </p>

  <p>
    <b>English</b> · <a href="README.zh-CN.md">简体中文</a>
  </p>
</div>

---

## Overview

**Agent Sentinel** monitors local desktop and CLI AI coding agents on Linux Wayland and surfaces live status, 3-second non-blocking completion/interruption alerts, interactive approvals, and one-click window focusing cleanly below your top bar.

### Key Features

| Module | Capabilities |
| :--- | :--- |
| **Standalone Wayland Overlay (`agent-sentinel-ui`)** | Rust + GTK4 (`gtk4-layer-shell`) anchored at `Layer::Top` (`exclusive_zone = 0`) right below the top bar so panel widgets are never obscured. |
| **Non-Blocking 3s Dynamic Alerts** | Unconditional lightweight completion toast that auto-hides after 3s (pausing on pointer hover); focus-aware interruption toast (`failed` / `error` / `cancelled`) when you are outside the agent window. |
| **Interactive Approvals & Questions** | Auto-expands on pending permissions or prompts with keyboard shortcuts (`Esc`, `1`–`4` tabs, `a`/`d` approve/deny), inline reply box, and click-isolated card bodies (`focus_session`). |
| **Desktop-First Multi-Agent Watchers** | Per-agent notification toggles, `Desktop First` / `CLI First` mode switches, and native `gtk4::FileDialog` folder pickers for **Antigravity (AGY)**, **Claude**, **Codex**, **Pi Agent**, **OpenCode**, and custom CLIs. |
| **GitHub Actions Monitoring (REST API)** | Optional polling of GitHub Actions workflow runs via `agents.github_actions` in `~/.config/agent-sentinel/config.json` (`enabled`, `path` e.g. `owner/repo,owner/other`, optional `GITHUB_TOKEN` / `GH_TOKEN`); clicking a run card opens it via `xdg-open`. |
| **PipeWire Chime Engine** | Built-in 48kHz stereo synthesized WAV alerts (`pw-play` / `paplay`) with transition debouncing and user overrides in `~/.config/agent-sentinel/sounds/`. |
| **Decoupled Status & Bar Integrations** | Outputs `agent-sentinel-ui status --format waybar` JSON and `$XDG_RUNTIME_DIR/agent-sentinel-status.json`, with optional snippets in [`integrations/`](integrations/). |

---

## System & Architecture Compatibility

> **Note:** Agent Sentinel is built specifically for **Linux** desktop environments (`gtk4-layer-shell`, Unix Domain Sockets, `/proc` inspection, `systemd --user`). Windows and macOS are not supported.

### CPU Architectures

| Architecture | Support Status | Notes |
| :--- | :--- | :--- |
| **`x86_64` (amd64)** | **Tier 1 · Verified** | Primary development target; `cargo build --release`, Wayland layer-shell UI, Python daemon, and tests verified end-to-end. |
| **`aarch64` (arm64)** | **Tier 2 · Source-Compatible** | Pure Rust + Python implementation with zero `x86_64` assembly; listed in [`PKGBUILD`](PKGBUILD). Requires native Wayland + GTK4 libraries on target host. |
| **`riscv64` / others** | Experimental | Compiles wherever Rust (`rustc`), GTK4, `gtk4-layer-shell`, and Python 3.11+ are packaged. |

### Linux Distributions & Wayland Compositors

- **Distributions**:
  - **Arch Linux / CachyOS / EndeavourOS**: First-class [`PKGBUILD`](PKGBUILD) (`agent-sentinel-git`) + one-command [`scripts/install.sh`](scripts/install.sh).
  - **Fedora / Debian / Ubuntu / openSUSE / NixOS**: Supported by installing system `gtk4`, `gtk4-layer-shell`, `rust`/`cargo`, `python3` (>= 3.11), and `pipewire`.
- **Compositors**:
  - **Niri** *(Primary, Verified)*: Full active-window tracking, unfocused-interrupt detection, and one-click window/workspace focus activation.
  - **Hyprland / Sway / River / Wayfire / Labwc**: Compatible with all `zwlr_layer_shell_v1` Wayland compositors for overlay rendering and alerts.
  - **GNOME Wayland / X11**: Not natively supported (`gtk4-layer-shell` requires `zwlr_layer_shell_v1`).

---

## Quick Start

### 1. Install Dependencies (Arch Linux)

```bash
sudo pacman -S --needed rust cargo gtk4 gtk4-layer-shell python pipewire pkgconf
```

### 2. Build & Install User Services

```bash
git clone https://github.com/Lusty1455/agent-sentinel.git
cd agent-sentinel
bash scripts/install.sh
```

This builds `agent-sentinel-ui` in `--release` mode (`LTO + strip + opt-level = "z"`), links `~/.local/bin/agent-sentinel-ui` and `~/.local/bin/agent-sentinel-bridge.py`, and enables `agent-sentineld.service` and `agent-sentinel-ui.service`.

### 3. Bind a Compositor Shortcut (Example: Niri)

```kdl
Mod+I hotkey-overlay-title="Agent Sentinel: Toggle Overlay" { spawn "agent-sentinel-ui" "toggle"; }
```

### 4. Arch Linux Package (`PKGBUILD`)

```bash
makepkg -si
systemctl --user enable --now agent-sentineld.service agent-sentinel-ui.service
```

---

## Optional External Bar Integrations (`integrations/`)

Agent Sentinel runs independently without any panel plugin. If you also want a clickable status pill embedded inside your bar:

- **Waybar**: Copy snippets from [`integrations/waybar/config.jsonc`](integrations/waybar/config.jsonc) and [`integrations/waybar/style.css`](integrations/waybar/style.css) (polls `agent-sentinel-ui status --format waybar`).
- **DankMaterialShell (DMS)**: Link [`integrations/dms/`](integrations/dms/) to `~/.config/dms/plugins/agentSentinel` (reads `$XDG_RUNTIME_DIR/agent-sentinel-status.json` and executes `agent-sentinel-ui toggle`).

---

## CLI & Architecture

```bash
agent-sentinel-ui run [--show]             # Start resident GTK4 layer-shell overlay service
agent-sentinel-ui toggle                   # Toggle centered overlay panel
agent-sentinel-ui status [--format waybar] # Print live status JSON (raw or Waybar format)
agent-sentinel-ui sound-test [kind]        # Audition chime (complete | attention | error)
agent-sentinel-bridge.py --check           # Probe $XDG_RUNTIME_DIR/agent-sentineld.sock health
```

- [Architecture Overview](docs/ARCHITECTURE.md)
- [Contributing Guide](docs/CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)

## License

[MIT](LICENSE)
