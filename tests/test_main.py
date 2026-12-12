"""App start-up: only one copy runs at a time."""

import subprocess
import sys

from soundmanager.__main__ import single_instance_lock


def test_a_second_copy_cannot_start(tmp_path):
    path = tmp_path / "data" / "app.lock"
    first = single_instance_lock(path)
    assert first is not None
    assert single_instance_lock(path) is None  # already open
    first.unlock()
    again = single_instance_lock(path)
    assert again is not None
    again.unlock()


def test_a_lock_left_by_a_crash_does_not_block(tmp_path):
    path = tmp_path / "app.lock"
    # A copy that takes the lock and then dies without releasing it.
    crash = (
        "import os, sys\n"
        "from PySide6.QtCore import QLockFile\n"
        "lock = QLockFile(sys.argv[1])\n"
        "assert lock.tryLock(0)\n"
        "os._exit(0)\n"
    )
    subprocess.run(
        [sys.executable, "-c", crash, str(path)], check=True, timeout=60, stdin=subprocess.DEVNULL
    )
    assert path.exists()
    lock = single_instance_lock(path)
    assert lock is not None
    lock.unlock()
