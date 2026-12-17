"""Caffeine D-Bus daemon, state controller, notifications, and main loop."""

from __future__ import annotations

import json
import logging
import math
import signal
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from caffeine import APP_NAME, BUS_NAME, INTERFACE_NAME, OBJECT_PATH
from caffeine.config import AppConfig, load_config, save_config
from caffeine.detector import ActivityDetector
from caffeine.inhibitor import CaffeineInhibitor, read_lid_closed
from caffeine.kde_config import KdeConfigManager
from caffeine.tray import TrayIcon, TrayViewState

LOGGER = logging.getLogger(__name__)

DAEMON_XML = """
<node>
  <interface name="org.alepas.Caffeine">
    <method name="Toggle">
      <arg name="active" type="b" direction="out"/>
    </method>
    <method name="SetManual">
      <arg name="enabled" type="b" direction="in"/>
      <arg name="minutes" type="u" direction="in"/>
      <arg name="active" type="b" direction="out"/>
    </method>
    <method name="SetAutoMode">
      <arg name="enabled" type="b" direction="in"/>
      <arg name="autoMode" type="b" direction="out"/>
    </method>
    <method name="SetNotifications">
      <arg name="enabled" type="b" direction="in"/>
      <arg name="notifications" type="b" direction="out"/>
    </method>
    <method name="GetStatus">
      <arg name="statusJson" type="s" direction="out"/>
    </method>
    <method name="Quit"/>
  </interface>
</node>
"""


@dataclass(frozen=True)
class ControllerTransition:
    """Represents state changes produced by evaluating CaffeineController."""

    prev_active: bool
    active: bool
    prev_mode: str
    mode: str
    timer_expired: bool = False

    @property
    def activated(self) -> bool:
        return not self.prev_active and self.active

    @property
    def deactivated(self) -> bool:
        return self.prev_active and not self.active

    @property
    def mode_changed(self) -> bool:
        return self.prev_mode != self.mode


