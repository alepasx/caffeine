"""Multi-layer suspend, idle, screen lock, and lid-close inhibition engine."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Optional

from caffeine import APP_NAME
from caffeine.kde_config import KdeConfigManager

LOGGER = logging.getLogger(__name__)

LOGIND_SERVICE = "org.freedesktop.login1"
LOGIND_PATH = "/org/freedesktop/login1"
LOGIND_IFACE = "org.freedesktop.login1.Manager"
LOGIND_WHAT = "sleep:idle:handle-lid-switch"

POLICY_AGENT_SERVICE = "org.kde.Solid.PowerManagement"
POLICY_AGENT_PATH = "/org/kde/Solid/PowerManagement/PolicyAgent"
POLICY_AGENT_IFACE = "org.kde.Solid.PowerManagement.PolicyAgent"
# Bitmask in PowerDevil::PolicyAgent::RequiredPolicy:
# 1 = InterruptSession (suspend/idle sleep), 4 = ChangeScreenSettings (dim/DPMS/lock)
POLICY_INHIBIT_TYPES = 5

SCREENSAVER_SERVICE = "org.freedesktop.ScreenSaver"
SCREENSAVER_PATH = "/org/freedesktop/ScreenSaver"
SCREENSAVER_IFACE = "org.freedesktop.ScreenSaver"


def read_lid_closed(proc_lid_root: Path = Path("/proc/acpi/button/lid")) -> Optional[bool]:
    """Return True if any ACPI lid reports closed, False if open, or None if unknown."""
    if not proc_lid_root.exists():
        return None
    saw_state = False
    for state_file in sorted(proc_lid_root.glob("*/state")):
        try:
            text = state_file.read_text(encoding="utf-8", errors="ignore").lower()
        except OSError:
            continue
        if "closed" in text:
            return True
        if "open" in text:
            saw_state = True
    return False if saw_state else None


class CaffeineInhibitor:
    """Manages 4 defense-in-depth inhibition layers for KDE Plasma 6 + systemd-logind."""

    def __init__(
        self,
        kde_config: Optional[KdeConfigManager] = None,
        system_bus: Any = None,
        session_bus: Any = None,
    ) -> None:
        self.kde_config = kde_config or KdeConfigManager()
        self._system_bus = system_bus
        self._session_bus = session_bus

        self.active = False
        self._reason = ""
        self._logind_fd: Optional[int] = None
        self._policy_cookie: Optional[int] = None
        self._screensaver_cookie: Optional[int] = None
        self._kde_overridden = False
        self._errors: dict[str, str] = {}

    def _get_system_bus(self) -> Any:
        if self._system_bus is None:
            from gi.repository import Gio

            self._system_bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        return self._system_bus

    def _get_session_bus(self) -> Any:
        if self._session_bus is None:
            from gi.repository import Gio

            self._session_bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        return self._session_bus

    def _acquire_logind(self, reason: str) -> None:
        from gi.repository import Gio, GLib

        bus = self._get_system_bus()
        result, out_fd_list = bus.call_with_unix_fd_list_sync(
            LOGIND_SERVICE,
            LOGIND_PATH,
            LOGIND_IFACE,
            "Inhibit",
            GLib.Variant("(ssss)", (LOGIND_WHAT, APP_NAME, reason, "block")),
            GLib.VariantType("(h)"),
            Gio.DBusCallFlags.NONE,
            5000,
            None,
            None,
        )
        if out_fd_list is None:
            raise RuntimeError("login1.Manager.Inhibit did not return a file descriptor list")
        fd_index = result.unpack()[0]
        new_fd = out_fd_list.get(fd_index)
        old_fd = self._logind_fd
        self._logind_fd = new_fd
        if old_fd is not None:
            try:
                os.close(old_fd)
            except OSError:
                pass

    def _release_logind(self) -> None:
        if self._logind_fd is not None:
            try:
                os.close(self._logind_fd)
            except OSError as exc:
                LOGGER.warning("Failed closing logind inhibitor fd: %s", exc)
            finally:
                self._logind_fd = None

    def _acquire_policy_agent(self, reason: str) -> None:
        from gi.repository import Gio, GLib

        bus = self._get_session_bus()
        result = bus.call_sync(
            POLICY_AGENT_SERVICE,
            POLICY_AGENT_PATH,
            POLICY_AGENT_IFACE,
            "AddInhibition",
            GLib.Variant("(uss)", (POLICY_INHIBIT_TYPES, APP_NAME, reason)),
            GLib.VariantType("(u)"),
            Gio.DBusCallFlags.NONE,
            5000,
            None,
        )
        new_cookie = int(result.unpack()[0])
        old_cookie = self._policy_cookie
        self._policy_cookie = new_cookie
        if old_cookie is not None and old_cookie != new_cookie:
            self._release_policy_cookie(old_cookie)

    def _release_policy_cookie(self, cookie: int) -> None:
        from gi.repository import Gio, GLib

        try:
            bus = self._get_session_bus()
            bus.call_sync(
                POLICY_AGENT_SERVICE,
                POLICY_AGENT_PATH,
                POLICY_AGENT_IFACE,
                "ReleaseInhibition",
                GLib.Variant("(u)", (cookie,)),
                None,
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
        except Exception as exc:
            LOGGER.warning("Failed releasing PolicyAgent cookie %s: %s", cookie, exc)

    def _release_policy_agent(self) -> None:
        if self._policy_cookie is not None:
            cookie = self._policy_cookie
            self._policy_cookie = None
            self._release_policy_cookie(cookie)

    def _acquire_screensaver(self, reason: str) -> None:
        from gi.repository import Gio, GLib

        bus = self._get_session_bus()
        result = bus.call_sync(
            SCREENSAVER_SERVICE,
            SCREENSAVER_PATH,
            SCREENSAVER_IFACE,
            "Inhibit",
            GLib.Variant("(ss)", (APP_NAME, reason)),
            GLib.VariantType("(u)"),
            Gio.DBusCallFlags.NONE,
            5000,
            None,
        )
        new_cookie = int(result.unpack()[0])
        old_cookie = self._screensaver_cookie
        self._screensaver_cookie = new_cookie
        if old_cookie is not None and old_cookie != new_cookie:
            self._release_screensaver_cookie(old_cookie)

    def _release_screensaver_cookie(self, cookie: int) -> None:
        from gi.repository import Gio, GLib

        try:
            bus = self._get_session_bus()
            bus.call_sync(
                SCREENSAVER_SERVICE,
                SCREENSAVER_PATH,
                SCREENSAVER_IFACE,
                "UnInhibit",
                GLib.Variant("(u)", (cookie,)),
                None,
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
        except Exception as exc:
            LOGGER.warning("Failed releasing ScreenSaver cookie %s: %s", cookie, exc)

    def _release_screensaver(self) -> None:
        if self._screensaver_cookie is not None:
            cookie = self._screensaver_cookie
            self._screensaver_cookie = None
            self._release_screensaver_cookie(cookie)

    def activate(self, reason: str) -> None:
        """Activate all 4 inhibition layers (or refresh reason if already active)."""
        reason_changed = self._reason != reason
        self._errors.clear()

        if self._logind_fd is None or reason_changed:
            try:
                self._acquire_logind(reason)
            except Exception as exc:
                self._errors["logind"] = str(exc)
                LOGGER.error("logind inhibit failed: %s", exc)

        if self._policy_cookie is None or reason_changed:
            try:
                self._acquire_policy_agent(reason)
            except Exception as exc:
                self._errors["powerdevil_policy"] = str(exc)
                LOGGER.error("PowerDevil PolicyAgent inhibit failed: %s", exc)

        if self._screensaver_cookie is None or reason_changed:
            try:
                self._acquire_screensaver(reason)
            except Exception as exc:
                self._errors["screensaver"] = str(exc)
                LOGGER.error("ScreenSaver inhibit failed: %s", exc)

        if not self._kde_overridden or not self.kde_config.has_backup():
            try:
                self.kde_config.apply_overrides()
                self._kde_overridden = True
            except Exception as exc:
                self._errors["kde_config_override"] = str(exc)
                LOGGER.error("KDE config override failed: %s", exc)

        self._reason = reason
        self.active = True

    def reapply_powerdevil(self) -> None:
        """Re-apply PowerDevil inhibition & config if PowerDevil restarted while active."""
        if not self.active:
            return
        self._policy_cookie = None
        self._errors.pop("powerdevil_policy", None)
        self._errors.pop("kde_config_override", None)
        try:
            self._acquire_policy_agent(self._reason or "Keep system awake")
        except Exception as exc:
            self._errors["powerdevil_policy"] = str(exc)
            LOGGER.error("PowerDevil re-inhibit failed: %s", exc)
        try:
            self.kde_config.apply_overrides()
            self._kde_overridden = True
        except Exception as exc:
            self._errors["kde_config_override"] = str(exc)
            LOGGER.error("KDE config re-apply failed: %s", exc)

    def deactivate(self) -> None:
        """Release all inhibitors and restore original KDE configuration."""
        self._release_policy_agent()
        self._release_screensaver()
        self._release_logind()

        if self._kde_overridden or self.kde_config.has_backup():
            try:
                self.kde_config.restore_overrides()
            except Exception as exc:
                self._errors["kde_config_restore"] = str(exc)
                LOGGER.error("Failed restoring KDE config: %s", exc)
            else:
                self._kde_overridden = False

        self.active = False
        self._reason = ""

    def layer_status(self) -> dict[str, Any]:
        """Return per-layer status flags and any recorded errors."""
        return {
            "logind": self._logind_fd is not None,
            "powerdevil_policy": self._policy_cookie is not None,
            "screensaver": self._screensaver_cookie is not None,
            "kde_config_override": self._kde_overridden or self.kde_config.has_backup(),
            "errors": dict(self._errors),
        }
