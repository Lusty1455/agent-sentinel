# Agent Sentinel 项目架构与运维指南 (AGENTS.md)

> 本文档为 **Agent Sentinel (`v0.1.0-beta`)** 的项目结构与开发运维说明。

---

## 1. 项目定位与运行架构

- **项目定位**：完全独立运行的 Linux Wayland 多 AI Agent 状态监视与灵动岛浮层程序（不绑定任何特定桌面 Shell）。
- **核心组件**：
  - **后端守护进程 (`agent-sentineld`)**：`daemon/agent_sentinel/server.py` 异步监听 `$XDG_RUNTIME_DIR/agent-sentineld.sock`，汇总各桌面端/终端 AI 会话事件与本地日志。
  - **独立浮层 UI (`agent-sentinel-ui`)**：Rust + GTK4 + `gtk4-layer-shell` 挂载于 `Layer::Top`（`exclusive_zone = 0`），响应事件自动弹出提示/审批面板，并监听 `$XDG_RUNTIME_DIR/agent-sentinel-ui.sock` 提供 `toggle|show|hide|status` 控制与 Waybar JSON 输出。
  - **通用事件桥接 (`scripts/agent-sentinel-bridge.py`)**：承接 Antigravity / Pi / `agents-spy` 等外部工具与 Hook 的生命周期事件。
  - **可选外部状态栏集成 (`integrations/`)**：提供 Waybar 与 DankMaterialShell (DMS) 的解耦状态胶囊示例（仅读取状态、点击触发 `agent-sentinel-ui toggle`）。

---

## 2. 目录结构

```text
agent-sentinel/
├── AGENTS.md                       # 架构与开发运维说明
├── CHANGELOG.md                    # 版本发布记录 (始于 v0.1.0-beta)
├── PKGBUILD                        # Arch Linux / AUR 打包脚本 (agent-sentinel-git)
├── README.md                       # English documentation
├── README.zh-CN.md                 # 简体中文文档
├── agent-sentinel-ui/              # Rust + GTK4 Layer-Shell 独立浮层
│   ├── Cargo.toml
│   └── src/
├── assets/                         # 图标与 PipeWire 合成提示音 (.wav)
├── daemon/                         # Python 异步会话守护进程与多 Agent 适配器
│   ├── pyproject.toml
│   ├── agent_sentinel/
│   └── tests/
├── docs/                           # ARCHITECTURE.md & CONTRIBUTING.md
├── integrations/                   # 可选状态栏集成示例 (Waybar / DMS)
├── scripts/
│   ├── agent-sentinel-bridge.py    # 统一 Agent Hook 桥接脚本
│   ├── generate-sounds.py          # 提示音 WAV 生成工具
│   ├── install.sh                  # Release 编译与用户级 systemd 服务安装脚本
│   └── test-ui.sh                  # 四态测试数据注入与验证脚本
└── systemd/
    ├── agent-sentineld.service     # 守护进程单元模板
    └── agent-sentinel-ui.service   # 独立浮层单元模板
```

---

## 3. 常用开发与验证命令

```bash
# 1. Rust UI 格式化、严格检查与单元测试
cargo fmt --manifest-path agent-sentinel-ui/Cargo.toml -- --check
cargo clippy --manifest-path agent-sentinel-ui/Cargo.toml --all-targets -- -D warnings
cargo test --manifest-path agent-sentinel-ui/Cargo.toml

# 2. Python 守护进程单元测试
PYTHONPATH=./daemon python3 -m unittest discover -s ./daemon/tests

# 3. 桥接探针与状态查询
python3 ~/.local/bin/agent-sentinel-bridge.py --check
agent-sentinel-ui status
agent-sentinel-ui status --format waybar

# 4. 本地 Release 编译并部署 systemd 用户服务
bash scripts/install.sh
```
