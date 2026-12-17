"""XDG configuration and state persistence for Caffeine."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def xdg_config_home() -> Path:
    """Return the user's XDG config directory."""
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def xdg_state_home() -> Path:
    """Return the user's XDG state directory."""
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")


def xdg_data_home() -> Path:
    """Return the user's XDG data directory."""
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def default_config_path() -> Path:
    """Return the default path to Caffeine's JSON configuration file."""
    return xdg_config_home() / "caffeine" / "config.json"


def default_backup_path() -> Path:
    """Return the default path to the KDE config backup snapshot."""
    return xdg_state_home() / "caffeine" / "config_backup.json"


def atomic_write_json(path: Path, data: Any) -> None:
    """Atomically write JSON data to disk using temp file + fsync + replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


@dataclass
class AppConfig:
    """Persistent user configuration for Caffeine."""

    auto_mode: bool = False
    notifications: bool = True
    auto_grace_seconds: int = 60
    watch_processes: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> AppConfig:
        """Build a validated AppConfig from a parsed JSON dict."""
        grace = raw.get("auto_grace_seconds", 60)
        try:
            grace_int = max(0, int(grace))
        except (TypeError, ValueError):
            grace_int = 60

        patterns_raw = raw.get("watch_processes", [])
        patterns: list[str] = []
        if isinstance(patterns_raw, list):
            patterns = [str(item).strip() for item in patterns_raw if str(item).strip()]

        return cls(
            auto_mode=bool(raw.get("auto_mode", False)),
            notifications=bool(raw.get("notifications", True)),
            auto_grace_seconds=grace_int,
            watch_processes=patterns,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize AppConfig to a JSON-compatible dictionary."""
        return asdict(self)


def load_config(path: Path | None = None) -> AppConfig:
    """Load configuration from disk, returning defaults if missing or invalid."""
    cfg_path = path or default_config_path()
    if not cfg_path.exists():
        return AppConfig()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return AppConfig()
    if not isinstance(raw, dict):
        return AppConfig()
    return AppConfig.from_dict(raw)


def save_config(config: AppConfig, path: Path | None = None) -> None:
    """Atomically persist configuration to disk."""
    cfg_path = path or default_config_path()
    atomic_write_json(cfg_path, config.to_dict())
