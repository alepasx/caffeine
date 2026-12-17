"""Manual operation must not wake periodically to scan workloads."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from caffeine.daemon import CaffeineDaemon


class DaemonTimerTests(unittest.TestCase):
    def make_daemon(self):
        daemon = object.__new__(CaffeineDaemon)
        daemon.config = SimpleNamespace(auto_mode=False)
        daemon.controller = SimpleNamespace(manual_expires_at=None, view_state=Mock())
        daemon.tray = Mock()
        daemon._tick_source_id = 0
        return daemon

    @patch('gi.repository.GLib.timeout_add_seconds')
    def test_manual_without_expiry_has_no_periodic_timer(self, add_timer):
        daemon = self.make_daemon()
        daemon._refresh_tray()
        add_timer.assert_not_called()
        self.assertEqual(daemon._tick_source_id, 0)

    @patch('gi.repository.GLib.source_remove')
    @patch('gi.repository.GLib.timeout_add_seconds', return_value=123)
    def test_timed_session_starts_timer_and_expiry_removes_it(self, add_timer, remove_timer):
        daemon = self.make_daemon()
        daemon.controller.manual_expires_at = 100
        daemon._refresh_tray()
        add_timer.assert_called_once()
        self.assertEqual(daemon._tick_source_id, 123)
        daemon.controller.manual_expires_at = None
        daemon._refresh_tray()
        remove_timer.assert_called_once_with(123)
        self.assertEqual(daemon._tick_source_id, 0)