class CaffeineController:
    """Pure state machine coordinating manual mode, timed expiry, and auto mode."""

    def __init__(
        self,
        config: AppConfig,
        inhibitor: Any,
        detector: Any,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self.inhibitor = inhibitor
        self.detector = detector
        self.clock = clock

        self.manual = False
        self.manual_expires_at: Optional[float] = None
        self.activity_detected = False
        self.detected_sources: list[str] = []
        self.activity_last_seen_at: Optional[float] = None
        self.effective_active = False
        self.mode = "off"
        self.reason = ""

    def remaining_seconds(self) -> Optional[int]:
        """Return remaining seconds for a timed manual session, or None."""
        if not self.manual or self.manual_expires_at is None:
            return None
        return max(0, int(math.ceil(self.manual_expires_at - self.clock())))

    def set_manual(self, enabled: bool, minutes: int = 0) -> ControllerTransition:
        """Enable or disable manual Caffeine override, optionally with a timeout."""
        if enabled:
            self.manual = True
            self.manual_expires_at = (self.clock() + minutes * 60.0) if minutes > 0 else None
        else:
            self.manual = False
            self.manual_expires_at = None
        return self.evaluate(poll_activity=self.config.auto_mode and not enabled)

    def toggle(self) -> ControllerTransition:
        """Toggle manual Caffeine state."""
        return self.set_manual(not self.manual, 0)

    def set_auto_mode(self, enabled: bool) -> ControllerTransition:
        """Enable or disable automatic active-task detection."""
        self.config.auto_mode = bool(enabled)
        if not enabled:
            self.activity_detected = False
            self.detected_sources = []
            self.activity_last_seen_at = None
        return self.evaluate(poll_activity=bool(enabled))

    def evaluate(self, poll_activity: bool = True) -> ControllerTransition:
        """Recompute effective Caffeine state and engage/release inhibitors."""
        now = self.clock()
        prev_active = self.effective_active
        prev_mode = self.mode
        expired = False

        if self.manual and self.manual_expires_at is not None and now >= self.manual_expires_at:
            self.manual = False
            self.manual_expires_at = None
            expired = True

        auto_active = False
        if self.config.auto_mode:
            if poll_activity:
                sources = list(self.detector.detect())
                self.detected_sources = sources
                self.activity_detected = bool(sources)
                if self.activity_detected:
                    self.activity_last_seen_at = now
            if self.activity_detected:
                auto_active = True
            elif self.activity_last_seen_at is not None:
                auto_active = (now - self.activity_last_seen_at) < self.config.auto_grace_seconds
        else:
            self.activity_detected = False
            self.detected_sources = []
            self.activity_last_seen_at = None

        if self.manual:
            target_active = True
            target_mode = "manual"
            target_reason = "Manual Caffeine (timed)" if self.manual_expires_at is not None else "Manual Caffeine"
        elif auto_active:
            target_active = True
            target_mode = "auto"
            if self.detected_sources:
                target_reason = f"Active task: {', '.join(self.detected_sources)}"
            else:
                target_reason = "Active task cooldown"
        else:
            target_active = False
            target_mode = "off"
            target_reason = ""

        if target_active:
            needs_apply = (
                not self.inhibitor.active
                or target_mode != prev_mode
                or (target_mode == "auto" and target_reason != self.reason)
            )
            if needs_apply:
                self.inhibitor.activate(target_reason)
        else:
            if self.inhibitor.active:
                self.inhibitor.deactivate()

        self.effective_active = target_active
        self.mode = target_mode
        self.reason = target_reason

        return ControllerTransition(
            prev_active=prev_active,
            active=target_active,
            prev_mode=prev_mode,
            mode=target_mode,
            timer_expired=expired,
        )

    def view_state(self, lid_closed: Optional[bool] = None) -> TrayViewState:
        """Build presentation state for the KDE tray icon and menu."""
        return TrayViewState(
            active=self.effective_active,
            mode=self.mode,
            manual=self.manual,
            auto_mode=self.config.auto_mode,
            notifications=self.config.notifications,
            remaining_seconds=self.remaining_seconds(),
            detected_sources=tuple(self.detected_sources),
            lid_closed=lid_closed,
            reason=self.reason,
        )

    def status_dict(self, lid_closed: Optional[bool] = None) -> dict[str, Any]:
        """Return full status dictionary for CLI and D-Bus introspection."""
        return {
            "active": self.effective_active,
            "mode": self.mode,
            "manual": self.manual,
            "auto_mode": self.config.auto_mode,
            "notifications": self.config.notifications,
            "activity_detected": self.activity_detected,
            "detected_sources": list(self.detected_sources),
            "remaining_seconds": self.remaining_seconds(),
            "reason": self.reason,
            "lid_closed": lid_closed,
            "auto_grace_seconds": self.config.auto_grace_seconds,
            "watch_processes": list(self.config.watch_processes),
            "layers": self.inhibitor.layer_status(),
        }


class CaffeineDaemon:
    """Long-running user session daemon managing tray, D-Bus API, and inhibitors."""

    def __init__(self) -> None:
        from gi.repository import Gio, GLib

        self.config = load_config()
        self.kde_config = KdeConfigManager()
        self.inhibitor = CaffeineInhibitor(self.kde_config)
        self.detector = ActivityDetector(watch_processes=self.config.watch_processes)
        self.controller = CaffeineController(self.config, self.inhibitor, self.detector)

        self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self._loop = GLib.MainLoop()
        self._daemon_node = Gio.DBusNodeInfo.new_for_xml(DAEMON_XML)
        self._daemon_reg_id = 0
        self._bus_owner_id = 0
        self._powerdevil_watch_id = 0
        self._powerdevil_saw_initial = False
        self._tick_source_id = 0
        self._signal_ids: list[int] = []
        self._last_notify_id = 0
        self._shutting_down = False
        self._name_acquired = False

        self.tray = TrayIcon(
            connection=self._bus,
            on_toggle=self.handle_toggle,
            on_set_timed=self.handle_set_timed,
            on_toggle_auto_mode=self.handle_toggle_auto_mode,
            on_toggle_notifications=self.handle_toggle_notifications,
            on_quit=self.shutdown,
        )

    def run(self) -> int:
        """Start the daemon, recover stale overrides if any, and run GLib loop."""
        from gi.repository import Gio, GLib

        if self.kde_config.has_backup():
            LOGGER.info("Restoring stale KDE config overrides from previous session.")
            try:
                self.kde_config.restore_overrides()
            except Exception as exc:
                LOGGER.error("Crash recovery restore failed: %s", exc)

        self._daemon_reg_id = self._bus.register_object(
            OBJECT_PATH,
            self._daemon_node.interfaces[0],
            self._handle_dbus_method,
            None,
            None,
        )

        self._bus_owner_id = Gio.bus_own_name_on_connection(
            self._bus,
            BUS_NAME,
            Gio.BusNameOwnerFlags.NONE,
            self._on_name_acquired,
            self._on_name_lost,
        )

        self._powerdevil_watch_id = Gio.bus_watch_name_on_connection(
            self._bus,
            "org.kde.Solid.PowerManagement",
            Gio.BusNameWatcherFlags.NONE,
            self._on_powerdevil_appeared,
            None,
        )

        self.tray.start()
        if self.config.auto_mode:
            self.controller.evaluate(poll_activity=True)
        self._refresh_tray()

        for sig in (signal.SIGINT, signal.SIGTERM):
            self._signal_ids.append(GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._on_unix_signal))

        try:
            self._loop.run()
        finally:
            self._cleanup()
        return 0

    def _on_name_acquired(self, _conn: Any, _name: str) -> None:
        self._name_acquired = True

    def _on_name_lost(self, _conn: Any, _name: str) -> None:
        if not self._shutting_down:
            LOGGER.error("Lost or could not acquire D-Bus name %s; exiting.", BUS_NAME)
            self.shutdown()

    def _on_powerdevil_appeared(self, _conn: Any, _name: str, _owner: str) -> None:
        if not self._powerdevil_saw_initial:
            self._powerdevil_saw_initial = True
            return
        if self.controller.effective_active:
            LOGGER.info("PowerDevil restarted while Caffeine active; re-applying inhibitions.")
            self.inhibitor.reapply_powerdevil()

    def _on_unix_signal(self) -> bool:
        self.shutdown()
        return False

    def _on_tick(self) -> bool:
        if self._shutting_down:
            return False
        transition = self.controller.evaluate(poll_activity=self.config.auto_mode)
        self._handle_transition_notify(transition)
        self._refresh_tray()
        return bool(self._tick_source_id)

    def _refresh_tray(self) -> None:
        from gi.repository import GLib

        self.tray.update(self.controller.view_state(lid_closed=read_lid_closed()))
        needs_timer = self.config.auto_mode or self.controller.manual_expires_at is not None
        if needs_timer and not self._tick_source_id:
            self._tick_source_id = GLib.timeout_add_seconds(5, self._on_tick)
        elif not needs_timer and self._tick_source_id:
            GLib.source_remove(self._tick_source_id)
            self._tick_source_id = 0

    def _notify(self, summary: str, body: str, icon_name: str) -> None:
        if not self.config.notifications:
            return
        from gi.repository import Gio, GLib

        try:
            result = self._bus.call_sync(
                "org.freedesktop.Notifications",
                "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications",
                "Notify",
                GLib.Variant(
                    "(susssasa{sv}i)",
                    (
                        APP_NAME,
                        self._last_notify_id,
                        icon_name,
                        summary,
                        body,
                        [],
                        {"transient": GLib.Variant("b", True)},
                        3500,
                    ),
                ),
                GLib.VariantType("(u)"),
                Gio.DBusCallFlags.NONE,
                2000,
                None,
            )
            self._last_notify_id = int(result.unpack()[0])
        except Exception as exc:
            LOGGER.debug("Desktop notification failed: %s", exc)

    def _handle_transition_notify(self, transition: ControllerTransition) -> None:
        if transition.activated or transition.mode_changed:
            if transition.mode == "manual":
                rem = self.controller.remaining_seconds()
                detail = f"Active for {math.ceil(rem / 60)} min. " if rem is not None else ""
                self._notify(
                    "Caffeine Enabled",
                    f"{detail}Suspend, screen lock, and lid-close sleep are blocked.",
                    "caffeine-on",
                )
            elif transition.mode == "auto":
                sources = ", ".join(self.controller.detected_sources) or "active task"
                self._notify(
                    "Caffeine Auto-Enabled",
                    f"Detected {sources}. Keeping laptop awake even with lid closed.",
                    "caffeine-auto",
                )
            elif transition.deactivated:
                msg = (
                    "Caffeine timer ended. Normal power and lock rules restored."
                    if transition.timer_expired
                    else "Normal power, lid-close, and screen lock rules restored."
                )
                self._notify("Caffeine Disabled", msg, "caffeine-off")

    def handle_toggle(self) -> bool:
        """Toggle manual Caffeine mode and update tray + notifications."""
        transition = self.controller.toggle()
        self._handle_transition_notify(transition)
        self._refresh_tray()
        return self.controller.effective_active

    def handle_set_manual(self, enabled: bool, minutes: int = 0) -> bool:
        """Set manual Caffeine state (optionally timed) and refresh tray."""
        transition = self.controller.set_manual(enabled, minutes)
        self._handle_transition_notify(transition)
        self._refresh_tray()
        return self.controller.effective_active

    def handle_set_timed(self, minutes: int) -> None:
        """Activate manual Caffeine for `minutes` (0 = indefinite)."""
        self.handle_set_manual(True, minutes)

    def handle_toggle_auto_mode(self) -> bool:
        """Toggle automatic active-task detection and persist config."""
        return self.handle_set_auto_mode(not self.config.auto_mode)

    def handle_set_auto_mode(self, enabled: bool) -> bool:
        """Set auto mode, persist config, and evaluate immediately."""
        transition = self.controller.set_auto_mode(enabled)
        save_config(self.config)
        if not transition.activated and not transition.deactivated and not transition.mode_changed:
            if enabled:
                self._notify(
                    "Auto Mode Armed",
                    "Caffeine will engage automatically while watched tasks run.",
                    "caffeine-auto",
                )
            else:
                self._notify(
                    "Auto Mode Disarmed",
                    "Caffeine will only stay active when manually enabled.",
                    "caffeine-off",
                )
        else:
            self._handle_transition_notify(transition)
        self._refresh_tray()
        return self.config.auto_mode

    def handle_toggle_notifications(self) -> bool:
        """Toggle desktop notifications and persist config."""
        return self.handle_set_notifications(not self.config.notifications)

    def handle_set_notifications(self, enabled: bool) -> bool:
        """Set desktop notification preference and persist config."""
        self.config.notifications = bool(enabled)
        save_config(self.config)
        self._refresh_tray()
        return self.config.notifications

    def _handle_dbus_method(
        self,
        _conn: Any,
        _sender: str,
        _path: str,
        _iface: str,
        method: str,
        params: Any,
        invocation: Any,
    ) -> None:
        from gi.repository import GLib

        try:
            if method == "Toggle":
                active = self.handle_toggle()
                invocation.return_value(GLib.Variant("(b)", (active,)))
            elif method == "SetManual":
                enabled, minutes = params.unpack()
                active = self.handle_set_manual(bool(enabled), int(minutes))
                invocation.return_value(GLib.Variant("(b)", (active,)))
            elif method == "SetAutoMode":
                (enabled,) = params.unpack()
                auto_mode = self.handle_set_auto_mode(bool(enabled))
                invocation.return_value(GLib.Variant("(b)", (auto_mode,)))
            elif method == "SetNotifications":
                (enabled,) = params.unpack()
                notifs = self.handle_set_notifications(bool(enabled))
                invocation.return_value(GLib.Variant("(b)", (notifs,)))
            elif method == "GetStatus":
                payload = json.dumps(self.controller.status_dict(lid_closed=read_lid_closed()))
                invocation.return_value(GLib.Variant("(s)", (payload,)))
            elif method == "Quit":
                invocation.return_value(None)
                GLib.idle_add(self._idle_shutdown)
            else:
                invocation.return_dbus_error(
                    "org.freedesktop.DBus.Error.UnknownMethod",
                    f"Unknown method: {method}",
                )
        except Exception as exc:
            LOGGER.exception("D-Bus method %s failed", method)
            invocation.return_dbus_error("org.alepas.Caffeine.Error", str(exc))

    def _idle_shutdown(self) -> bool:
        self.shutdown()
        return False

    def shutdown(self) -> None:
        """Deactivate all inhibitions and stop the main loop cleanly."""
        if self._shutting_down:
            return
        self._shutting_down = True
        try:
            self.inhibitor.deactivate()
        finally:
            if self._loop.is_running():
                self._loop.quit()

    def _cleanup(self) -> None:
        from gi.repository import Gio, GLib

        for sid in self._signal_ids:
            GLib.source_remove(sid)
        self._signal_ids.clear()

        if self._tick_source_id:
            GLib.source_remove(self._tick_source_id)
            self._tick_source_id = 0

        if self._powerdevil_watch_id:
            Gio.bus_unwatch_name(self._powerdevil_watch_id)
            self._powerdevil_watch_id = 0

        self.tray.stop()

        if self._bus_owner_id:
            Gio.bus_unown_name(self._bus_owner_id)
            self._bus_owner_id = 0

        if self._daemon_reg_id:
            self._bus.unregister_object(self._daemon_reg_id)
            self._daemon_reg_id = 0

        if self.inhibitor.active or self.kde_config.has_backup():
            self.inhibitor.deactivate()
