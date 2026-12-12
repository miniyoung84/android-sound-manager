"""Helper programs are stopped with everything they started: on a timeout, a cancel, or exit."""

import os
import subprocess
import sys
import threading
import time

import pytest

from soundmanager import procs

# A harmless long-lived program that writes its own process id, so the test can check it's gone.
SLEEPER = "import os, sys, time\nopen(sys.argv[1], 'w').write(str(os.getpid()))\ntime.sleep(60)\n"


def alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
        ).stdout
        return str(pid) in out.split()
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A killed child of ours may linger as a zombie until reaped; that isn't running.
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split()[2] != "Z"
    except OSError:
        return True


def wait_for_pid(pid_file, timeout=10.0) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pid_file.exists() and pid_file.read_text().strip():
            return int(pid_file.read_text())
        time.sleep(0.05)
    raise AssertionError("the child program never started")


def gone(pid: int, timeout=5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not alive(pid):
            return True
        time.sleep(0.1)
    return False


@pytest.fixture
def sleeper(tmp_path):
    script = tmp_path / "sleeper.py"
    script.write_text(SLEEPER)
    return script, tmp_path / "pid.txt"


@pytest.mark.skipif(os.name != "nt", reason="batch files are Windows-only")
def test_timeout_kills_a_batch_file_and_the_program_it_started(sleeper, tmp_path):
    script, pid_file = sleeper
    bat = tmp_path / "long.bat"
    # Like gradlew.bat: cmd.exe runs a program and waits for it, holding the output pipes.
    bat.write_text(f'@echo off\r\n"{sys.executable}" "{script}" "{pid_file}"\r\n')
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        procs.run([str(bat)], timeout=2, text=True)
    assert time.monotonic() - started < 6  # didn't wait for the child to end by itself
    assert gone(wait_for_pid(pid_file))


def test_cancel_stops_the_program_at_once(sleeper):
    script, pid_file = sleeper
    cancel = threading.Event()
    outcome = []

    def work():
        with procs.cancel_scope(cancel):
            try:
                procs.run([sys.executable, str(script), str(pid_file)], timeout=60)
            except procs.Cancelled:
                outcome.append("cancelled")

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    pid = wait_for_pid(pid_file)
    cancel.set()
    thread.join(10)
    assert outcome == ["cancelled"]
    assert gone(pid)


def test_kill_all_stops_running_programs(sleeper):
    script, pid_file = sleeper
    errors = []

    def work():
        try:
            procs.run([sys.executable, str(script), str(pid_file)], timeout=60)
        except Exception as exc:  # noqa: BLE001 - recorded for the assertion below
            errors.append(exc)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    pid = wait_for_pid(pid_file)
    procs.kill_all()
    thread.join(10)
    assert not thread.is_alive() and gone(pid)


def test_run_returns_output_and_exit_code():
    proc = procs.run(
        [sys.executable, "-c", "print('hi'); raise SystemExit(3)"], timeout=30, text=True
    )
    assert proc.returncode == 3 and proc.stdout.strip() == "hi"


def test_check_cancelled_only_inside_a_cancelled_scope():
    procs.check_cancelled()  # no scope: never cancelled
    event = threading.Event()
    with procs.cancel_scope(event):
        procs.check_cancelled()
        event.set()
        with pytest.raises(procs.Cancelled):
            procs.check_cancelled()
    procs.check_cancelled()  # the scope ended


def test_kill_tree_runs_windows_own_taskkill(monkeypatch):
    """Never a bare "taskkill", which Windows could find in the current folder first."""
    calls = []
    monkeypatch.setattr(procs.os, "name", "nt")
    monkeypatch.setenv("SYSTEMROOT", r"D:\WinRoot")
    monkeypatch.setattr(procs.subprocess, "run", lambda cmd, **kw: calls.append(cmd))

    class Proc:
        pid = 1234

        def kill(self):
            pass

    procs.kill_tree(Proc())
    assert calls == [
        [os.path.join(r"D:\WinRoot", "System32", "taskkill.exe"), "/T", "/F", "/PID", "1234"]
    ]
