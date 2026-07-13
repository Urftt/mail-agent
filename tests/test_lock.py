from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path

from mail_agent.lock import ScanLock


class ScanLockTests(unittest.TestCase):
    def test_second_scan_is_rejected_until_first_releases(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scan.lock"
            with ScanLock(path):
                with self.assertRaisesRegex(RuntimeError, "already running"):
                    with ScanLock(path):
                        self.fail("second lock unexpectedly acquired")
            with ScanLock(path):
                self.assertEqual(path.read_text(encoding="utf-8").strip(), str(os.getpid()))

    def test_lock_file_is_owner_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scan.lock"
            with ScanLock(path):
                mode = stat.S_IMODE(path.stat().st_mode)

        self.assertEqual(mode, 0o600)


if __name__ == "__main__":
    unittest.main()
