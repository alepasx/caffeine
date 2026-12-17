"""Verify usable tray images independent of desktop icon theme lookup."""
import unittest
from pathlib import Path

from caffeine.tray import TrayIcon, TrayViewState


class TrayImageTests(unittest.TestCase):
    def test_all_states_export_distinct_argb_images(self):
        tray = object.__new__(TrayIcon)
        tray._icon_theme_path = str(Path(__file__).resolve().parents[1] / 'assets' / 'icons')
        tray._pixmap_cache = {}
        images = []
        for state in (TrayViewState(), TrayViewState(active=True, mode='manual'),
                      TrayViewState(active=True, mode='auto')):
            self.assertTrue(Path(tray._icon_path(state.icon_name)).is_file())
            pixmaps = tray._icon_pixmaps(state.icon_name)
            self.assertEqual([width for width, _, _ in pixmaps], [22, 32, 48, 64])
            for width, height, argb in pixmaps:
                self.assertEqual(len(argb), width * height * 4)
                self.assertGreater(sum(alpha > 0 for alpha in argb[::4]), width * height / 20)
                self.assertIn(0, argb[::4])
                self.assertGreater(max(argb[::4]), 180)
            self.assertIs(tray._icon_pixmaps(state.icon_name), pixmaps)
            images.append(pixmaps[0][2])
        self.assertEqual(len(set(images)), 3)

    def test_dbus_reuses_serialized_images(self):
        noop = lambda *args: None
        tray = TrayIcon(None, noop, noop, noop, noop, noop)
        for name in ("caffeine-off", "caffeine-on", "caffeine-auto"):
            tray._state = TrayViewState(active=name != "caffeine-off",
                                        mode="auto" if name == "caffeine-auto" else "manual")
            value = tray._handle_sni_get_property(None, None, None, None, "IconPixmap")
            self.assertIs(value, tray._pixmap_variants[name])
            self.assertEqual(value.n_children(), 4)
            self.assertEqual(tray._handle_sni_get_property(
                None, None, None, None, "IconName").unpack(), "")
