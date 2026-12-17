"""Active workload detection via systemd-logind inhibitors and /proc inspection."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Callable, Iterable, Optional

LOGGER = logging.getLogger(__name__)

WATCHED_BINARIES: dict[str, str] = {
    "claude": "Claude Code",
    "claude-code": "Claude Code",
    "codex": "Codex",
    "opencode": "OpenCode",
    "aider": "Aider",
    "llama-server": "llama.cpp",
    "llama-cli": "llama.cpp",
}

SELF_CMD_MARKERS: tuple[str, ...] = (
    "caffeine/cli.py",
    "/.local/bin/caffeine",
    "caffeine.cli",
)


def default_logind_inhibitors() -> list[tuple[str, str, str, str, int, int]]:
    """Query active inhibitors from systemd-logind over system D-Bus."""
    from gi.repository import Gio

    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    result = bus.call_sync(
        "org.freedesktop.login1",
        "/org/freedesktop/login1",
        "org.freedesktop.login1.Manager",
        "ListInhibitors",
        None,
        None,
        Gio.DBusCallFlags.NONE,
        3000,
        None,
    )
    return list(result.unpack()[0])


class ActivityDetector:
    """Detects active coding agents, local LLM inference, and watched processes."""

    def __init__(
        self,
        watch_processes: Iterable[str] = (),
        inhibitor_provider: Optional[Callable[[], list[tuple[str, str, str, str, int, int]]]] = None,
        proc_dir: Path = Path("/proc"),
        uid: Optional[int] = None,
        self_pid: Optional[int] = None,
    ) -> None:
        self.watch_processes = [p.strip() for p in watch_processes if p and p.strip()]
        self._inhibitor_provider = inhibitor_provider or default_logind_inhibitors
        self.proc_dir = proc_dir
        self.uid = os.getuid() if uid is None else uid
        self.self_pid = os.getpid() if self_pid is None else self_pid

    def set_watch_processes(self, patterns: Iterable[str]) -> None:
        """Update user-configured watched process match substrings."""
        self.watch_processes = [p.strip() for p in patterns if p and p.strip()]

    def _detect_from_inhibitors(self) -> set[str]:
        sources: set[str] = set()
        try:
            inhibitors = self._inhibitor_provider()
        except Exception as exc:
            LOGGER.debug("Could not query logind inhibitors: %s", exc)
            return sources

        for _what, who, why, _mode, _uid, _pid in inhibitors:
            if who == "T3 Code" and "agent" in why.lower():
                sources.add("T3 Code (Agent)")
        return sources

    def _match_cmdline(self, args: list[str]) -> set[str]:
        if not args:
            return set()

        joined_lower = " ".join(args).lower()
        exe = os.path.basename(args[0]).lower()
        if exe == "caffeine" or any(marker in joined_lower for marker in SELF_CMD_MARKERS):
            return set()

        sources: set[str] = set()
        rest_lower = [arg.lower() for arg in args[1:]]

        if exe in WATCHED_BINARIES:
            sources.add(WATCHED_BINARIES[exe])
        elif exe == "ollama" and ("runner" in rest_lower or "run" in rest_lower):
            sources.add("Ollama")
        elif exe == "lms" and ("chat" in rest_lower or "load" in rest_lower):
            sources.add("LM Studio")

        for pattern in self.watch_processes:
            if pattern.lower() in joined_lower:
                sources.add(f"Custom ({pattern})")

        return sources

    def _detect_from_proc(self) -> set[str]:
        sources: set[str] = set()
        if not self.proc_dir.exists():
            return sources

        try:
            entries = list(self.proc_dir.iterdir())
        except OSError:
            return sources

        for entry in entries:
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            if pid == self.self_pid:
                continue
            try:
                if entry.stat().st_uid != self.uid:
                    continue
                raw_cmd = (entry / "cmdline").read_bytes()
            except OSError:
                continue

            if not raw_cmd:
                continue
            args = [part.decode("utf-8", errors="ignore") for part in raw_cmd.split(b"\x00") if part]
            sources.update(self._match_cmdline(args))

        return sources

    def detect(self) -> list[str]:
        """Return sorted unique names of currently detected active tasks."""
        found = self._detect_from_inhibitors()
        found.update(self._detect_from_proc())
        return sorted(found)
