"""Unit tests for active workload detection via logind inhibitors and /proc."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from caffeine.detector import ActivityDetector


def _write_proc_entry(proc_dir: Path, pid: int, args: list[str]) -> None:
    pdir = proc_dir / str(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    payload = b"\x00".join(arg.encode("utf-8") for arg in args) + b"\x00"
    (pdir / "cmdline").write_bytes(payload)


class ActivityDetectorTests(unittest.TestCase):
    """Tests T3 Code inhibitor detection, binary matching, and ignore rules."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.proc_dir = Path(self.tmpdir.name)
        self.uid = os.getuid()

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_detects_t3_code_agent_inhibitor_only(self) -> None:
        inhibitors = [
            ("sleep", "t3code", "Application cleanup before suspend", "delay", self.uid, 2836),
            ("sleep", "T3 Code", "Agents are working", "block", self.uid, 9999),
        ]
        detector = ActivityDetector(
            inhibitor_provider=lambda: inhibitors,
            proc_dir=self.proc_dir,
            uid=self.uid,
            self_pid=999999,
        )
        self.assertEqual(detector.detect(), ["T3 Code (Agent)"])

        detector_idle = ActivityDetector(
            inhibitor_provider=lambda: [inhibitors[0]],
            proc_dir=self.proc_dir,
            uid=self.uid,
            self_pid=999999,
        )
        self.assertEqual(detector_idle.detect(), [])

    def test_detects_active_binaries_and_ignores_idle_ollama_and_caffeine(self) -> None:
        _write_proc_entry(self.proc_dir, 101, ["/usr/bin/ollama", "serve"])
        _write_proc_entry(self.proc_dir, 102, ["/home/user/.local/bin/codex", "--full-auto"])
        _write_proc_entry(self.proc_dir, 103, ["/usr/local/bin/claude", "fix bug"])
        _write_proc_entry(self.proc_dir, 104, ["/usr/bin/grep", "codex"])
        _write_proc_entry(self.proc_dir, 105, ["/usr/bin/python3", "/home/user/.local/bin/caffeine", "daemon"])

        detector = ActivityDetector(
            inhibitor_provider=lambda: [],
            proc_dir=self.proc_dir,
            uid=self.uid,
            self_pid=999999,
        )
        self.assertEqual(detector.detect(), ["Claude Code", "Codex"])

        _write_proc_entry(self.proc_dir, 106, ["/usr/bin/ollama", "runner", "--model", "qwen"])
        self.assertEqual(detector.detect(), ["Claude Code", "Codex", "Ollama"])

    def test_ignores_self_pid_and_matches_watch_processes(self) -> None:
        _write_proc_entry(self.proc_dir, 555, ["/usr/bin/claude"])
        _write_proc_entry(self.proc_dir, 777, ["/usr/bin/python3", "my_custom_job.py"])

        detector = ActivityDetector(
            watch_processes=["my_custom_job"],
            inhibitor_provider=lambda: [],
            proc_dir=self.proc_dir,
            uid=self.uid,
            self_pid=555,
        )
        self.assertEqual(detector.detect(), ["Custom (my_custom_job)"])


if __name__ == "__main__":
    unittest.main()
