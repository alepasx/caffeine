"""Unit tests for CaffeineController manual, timer, and auto-mode state machine."""

from __future__ import annotations

import unittest

from caffeine.config import AppConfig
from caffeine.daemon import CaffeineController


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeInhibitor:
    def __init__(self) -> None:
        self.active = False
        self.reasons: list[str] = []
        self.activate_calls = 0
        self.deactivate_calls = 0

    def activate(self, reason: str) -> None:
        self.active = True
        self.reasons.append(reason)
        self.activate_calls += 1

    def deactivate(self) -> None:
        self.active = False
        self.deactivate_calls += 1

    def layer_status(self) -> dict[str, object]:
        return {
            "logind": self.active,
            "powerdevil_policy": self.active,
            "screensaver": self.active,
            "kde_config_override": self.active,
            "errors": {},
        }


class FakeDetector:
    def __init__(self, sources: list[str] | None = None) -> None:
        self.sources = list(sources or [])

    def detect(self) -> list[str]:
        return list(self.sources)


class CaffeineControllerTests(unittest.TestCase):
    """Tests manual toggles, timed auto-expiry, and auto-mode grace cooldown."""

    def setUp(self) -> None:
        self.clock = FakeClock()
        self.config = AppConfig(auto_mode=False, notifications=True, auto_grace_seconds=60)
        self.inhibitor = FakeInhibitor()
        self.detector = FakeDetector()
        self.ctrl = CaffeineController(
            config=self.config,
            inhibitor=self.inhibitor,
            detector=self.detector,
            clock=self.clock,
        )

    def test_manual_toggle_activates_and_deactivates_cleanly(self) -> None:
        t1 = self.ctrl.toggle()
        self.assertTrue(t1.activated)
        self.assertTrue(self.ctrl.effective_active)
        self.assertEqual(self.ctrl.mode, "manual")
        self.assertTrue(self.inhibitor.active)

        t2 = self.ctrl.toggle()
        self.assertTrue(t2.deactivated)
        self.assertFalse(self.ctrl.effective_active)
        self.assertEqual(self.ctrl.mode, "off")
        self.assertFalse(self.inhibitor.active)

    def test_timed_manual_session_expires_after_duration(self) -> None:
        self.ctrl.set_manual(True, minutes=30)
        self.assertTrue(self.ctrl.effective_active)
        self.assertEqual(self.ctrl.remaining_seconds(), 1800)

        self.clock.advance(600)
        t_mid = self.ctrl.evaluate()
        self.assertFalse(t_mid.deactivated)
        self.assertTrue(self.ctrl.effective_active)
        self.assertEqual(self.ctrl.remaining_seconds(), 1200)

        self.clock.advance(1200)
        t_end = self.ctrl.evaluate()
        self.assertTrue(t_end.deactivated)
        self.assertTrue(t_end.timer_expired)
        self.assertFalse(self.ctrl.effective_active)
        self.assertFalse(self.inhibitor.active)

    def test_auto_mode_grace_cooldown_and_manual_override(self) -> None:
        self.detector.sources = ["T3 Code (Agent)"]
        t1 = self.ctrl.set_auto_mode(True)
        self.assertTrue(t1.activated)
        self.assertEqual(self.ctrl.mode, "auto")
        self.assertTrue(self.inhibitor.active)

        self.detector.sources = []
        self.clock.advance(30)
        t_grace = self.ctrl.evaluate()
        self.assertFalse(t_grace.deactivated)
        self.assertTrue(self.ctrl.effective_active)
        self.assertEqual(self.ctrl.mode, "auto")

        self.clock.advance(31)
        t_done = self.ctrl.evaluate()
        self.assertTrue(t_done.deactivated)
        self.assertFalse(self.ctrl.effective_active)
        self.assertFalse(self.inhibitor.active)

    def test_manual_takes_precedence_and_falls_back_to_auto_if_running(self) -> None:
        self.detector.sources = ["Codex"]
        self.ctrl.set_auto_mode(True)
        self.assertEqual(self.ctrl.mode, "auto")

        t_man = self.ctrl.set_manual(True, minutes=0)
        self.assertEqual(t_man.mode, "manual")
        self.assertTrue(self.inhibitor.active)

        t_back = self.ctrl.set_manual(False, minutes=0)
        self.assertEqual(t_back.mode, "auto")
        self.assertTrue(self.ctrl.effective_active)
        self.assertEqual(self.inhibitor.deactivate_calls, 0)

        t_off = self.ctrl.set_auto_mode(False)
        self.assertTrue(t_off.deactivated)
        self.assertFalse(self.inhibitor.active)


if __name__ == "__main__":
    unittest.main()
