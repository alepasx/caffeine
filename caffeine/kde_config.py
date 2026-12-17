"""KDE Plasma 6 PowerDevil and KScreenLocker config override & recovery."""

from __future__ import annotations

import json
import logging
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from caffeine.config import atomic_write_json, default_backup_path

LOGGER = logging.getLogger(__name__)

UNSET_SENTINEL = "__CAFFEINE_UNSET__"


@dataclass(frozen=True)
class ManagedKey:
    """Single KDE INI key managed during Caffeine active state."""

    file: str
    groups: tuple[str, ...]
    key: str
    override_value: str
    value_type: str = "string"

    def id_str(self) -> str:
        """Return a stable string identifier for serialization and diagnostics."""
        return f"{self.file}:{'/'.join(self.groups)}:{self.key}"


MANAGED_KEYS: tuple[ManagedKey, ...] = (
    ManagedKey("powerdevilrc", ("AC", "SuspendAndShutdown"), "LidAction", "0"),
    ManagedKey("powerdevilrc", ("AC", "SuspendAndShutdown"), "AutoSuspendAction", "0"),
    ManagedKey("powerdevilrc", ("Battery", "SuspendAndShutdown"), "LidAction", "0"),
    ManagedKey("powerdevilrc", ("Battery", "SuspendAndShutdown"), "AutoSuspendAction", "0"),
    ManagedKey("powerdevilrc", ("LowBattery", "SuspendAndShutdown"), "LidAction", "0"),
    ManagedKey("powerdevilrc", ("LowBattery", "SuspendAndShutdown"), "AutoSuspendAction", "0"),
    ManagedKey("kscreenlockerrc", ("Daemon",), "Autolock", "false", "bool"),
    ManagedKey("kscreenlockerrc", ("Daemon",), "LockOnResume", "false", "bool"),
)


def _clean_env() -> dict[str, str]:
    """Return environment with UTF-8 locale so Qt CLI tools do not warn on stderr."""
    env = os.environ.copy()
    lc_all = env.get("LC_ALL", "")
    lang = env.get("LANG", "")
    if lc_all in ("", "C", "POSIX") and lang in ("", "C", "POSIX"):
        env["LC_ALL"] = "C.UTF-8"
    elif lc_all in ("", "C", "POSIX"):
        env["LC_ALL"] = "C.UTF-8"
    return env


def _default_dbus_reloader() -> None:
    """Notify PowerDevil and KScreenLocker over session D-Bus to reload configs."""
    from gi.repository import Gio

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    targets = (
        (
            "org.kde.Solid.PowerManagement",
            "/org/kde/Solid/PowerManagement",
            "org.kde.Solid.PowerManagement",
            "reparseConfiguration",
        ),
        (
            "org.kde.screensaver",
            "/ScreenSaver",
            "org.kde.screensaver",
            "configure",
        ),
    )
    for service, obj_path, iface, method in targets:
        try:
            bus.call_sync(
                service,
                obj_path,
                iface,
                method,
                None,
                None,
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
        except Exception as exc:
            LOGGER.warning("Failed to reload %s.%s: %s", service, method, exc)


class KdeConfigManager:
    """Safely snapshots, overrides, reloads, and restores KDE power/lock settings."""

    def __init__(
        self,
        backup_path: Optional[Path] = None,
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        dbus_reloader: Optional[Callable[[], None]] = None,
    ) -> None:
        self.backup_path = backup_path or default_backup_path()
        self._runner = runner
        self._dbus_reloader = dbus_reloader or _default_dbus_reloader

    def has_backup(self) -> bool:
        """Return True if an active override backup snapshot exists on disk."""
        return self.backup_path.exists()

    def _run_tool(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return self._runner(
            args,
            check=True,
            capture_output=True,
            text=True,
            env=_clean_env(),
        )

    @staticmethod
    def _group_args(groups: tuple[str, ...]) -> list[str]:
        args: list[str] = []
        for grp in groups:
            args.extend(["--group", grp])
        return args

    def read_key(self, file: str, groups: tuple[str, ...], key: str) -> Optional[str]:
        """Read a KDE config key, returning None when the key is unset."""
        cmd = [
            "kreadconfig6",
            "--file",
            file,
            *self._group_args(groups),
            "--key",
            key,
            "--default",
            UNSET_SENTINEL,
        ]
        result = self._run_tool(cmd)
        value = result.stdout.rstrip("\r\n")
        if value == UNSET_SENTINEL:
            return None
        return value

    def write_key(
        self,
        file: str,
        groups: tuple[str, ...],
        key: str,
        value: Optional[str],
        value_type: str = "string",
    ) -> None:
        """Write or delete a KDE config key via kwriteconfig6."""
        cmd = ["kwriteconfig6", "--file", file, *self._group_args(groups), "--key", key]
        if value is None:
            cmd.append("--delete")
        else:
            if value_type == "bool":
                cmd.extend(["--type", "bool"])
            cmd.append(value)
        self._run_tool(cmd)

    def _snapshot_values(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for spec in MANAGED_KEYS:
            original = self.read_key(spec.file, spec.groups, spec.key)
            entries.append(
                {
                    "file": spec.file,
                    "groups": list(spec.groups),
                    "key": spec.key,
                    "value_type": spec.value_type,
                    "original_value": original,
                }
            )
        return entries

    def apply_overrides(self) -> None:
        """Snapshot original values (if no backup exists) and apply Caffeine overrides."""
        if not self.backup_path.exists():
            snapshot = {
                "version": 1,
                "entries": self._snapshot_values(),
            }
            atomic_write_json(self.backup_path, snapshot)

        for spec in MANAGED_KEYS:
            self.write_key(
                spec.file,
                spec.groups,
                spec.key,
                spec.override_value,
                value_type=spec.value_type,
            )

        self.reload_daemons()

    def restore_overrides(self) -> bool:
        """Restore original KDE settings from backup snapshot and remove backup."""
        if not self.backup_path.exists():
            return False

        raw = json.loads(self.backup_path.read_text(encoding="utf-8"))
        entries = raw.get("entries", [])
        for entry in entries:
            groups = tuple(entry["groups"])
            self.write_key(
                entry["file"],
                groups,
                entry["key"],
                entry.get("original_value"),
                value_type=entry.get("value_type", "string"),
            )

        self.reload_daemons()
        self.backup_path.unlink(missing_ok=True)
        return True

    def reload_daemons(self) -> None:
        """Ask PowerDevil and KScreenLocker to reload their configuration."""
        try:
            self._dbus_reloader()
        except Exception as exc:
            LOGGER.warning("Daemon reload failed: %s", exc)

    def inspect_current(self) -> dict[str, Optional[str]]:
        """Return current effective values for all managed KDE config keys."""
        result: dict[str, Optional[str]] = {}
        for spec in MANAGED_KEYS:
            try:
                result[spec.id_str()] = self.read_key(spec.file, spec.groups, spec.key)
            except Exception as exc:
                result[spec.id_str()] = f"<error: {exc}>"
        return result
