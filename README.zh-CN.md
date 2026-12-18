<div align="center">
  # Agent Sentinel

  **基于 Rust + GTK4 + `gtk4-layer-shell` 与异步 Python 守护进程的 Linux Wayland 独立 AI Agent 状态监视与灵动岛浮层。**  
  完全脱离任何特定桌面 Shell 独立运行，同时提供标准状态 JSON 接口与可选状态栏集成示例。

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
    <a href="README.md">English</a> · <b>简体中文</b>
  </p>
</div>

---

## 核心特性

| 模块 | 功能说明 |
| :--- | :--- |
| **独立 Wayland 浮层 (`agent-sentinel-ui`)** | 使用 Rust + GTK4 + `gtk4-layer-shell` 挂载于 `Layer::Top`（`exclusive_zone = 0`），始终位于顶栏正下方居中区域，永不遮挡顶部任务栏信息。 |
| **非侵入式动态提醒（3s 自动收起）** | 任务**完成**时轻柔弹出并在 3 秒后自动收起（鼠标悬停暂停倒计时）；任务**意外失败/暂停中断**时，自动检测当前聚焦窗口，仅在聚焦于非 Agent 窗口时弹出提醒。 |
| **交互式审批与问答** | 遇到审批或提问请求时自动展开交互卡片：支持键盘快捷键（`Esc` 关闭、`1`–`4` 切换分类、`a`/`d` 快速审批）及内嵌回复框；交互按钮与卡片跳转区物理隔离，杜绝误触。 |
| **桌面端优先多 Agent 监听** | 内置 `agent-sentineld` 异步守护进程与通用桥接器，支持在设置面板中按 Agent 独立开关通知、切换「桌面端优先 / CLI 优先」，并通过原生目录选择器绑定 **Antigravity (AGY)**、**Claude**、**Codex**、**Pi Agent**、**OpenCode** 及其他 CLI。 |
| **GitHub Actions 监控（REST API）** | 可在 `~/.config/agent-sentinel/config.json` 的 `agents.github_actions` 中配置监控仓库（`enabled`、`path` 如 `owner/repo,owner/other`，可选环境变量 `GITHUB_TOKEN` / `GH_TOKEN` 提高限额），点击卡片通过 `xdg-open` 在浏览器打开对应 Run 页面。 |
| **PipeWire 专属提示音引擎** | 内置 48kHz 立体声合成和弦 WAV（`pw-play` / `paplay`），具备状态跃迁去抖与 `~/.config/agent-sentinel/sounds/` 自定义音频覆盖能力。 |
| **标准状态接口与可选栏集成** | 原生提供 `agent-sentinel-ui status --format waybar` 与 `$XDG_RUNTIME_DIR/agent-sentinel-status.json`，并在 [`integrations/`](integrations/) 附带 Waybar 与 DMS 可选集成示例。 |

---

## 系统与架构兼容性

> **说明**：本项目依赖 Linux 专属底层栈（`gtk4-layer-shell`、`systemd --user`、Unix Domain Socket、`/proc` 进程树探活），仅支持 **Linux** 主流发行版，不支持 Windows / macOS。

### CPU 架构支持

| CPU 架构 | 支持级别 | 说明 |
| :--- | :--- | :--- |
| **`x86_64` (amd64)** | **Tier 1 · 已实测验证** | 主力开发与实测平台；Rust UI、Python 守护进程、Niri/Kitty 联动与单元测试已全链路验证通过。 |
| **`aarch64` (arm64)** | **Tier 2 · 源码兼容** | 纯 Rust 与 Python 实现，无 `x86_64` 专属内联汇编；已纳入 [`PKGBUILD`](PKGBUILD) 编译架构，可在 ARM64 Linux 设备直接源码编译部署。 |
| **`riscv64` 等其他架构** | 实验性 | 只要系统源提供稳定版 Rust 工具链、GTK4、`gtk4-layer-shell` 与 Python 3.11+ 即可编译运行。 |

