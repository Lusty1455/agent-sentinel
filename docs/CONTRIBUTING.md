# Contributing to Agent Sentinel

Thank you for contributing to **Agent Sentinel**!

## Development Prerequisites

- **Rust**: stable toolchain (`cargo`, `rustfmt`, `clippy`)
- **System Libraries**: `gtk4` (>= 4.10), `gtk4-layer-shell`, `pkg-config`, `pipewire`
- **Python**: 3.11+

## Local Verification Gate

Run all checks before submitting a pull request:

```bash
# Rust UI formatting, linting, and tests
cargo fmt --manifest-path agent-sentinel-ui/Cargo.toml -- --check
cargo clippy --manifest-path agent-sentinel-ui/Cargo.toml --all-targets -- -D warnings
cargo test --manifest-path agent-sentinel-ui/Cargo.toml

# Python daemon tests
PYTHONPATH=./daemon python3 -m unittest discover -s ./daemon/tests

# Shell & PKGBUILD syntax checks
bash -n scripts/install.sh scripts/test-ui.sh PKGBUILD
```

## Guidelines

1. **No Hardcoded User Paths**: Never hardcode `/home/<user>` in source code, scripts, unit files, or tests. Use `XDG_*` variables, `%h`, or `$HOME`.
2. **Non-Blocking GTK Main Thread**: Keep socket I/O and audio playback off the GTK main thread (`std::thread` + `async_channel` + `glib::spawn_future_local`).
3. **Zero Panics in Production Paths**: Avoid `.unwrap()` / `.expect()` on runtime IO or thread spawning; handle errors gracefully with structured stderr logs.
4. **Click Isolation**: Card body click handlers (`focus_session`) must remain physically separate from interactive action button bars.
5. **Shell Independence**: Keep core runtime binaries (`agent-sentinel-ui`, `agent-sentineld`) decoupled from desktop-specific shells; place bar connectors inside `integrations/`.
