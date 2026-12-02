# Maintainer: Lusty1455 <linkael686@gmail.com>

pkgname=agent-sentinel-git
_pkgname=agent-sentinel
pkgver=0.1.0beta
pkgrel=1
pkgdesc="Native Wayland AI Agent Sentinel & Dynamic Overlay for Linux (Rust + GTK4 + Python daemon)"
arch=('x86_64' 'aarch64')
url="https://github.com/Lusty1455/agent-sentinel"
license=('MIT')
depends=(
  'gtk4'
  'gtk4-layer-shell'
  'python'
  'pipewire'
)
makedepends=(
  'git'
  'rust'
  'cargo'
  'pkgconf'
  'python-build'
  'python-installer'
  'python-setuptools'
  'python-wheel'
)
optdepends=(
  'niri: window focus activation and compositor-aware interruption checks'
  'kitty: tab/pane focusing for terminal agents'
  'wezterm: pane focusing for terminal agents'
  'waybar: optional status bar widget via integrations/waybar'
  'dankmaterialshell-git: optional DankBar status pill via integrations/dms'
)
provides=('agent-sentinel')
conflicts=('agent-sentinel')
source=("git+${url}.git")
sha256sums=('SKIP')

pkgver() {
  cd "$srcdir/$_pkgname"
  git describe --long --tags 2>/dev/null | sed 's/^v//;s/-/./g;s/\.g/.r/;s/\.r/r/' || echo "0.1.0beta.r$(git rev-list --count HEAD).$(git rev-parse --short HEAD)"
}

build() {
  cd "$srcdir/$_pkgname"
  cargo build --release --manifest-path agent-sentinel-ui/Cargo.toml
  python -m build --wheel --no-isolation daemon
}

package() {
  cd "$srcdir/$_pkgname"

  # 1. Standalone GTK4 Layer-Shell overlay UI
  install -Dm755 agent-sentinel-ui/target/release/agent-sentinel-ui "$pkgdir/usr/bin/agent-sentinel-ui"

  # 2. Python daemon & multi-agent adapters
  python -m installer --destdir="$pkgdir" daemon/dist/*.whl
  install -Dm755 scripts/agent-sentinel-bridge.py "$pkgdir/usr/bin/agent-sentinel-bridge.py"

  # 3. Shared icons, chimes, and optional desktop bar integration examples
  install -dm755 "$pkgdir/usr/share/agent-sentinel/assets"
  cp -r assets/* "$pkgdir/usr/share/agent-sentinel/assets/"
  install -dm755 "$pkgdir/usr/share/agent-sentinel/integrations"
  cp -r integrations/* "$pkgdir/usr/share/agent-sentinel/integrations/"

  # 4. Systemd user units (system-wide paths)
  install -Dm644 /dev/stdin "$pkgdir/usr/lib/systemd/user/agent-sentineld.service" <<'EOF'
[Unit]
Description=Agent Sentinel Linux Session Daemon
PartOf=graphical-session.target
After=graphical-session.target
Requisite=graphical-session.target

[Service]
Type=simple
ExecStart=/usr/bin/agent-sentineld
Restart=on-failure
RestartSec=3

[Install]
WantedBy=graphical-session.target
EOF

  install -Dm644 /dev/stdin "$pkgdir/usr/lib/systemd/user/agent-sentinel-ui.service" <<'EOF'
[Unit]
Description=Agent Sentinel Independent Wayland Overlay UI
PartOf=graphical-session.target
After=graphical-session.target agent-sentineld.service
Requisite=graphical-session.target

[Service]
Type=simple
Environment=AGENT_SENTINEL_ASSETS_DIR=/usr/share/agent-sentinel/assets
ExecStart=/usr/bin/agent-sentinel-ui run
Restart=on-failure
RestartSec=2

[Install]
WantedBy=graphical-session.target
EOF

  install -Dm644 LICENSE "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
}
