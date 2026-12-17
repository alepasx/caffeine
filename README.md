<img src="assets/icons/caffeine-on.svg" width="56" height="56" alt="Caffeine">

# Caffeine

A native **KDE Plasma 6** system tray toggle, systemd user daemon, and CLI that keeps your laptop completely awake when active — blocking **suspend, hibernate, idle sleep, display-off locking, screen lock, and lid-closed sleep/lock** across AC, Battery, and Low Battery — and restores your original KDE settings automatically when turned off.

## How It Works

When Caffeine is active, it engages four defense-in-depth layers simultaneously (no `sudo` or root changes required):

1. **`systemd-logind` block inhibitor**: Acquires `sleep:idle:handle-lid-switch` in `block` mode via `org.freedesktop.login1.Manager.Inhibit`.
2. **KDE PowerDevil `PolicyAgent`**: Calls `AddInhibition` with `InterruptSession | ChangeScreenSettings` (`5`).
3. **ScreenSaver / KScreenLocker**: Calls `org.freedesktop.ScreenSaver.Inhibit`.
4. **Atomic KDE config override & restore**: Snapshots your current `powerdevilrc` (`LidAction`, `AutoSuspendAction` across `AC`, `Battery`, `LowBattery`) and `kscreenlockerrc` (`Autolock`, `LockOnResume`) to `~/.local/state/caffeine/config_backup.json`, applies awake overrides, reloads PowerDevil and KScreenLocker over D-Bus, and restores every key identically when deactivated (including on `SIGINT`/`SIGTERM` or crash recovery on next startup).

## Requirements

- KDE Plasma 6 (Wayland or X11)
- `systemd-logind`
- System Python 3 (`/usr/bin/python3`) with PyGObject (`python-gobject`)
- SVG rendering: `librsvg` and `gdk-pixbuf2` with GObject introspection
- `kreadconfig6` & `kwriteconfig6` (standard KDE Frameworks 6)

## Install

```bash
git clone https://github.com/alepasx/caffeine.git
cd caffeine
./scripts/install.sh
```

This installs only inside your user home directory:
- SVG tray icons -> `~/.local/share/icons/hicolor/scalable/status/`
- CLI wrapper -> `~/.local/bin/caffeine`
- Desktop toggle launcher -> `~/.local/share/applications/caffeine-toggle.desktop`
- User systemd service -> `~/.config/systemd/user/caffeine.service` (enabled and started immediately)

## Usage

### System Tray

- **Left-click**: Toggle Caffeine On / Off.
- **Right-click**:
  - Live status & protection summary
  - `Turn Caffeine On` / `Turn Caffeine Off`
  - `Stay Awake For...` (`30 minutes`, `1 hour`, `2 hours`, `4 hours`, `Indefinitely`)
  - `Auto-activate for active tasks` (off by default)
  - `Desktop notifications`
  - `Quit`

Icon states:
- Thin gray crossed-out cup (`caffeine-off`): Inactive
- Thin muted amber cup with steam (`caffeine-on`): Active (manual / timed)
- Thin muted blue-gray cup with a small A (`caffeine-auto`): Active via Auto mode

### CLI

```bash
caffeine on                  # Keep awake indefinitely (even with lid closed)
caffeine on --minutes 60     # Auto-disable after 60 minutes
caffeine on --hours 2        # Auto-disable after 2 hours
caffeine off                 # Deactivate and restore original KDE power/lock settings
caffeine toggle              # Toggle manual mode
caffeine auto on             # Auto-activate while watched tasks/AI agents run
caffeine auto off            # Disable Auto mode
caffeine status              # Show current mode, timer, detected sources, and layers
caffeine status --json       # Machine-readable status
caffeine check               # Inspect live logind, PowerDevil, lid, and KDE config state
```

### Configuration

Optional user settings live at `~/.config/caffeine/config.json`:

```json
{
  "auto_grace_seconds": 60,
  "auto_mode": false,
  "notifications": true,
  "watch_processes": []
}
```

- `auto_mode`: When enabled, watches `systemd-logind` for active `T3 Code` agent runs and `/proc` for active coding/LLM tasks (`claude`, `claude-code`, `codex`, `opencode`, `aider`, `llama-server`, `llama-cli`, active `ollama run`/`runner`, active `lms chat`/`load`), plus any substrings added to `watch_processes`.
- `auto_grace_seconds`: Cooldown before deactivating after watched tasks finish.

## Uninstall

```bash
cd caffeine
./scripts/uninstall.sh
```

Optionally remove saved preferences/state as well:

```bash
rm -rf ~/.config/caffeine ~/.local/state/caffeine
```
