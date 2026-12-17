#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCAL_BIN="${HOME}/.local/bin"
ICON_DIR="${HOME}/.local/share/icons/hicolor/scalable/status"
APP_DIR="${HOME}/.local/share/applications"
SYSTEMD_DIR="${HOME}/.config/systemd/user"

mkdir -p "$LOCAL_BIN" "$ICON_DIR" "$APP_DIR" "$SYSTEMD_DIR"

# 1. Install SVG tray icons into user XDG hicolor icon theme
for icon in caffeine-off.svg caffeine-on.svg caffeine-auto.svg; do
    install -m 0644 "${REPO_DIR}/assets/icons/${icon}" "${ICON_DIR}/${icon}"
done

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

# 2. Install ~/.local/bin/caffeine wrapper pinned to /usr/bin/python3
cat > "${LOCAL_BIN}/caffeine" <<EOF
#!/usr/bin/python3
import sys

sys.path.insert(0, "${REPO_DIR}")

from caffeine.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
EOF
chmod 0755 "${LOCAL_BIN}/caffeine"

# 3. Install desktop launcher for KDE Application Launcher / shortcuts
sed "s|^Exec=.*|Exec=${LOCAL_BIN}/caffeine toggle|" \
    "${REPO_DIR}/desktop/caffeine-toggle.desktop" \
    > "${APP_DIR}/caffeine-toggle.desktop"
chmod 0644 "${APP_DIR}/caffeine-toggle.desktop"

# 4. Install and enable/restart systemd user service
install -m 0644 "${REPO_DIR}/systemd/caffeine.service" "${SYSTEMD_DIR}/caffeine.service"
systemctl --user daemon-reload
systemctl --user enable caffeine.service >/dev/null
if systemctl --user is-active --quiet caffeine.service; then
    systemctl --user restart caffeine.service
else
    systemctl --user start caffeine.service
fi

echo "Installed Caffeine successfully."
echo "Service status: $(systemctl --user is-active caffeine.service)"
