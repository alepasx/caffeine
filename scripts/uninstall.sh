#!/usr/bin/env bash
set -euo pipefail

LOCAL_BIN="${HOME}/.local/bin"
ICON_DIR="${HOME}/.local/share/icons/hicolor/scalable/status"
APP_DIR="${HOME}/.local/share/applications"
SYSTEMD_DIR="${HOME}/.config/systemd/user"

if [ -x "${LOCAL_BIN}/caffeine" ]; then
    "${LOCAL_BIN}/caffeine" off >/dev/null 2>&1 || true
elif command -v caffeine >/dev/null 2>&1; then
    caffeine off >/dev/null 2>&1 || true
fi

systemctl --user disable --now caffeine.service >/dev/null 2>&1 || true
rm -f "${SYSTEMD_DIR}/caffeine.service"
systemctl --user daemon-reload >/dev/null 2>&1 || true

rm -f "${APP_DIR}/caffeine-toggle.desktop"
rm -f "${ICON_DIR}/caffeine-off.svg" \
      "${ICON_DIR}/caffeine-on.svg" \
      "${ICON_DIR}/caffeine-auto.svg"

rm -f "${LOCAL_BIN}/caffeine"

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "Uninstalled Caffeine cleanly."