### Linux 发行版与 Wayland 合成器

- **发行版**：
  - **Arch Linux / CachyOS / EndeavourOS**：提供标准 [`PKGBUILD`](PKGBUILD)（`agent-sentinel-git`）及一键安装脚本 [`scripts/install.sh`](scripts/install.sh)。
  - **Fedora / Debian / Ubuntu / openSUSE / NixOS**：安装对应系统的 `gtk4`、`gtk4-layer-shell`、`rust`、`python3`（>= 3.11）与 `pipewire` 后直接源码安装即可。
- **Wayland 合成器**：
  - **Niri** *（主力已验证）*：支持窗口标题/PID 检测、非 Agent 窗口失焦中断弹窗、一键聚焦目标窗口与 Kitty/WezTerm 标签页。
  - **Hyprland / Sway / River / Wayfire / Labwc**：完整支持浮层渲染、3 秒动态提醒、音频与设置面板（均基于标准 `zwlr_layer_shell_v1` 协议）。
  - **GNOME Wayland / X11**：暂不原生支持（`gtk4-layer-shell` 依赖 `zwlr_layer_shell_v1` 协议）。

---

## 快速安装

### 1. 安装系统依赖（以 Arch Linux 为例）

```bash
sudo pacman -S --needed rust cargo gtk4 gtk4-layer-shell python pipewire pkgconf
```

### 2. 编译并安装用户级服务

```bash
git clone https://github.com/Lusty1455/agent-sentinel.git
cd agent-sentinel
bash scripts/install.sh
```

脚本将自动编译 Release 二进制（开启 `LTO + strip + opt-level = "z"` 优化）、链接 `~/.local/bin/agent-sentinel-ui` 与 `~/.local/bin/agent-sentinel-bridge.py`，并启动 `agent-sentineld.service` 与 `agent-sentinel-ui.service`。

### 3. 绑定快捷键（以 Niri 为例）

```kdl
Mod+I hotkey-overlay-title="Agent Sentinel: Toggle Overlay" { spawn "agent-sentinel-ui" "toggle"; }
```

### 4. Arch Linux 本地打包安装 (`PKGBUILD`)

```bash
makepkg -si
systemctl --user enable --now agent-sentineld.service agent-sentinel-ui.service
```

---

## 可选外部状态栏集成 (`integrations/`)

Agent Sentinel 核心完全独立运行；如果你还想在自己的状态栏里嵌入一颗可点击的计数小胶囊，可以直接复用 [`integrations/`](integrations/) 里的解耦示例：

- **Waybar**：参考 [`integrations/waybar/config.jsonc`](integrations/waybar/config.jsonc) 与 [`integrations/waybar/style.css`](integrations/waybar/style.css)，直接调用 `agent-sentinel-ui status --format waybar`。
- **DankMaterialShell (DMS)**：将 [`integrations/dms/`](integrations/dms/) 软链接到 `~/.config/dms/plugins/agentSentinel`，仅读取 `$XDG_RUNTIME_DIR/agent-sentinel-status.json` 并在点击时触发 `agent-sentinel-ui toggle`。

---

## 常用控制命令与文档

```bash
agent-sentinel-ui run [--show]             # 前台启动浮层服务
agent-sentinel-ui toggle                   # 切换展开 / 收起面板
agent-sentinel-ui status [--format waybar] # 查看运行状态 JSON（或 Waybar 格式）
agent-sentinel-ui sound-test [kind]        # 试听提示音 (complete | attention | error)
agent-sentinel-bridge.py --check           # 检测守护进程 Socket 连通性
```

- [架构设计说明 (ARCHITECTURE)](docs/ARCHITECTURE.md)
- [开发与贡献规范 (CONTRIBUTING)](docs/CONTRIBUTING.md)
- [更新日志 (CHANGELOG)](CHANGELOG.md)

## 开源协议

[MIT License](LICENSE)
