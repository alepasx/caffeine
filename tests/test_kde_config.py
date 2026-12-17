"""Unit tests for KDE config backup, overrides, idempotency, and restoration."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from caffeine.kde_config import MANAGED_KEYS, KdeConfigManager


class FakeKConfigStore:
    """In-memory fake for kreadconfig6 / kwriteconfig6 CLI calls."""

    def __init__(self, initial: dict[tuple[str, tuple[str, ...], str], str]) -> None:
        self.data = dict(initial)
        self.calls: list[list[str]] = []

    def run(self, cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        tool = cmd[0]
        file_name = ""
        groups: list[str] = []
        key = ""
        default_val = ""
        delete = False
        positional: list[str] = []

        i = 1
        while i < len(cmd):
            arg = cmd[i]
            if arg == "--file":
                file_name = cmd[i + 1]
                i += 2
            elif arg == "--group":
                groups.append(cmd[i + 1])
                i += 2
            elif arg == "--key":
                key = cmd[i + 1]
                i += 2
            elif arg == "--default":
                default_val = cmd[i + 1]
                i += 2
            elif arg == "--type":
                i += 2
            elif arg == "--delete":
                delete = True
                i += 1
            else:
                positional.append(arg)
                i += 1

        coord = (file_name, tuple(groups), key)
        if tool == "kreadconfig6":
            out = self.data.get(coord, default_val)
            return subprocess.CompletedProcess(cmd, 0, stdout=out + "\n", stderr="")

        if tool == "kwriteconfig6":
            if delete:
                self.data.pop(coord, None)
            else:
                assert len(positional) == 1
                self.data[coord] = positional[0]
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        raise AssertionError(f"Unexpected tool call: {cmd}")


class KdeConfigManagerTests(unittest.TestCase):
    """Tests backup creation, idempotent overrides, and exact restoration."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.backup_path = Path(self.tmpdir.name) / "state" / "config_backup.json"
        self.initial = {
            ("powerdevilrc", ("AC", "SuspendAndShutdown"), "LidAction"): "0",
        }
        self.store = FakeKConfigStore(self.initial)
        self.reloads = 0

        def reloader() -> None:
            self.reloads += 1

        self.mgr = KdeConfigManager(
            backup_path=self.backup_path,
            runner=self.store.run,
            dbus_reloader=reloader,
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_apply_creates_backup_and_overrides_all_keys(self) -> None:
        self.assertFalse(self.mgr.has_backup())
        self.mgr.apply_overrides()

        self.assertTrue(self.mgr.has_backup())
        self.assertEqual(self.reloads, 1)
        for spec in MANAGED_KEYS:
            self.assertEqual(
                self.store.data[(spec.file, spec.groups, spec.key)],
                spec.override_value,
            )

        backup = json.loads(self.backup_path.read_text(encoding="utf-8"))
        entries = {(e["file"], tuple(e["groups"]), e["key"]): e["original_value"] for e in backup["entries"]}
        self.assertEqual(entries[("powerdevilrc", ("AC", "SuspendAndShutdown"), "LidAction")], "0")
        self.assertIsNone(entries[("powerdevilrc", ("Battery", "SuspendAndShutdown"), "LidAction")])
        self.assertIsNone(entries[("kscreenlockerrc", ("Daemon",), "Autolock")])

    def test_second_apply_does_not_overwrite_original_backup(self) -> None:
        self.mgr.apply_overrides()
        first_backup_text = self.backup_path.read_text(encoding="utf-8")

        self.mgr.apply_overrides()
        self.assertEqual(self.backup_path.read_text(encoding="utf-8"), first_backup_text)

    def test_restore_deletes_previously_unset_keys_and_restores_explicit_values(self) -> None:
        self.mgr.apply_overrides()
        restored = self.mgr.restore_overrides()

        self.assertTrue(restored)
        self.assertFalse(self.mgr.has_backup())
        self.assertEqual(self.reloads, 2)
        self.assertEqual(self.store.data, self.initial)

    def test_restore_returns_false_without_backup(self) -> None:
        self.assertFalse(self.mgr.restore_overrides())
        self.assertEqual(self.reloads, 0)

    def test_crash_recovery_from_existing_backup_file(self) -> None:
        self.mgr.apply_overrides()
        fresh_mgr = KdeConfigManager(
            backup_path=self.backup_path,
            runner=self.store.run,
            dbus_reloader=lambda: None,
        )
        self.assertTrue(fresh_mgr.has_backup())
        self.assertTrue(fresh_mgr.restore_overrides())
        self.assertFalse(fresh_mgr.has_backup())
        self.assertEqual(self.store.data, self.initial)


if __name__ == "__main__":
    unittest.main()
