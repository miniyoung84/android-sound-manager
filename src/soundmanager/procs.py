"""Run helper programs (ffmpeg, ffprobe, Gradle) so they can always be stopped.

`run()` waits for a program with a time limit and watches the current task's cancel flag. On a
timeout, a cancel, or when the app closes (`kill_all()`), the program is stopped together with
everything it started (Gradle's Java, for example), so nothing keeps running in the background.
adb is deliberately not run through here: a phone step is never cut off half-way.

Background tasks check `check_cancelled()` between their steps; the task runner sets the flag
(see `cancel_scope`) when the user stops the work or closes the window.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import threading
import time
from collections.abc import Iterator

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_POLL_S = 0.1
_local = threading.local()
_active: set[subprocess.Popen] = set()
_active_lock = threading.Lock()


class Cancelled(Exception):
    """The work was stopped on purpose (cancel button or closing the app)."""

    def __init__(self, text: str = "Stopped."):
        super().__init__(text)


# --------------------------------------------------------------------------- cancel flags


def _events() -> list[threading.Event]:
    if not hasattr(_local, "events"):
        _local.events = []
    return _local.events


@contextlib.contextmanager
def cancel_scope(event: threading.Event | None) -> Iterator[None]:
    """While inside, `cancelled()` on this thread also reports *event* (scopes nest)."""
    if event is None:
        yield
        return
    events = _events()
    events.append(event)
    try:
        yield
    finally:
        events.remove(event)


def cancelled() -> bool:
    return any(e.is_set() for e in _events())


def check_cancelled() -> None:
    """Raise Cancelled if the current task was asked to stop. Call it between steps."""
    if cancelled():
        raise Cancelled()


# --------------------------------------------------------------------------- processes


def _taskkill() -> str:
    """Windows' own taskkill.exe by its full path, so a program of that name in the current
    folder or elsewhere on PATH is never run instead."""
    root = os.environ.get("SYSTEMROOT", r"C:\Windows")
    return os.path.join(root, "System32", "taskkill.exe")


def kill_tree(proc: subprocess.Popen) -> None:
    """Stop *proc* and every process it started. Never raises."""
    if os.name == "nt":
        # taskkill /T also ends the children (gradlew.bat -> java.exe, the venv launcher -> python).
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                [_taskkill(), "/T", "/F", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                creationflags=_NO_WINDOW,
            )
    else:
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)  # started in its own session/group
    with contextlib.suppress(OSError):
        proc.kill()


def kill_all() -> None:
    """Stop every program started through `run()` that is still running (used on exit)."""
    with _active_lock:
        procs = list(_active)
    for proc in procs:
        kill_tree(proc)


def _finish_after_kill(proc: subprocess.Popen) -> tuple:
    """Collect what the stopped program wrote, without waiting forever on its pipes."""
    try:
        return proc.communicate(timeout=5)
    except (subprocess.TimeoutExpired, ValueError, OSError):
        # Something still holds the pipe open; give up on the output (the reader threads
        # subprocess uses are daemon threads, so they never keep the app alive).
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5)
        return None, None


def run(
    cmd: list[str],
    *,
    timeout: float,
    text: bool = False,
    cwd=None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    """Run *cmd* (no shell), capturing its output. Raises subprocess.TimeoutExpired after
    *timeout* seconds, or Cancelled when the current task is cancelled; either way the program
    and its children are stopped first."""
    kwargs = {"encoding": "utf-8", "errors": "replace"} if text else {}
    if os.name == "nt":
        kwargs["creationflags"] = _NO_WINDOW
    else:
        kwargs["start_new_session"] = True  # its own process group, so killpg gets its children
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=text,
        **kwargs,
    )
    with _active_lock:
        _active.add(proc)
    deadline = time.monotonic() + timeout
    try:
        while True:
            remaining = deadline - time.monotonic()
            try:
                out, err = proc.communicate(timeout=max(0.01, min(_POLL_S, remaining)))
                break
            except subprocess.TimeoutExpired:
                if cancelled():
                    kill_tree(proc)
                    _finish_after_kill(proc)
                    raise Cancelled() from None
                if time.monotonic() >= deadline:
                    kill_tree(proc)
                    out, err = _finish_after_kill(proc)
                    raise subprocess.TimeoutExpired(cmd, timeout, out, err) from None
    except BaseException:
        if proc.poll() is None:
            kill_tree(proc)
        raise
    finally:
        with _active_lock:
            _active.discard(proc)
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
