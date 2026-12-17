"""CLI and systemd/D-Bus diagnostics client for Caffeine."""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
import time
from typing import Any, Optional

from caffeine import BUS_NAME, INTERFACE_NAME, OBJECT_PATH
from caffeine.config import default_backup_path, load_config
from caffeine.inhibitor import read_lid_closed
from caffeine.kde_config import KdeConfigManager, _clean_env
from caffeine.tray import format_duration


def _call_daemon(method: str, params: Any = None, auto_start: bool = False) -> Any:
    from gi.repository import Gio

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    try:
        return bus.call_sync(
            BUS_NAME,
            OBJECT_PATH,
            INTERFACE_NAME,
            method,
            params,
            None,
            Gio.DBusCallFlags.NONE,
            5000,
            None,
        )
    except Exception as exc:
        if not auto_start:
            raise
        if "ServiceUnknown" not in str(exc) and "NameHasNoOwner" not in str(exc):
            raise
        subprocess.run(
            ["systemctl", "--user", "start", "caffeine.service"],
            check=True,
            capture_output=True,
            text=True,
            env=_clean_env(),
        )
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            try:
                return bus.call_sync(
                    BUS_NAME,
                    OBJECT_PATH,
                    INTERFACE_NAME,
                    method,
                    params,
                    None,
                    Gio.DBusCallFlags.NONE,
                    5000,
                    None,
                )
            except Exception:
                time.sleep(0.15)
        raise RuntimeError("Started caffeine.service, but D-Bus service did not appear in time") from exc


def _get_daemon_status(auto_start: bool = False) -> Optional[dict[str, Any]]:
    try:
        res = _call_daemon("GetStatus", None, auto_start=auto_start)
        return json.loads(res.unpack()[0])
    except Exception:
        return None


def _print_status(status: dict[str, Any], as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(status, indent=2))
        return

    state_label = "ACTIVE" if status.get("active") else "INACTIVE"
    mode = status.get("mode", "off")
    print(f"Caffeine: {state_label} (mode: {mode})")

    rem = status.get("remaining_seconds")
    if rem is not None:
        print(f"  Timer remaining: {format_duration(rem)}")
    if status.get("reason"):
        print(f"  Reason:          {status['reason']}")
    print(f"  Auto mode:       {'ON' if status.get('auto_mode') else 'OFF'}")
    if status.get("detected_sources"):
        print(f"  Detected:        {', '.join(status['detected_sources'])}")
    lid = status.get("lid_closed")
    if lid is not None:
        print(f"  Lid state:       {'closed' if lid else 'open'}")

    layers = status.get("layers", {})
    if layers:
        print("  Protection layers:")
        print(f"    systemd-logind (sleep:idle:handle-lid-switch): {'OK' if layers.get('logind') else 'off'}")
        print(f"    PowerDevil PolicyAgent:                        {'OK' if layers.get('powerdevil_policy') else 'off'}")
        print(f"    ScreenSaver / KScreenLocker:                   {'OK' if layers.get('screensaver') else 'off'}")
        print(f"    KDE config overrides (lid/suspend/lock):       {'OK' if layers.get('kde_config_override') else 'off'}")
        if layers.get("errors"):
            print(f"    Errors: {layers['errors']}")


def _run_check() -> int:
    print("=== Caffeine Live Check ===")
    status = _get_daemon_status(auto_start=False)
    if status is None:
        cfg = load_config()
        print("Daemon: NOT RUNNING (run `systemctl --user start caffeine.service`)")
        print(f"Config: auto_mode={cfg.auto_mode}, notifications={cfg.notifications}")
    else:
        _print_status(status, as_json=False)

    print("\n=== KDE Config Snapshot ===")
    kde = KdeConfigManager()
    print(f"Backup snapshot present ({default_backup_path()}): {kde.has_backup()}")
    for key, val in kde.inspect_current().items():
        print(f"  {key} = {val if val is not None else '<UNSET>'}")

    print("\n=== Live System State ===")
    lid = read_lid_closed()
    print(f"Lid state (/proc/acpi/button/lid): {'closed' if lid else 'open' if lid is False else 'unknown'}")

    env = _clean_env()
    try:
        lid_action = subprocess.run(
            [
                "qdbus6",
                "org.kde.Solid.PowerManagement",
                "/org/kde/Solid/PowerManagement/Actions/HandleButtonEvents",
                "lidAction",
            ],
            capture_output=True,
            text=True,
            env=env,
        )
        print(f"PowerDevil HandleButtonEvents.lidAction(): {lid_action.stdout.strip() or lid_action.stderr.strip()}")
    except OSError as exc:
        print(f"PowerDevil lidAction check error: {exc}")

    try:
        inhibit_out = subprocess.run(
            ["systemd-inhibit", "--list", "--no-pager"],
            capture_output=True,
            text=True,
            env=env,
        )
        print("\n--- systemd-inhibit --list ---")
        print(inhibit_out.stdout.strip())
    except OSError as exc:
        print(f"systemd-inhibit check error: {exc}")

    try:
        pa_out = subprocess.run(
            [
                "busctl",
                "--user",
                "get-property",
                "org.kde.Solid.PowerManagement",
                "/org/kde/Solid/PowerManagement/PolicyAgent",
                "org.kde.Solid.PowerManagement.PolicyAgent",
                "ActiveInhibitions",
                "--no-pager",
            ],
            capture_output=True,
            text=True,
            env=env,
        )
        print("\n--- PowerDevil PolicyAgent.ActiveInhibitions ---")
        print(pa_out.stdout.strip() or pa_out.stderr.strip())
    except OSError as exc:
        print(f"PolicyAgent check error: {exc}")

    return 0


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="caffeine",
        description="Prevent laptop suspend, lock, and lid-close sleep on KDE Plasma 6.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    on_p = sub.add_parser("on", help="Turn Caffeine ON (blocks suspend, lock, and lid close)")
    dur = on_p.add_mutually_exclusive_group()
    dur.add_argument("--minutes", type=int, default=0, help="Auto-disable after N minutes")
    dur.add_argument("--hours", type=float, default=0.0, help="Auto-disable after N hours")

    sub.add_parser("off", help="Turn Caffeine OFF and restore normal power/lock rules")
    sub.add_parser("toggle", help="Toggle manual Caffeine mode")

    auto_p = sub.add_parser("auto", help="Show or toggle automatic active-task detection")
    auto_p.add_argument("state", nargs="?", choices=("on", "off"), help="Turn auto mode on or off")

    status_p = sub.add_parser("status", help="Show current Caffeine status")
    status_p.add_argument("--json", action="store_true", help="Output JSON")

    sub.add_parser("check", help="Run live verification across logind, PowerDevil, and KDE configs")

    daemon_p = sub.add_parser("daemon", help="Run the tray/D-Bus background daemon")
    daemon_p.add_argument("--verbose", action="store_true", help="Enable debug logging")

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    """CLI entrypoint."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "daemon":
        level = logging.DEBUG if args.verbose else logging.INFO
        logging.basicConfig(
            level=level,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        )
        from caffeine.daemon import CaffeineDaemon

        return CaffeineDaemon().run()

    if args.command == "check":
        return _run_check()

    from gi.repository import GLib

    if args.command == "on":
        minutes = args.minutes
        if args.hours:
            minutes = max(1, int(round(args.hours * 60)))
        if minutes < 0:
            parser.error("Duration must be non-negative")
        _call_daemon("SetManual", GLib.Variant("(bu)", (True, minutes)), auto_start=True)
        status = _get_daemon_status()
        if status is not None:
            _print_status(status)
        return 0

    if args.command == "off":
        try:
            _call_daemon("SetManual", GLib.Variant("(bu)", (False, 0)), auto_start=False)
        except Exception as exc:
            if "ServiceUnknown" in str(exc) or "NameHasNoOwner" in str(exc):
                kde = KdeConfigManager()
                if kde.has_backup():
                    kde.restore_overrides()
                    print("Daemon was not running; restored stale KDE config overrides.")
                else:
                    print("Caffeine daemon is not running (already inactive).")
                return 0
            raise
        status = _get_daemon_status()
        if status is not None:
            _print_status(status)
        return 0

    if args.command == "toggle":
        _call_daemon("Toggle", None, auto_start=True)
        status = _get_daemon_status()
        if status is not None:
            _print_status(status)
        return 0

    if args.command == "auto":
        if args.state is None:
            status = _get_daemon_status()
            if status is None:
                cfg = load_config()
                print(f"Auto mode: {'ON' if cfg.auto_mode else 'OFF'} (daemon not running)")
            else:
                print(f"Auto mode: {'ON' if status.get('auto_mode') else 'OFF'}")
            return 0
        enabled = args.state == "on"
        _call_daemon("SetAutoMode", GLib.Variant("(b)", (enabled,)), auto_start=True)
        status = _get_daemon_status()
        if status is not None:
            _print_status(status)
        return 0

    if args.command == "status":
        status = _get_daemon_status(auto_start=False)
        if status is None:
            if args.json:
                cfg = load_config()
                print(
                    json.dumps(
                        {
                            "active": False,
                            "daemon_running": False,
                            "mode": "off",
                            "auto_mode": cfg.auto_mode,
                            "notifications": cfg.notifications,
                            "lid_closed": read_lid_closed(),
                        },
                        indent=2,
                    )
                )
            else:
                print("Caffeine daemon is not running. Start it with: systemctl --user start caffeine.service")
            return 1
        _print_status(status, as_json=args.json)
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
