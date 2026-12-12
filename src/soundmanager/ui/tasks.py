"""Run blocking work (adb, ffmpeg) off the UI thread and deliver results back on it."""

from __future__ import annotations

import contextlib
import itertools
import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QObject, Signal

from .. import procs

log = logging.getLogger(__name__)

OnDone = Callable[[Any], None]
OnError = Callable[[BaseException], None]


@dataclass(eq=False)
class _Task:
    id: int
    fn: Callable[[], Any]
    on_done: OnDone | None
    on_error: OnError | None
    label: str | None
    on_start: Callable[[], None] | None


class TaskRunner(QObject):
    """Runs submitted callables one at a time on a background thread.

    Callbacks always run on the UI thread (the signal is queued across threads), so they may
    touch widgets. Running one job at a time keeps phone operations in a predictable order.

    A task's *label* ("the restore") names it for the user: in "Waiting for the restore…", and
    when closing the window ("The restore is still running. Stop it and close?"). Tasks without
    one are routine reads that can simply be dropped on close.

    `cancel()` stops the runner: queued tasks never start, the running one sees
    `procs.check_cancelled()` raise at its next step (and any ffmpeg/Gradle it runs is killed),
    and no more callbacks are delivered. The worker is a daemon thread, so it never keeps the
    app's process alive after the window has closed.

    The worker thread never holds the last reference to a task, its result or its error (they
    are handed over through `_tasks`), so callbacks that reference widgets are always released
    on the UI thread: Qt objects must not be destroyed on another thread.
    """

    busy_changed = Signal(bool)
    _started = Signal(object)  # task id
    _finished = Signal(object)  # task id; the outcome is in _tasks

    def __init__(self, on_error: OnError, parent: QObject | None = None, name: str = "worker"):
        super().__init__(parent)
        self.name = name
        self._default_on_error = on_error
        self._cond = threading.Condition()
        self._queue: deque[_Task] = deque()
        self._current: _Task | None = None
        # id -> (task, result, error) from submit until delivered on the UI thread.
        self._tasks: dict[int, tuple[_Task, Any, BaseException | None]] = {}
        self._ids = itertools.count(1)
        self._thread: threading.Thread | None = None
        self._stop = False
        self._cancel = threading.Event()
        self._pending = 0  # submitted but not delivered yet (UI thread only)
        self._closed = False
        self._finished.connect(self._deliver)
        self._started.connect(self._on_started)

    @property
    def busy(self) -> bool:
        return self._pending > 0

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def submit(
        self,
        fn: Callable[[], Any],
        on_done: OnDone | None = None,
        on_error: OnError | None = None,
        *,
        label: str | None = None,
        on_start: Callable[[], None] | None = None,
    ) -> None:
        """Queue *fn*. *on_start* runs (on the UI thread) when it actually starts."""
        if self._closed or self._cancel.is_set():
            return
        self._pending += 1
        if self._pending == 1:
            self.busy_changed.emit(True)
        with self._cond:
            task = _Task(next(self._ids), fn, on_done, on_error, label, on_start)
            self._tasks[task.id] = (task, None, None)
            self._queue.append(task)
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._work, name=f"{self.name}-worker", daemon=True
                )
                self._thread.start()
            self._cond.notify()

    # ------------------------------------------------------------------ what's running

    def running_label(self) -> str | None:
        """Label of the task running right now (None if none, or it has no label)."""
        with self._cond:
            return self._current.label if self._current is not None else None

    def first_label(self) -> str | None:
        """Label of the first labelled task running or waiting, if any."""
        with self._cond:
            tasks = ([self._current] if self._current else []) + list(self._queue)
        return next((t.label for t in tasks if t.label), None)

    def waiting_text(self) -> str | None:
        """'Waiting for <task>…' if something is already running (a new task would wait)."""
        if not self.busy:
            return None
        with self._cond:
            current = self._current or (self._queue[0] if self._queue else None)
        label = current.label if current is not None else None
        return f"Waiting for {label or 'another task'} to finish…"

    # ------------------------------------------------------------------ worker thread

    def _work(self) -> None:
        while True:
            with self._cond:
                while not self._queue and not self._stop:
                    self._cond.wait()
                if not self._queue:
                    return
                task = self._queue.popleft()
                self._current = task
            task_id, result, error = task.id, None, None
            if self._cancel.is_set():
                error = procs.Cancelled()
            else:
                self._emit(self._started, task_id)
                try:
                    with procs.cancel_scope(self._cancel):
                        result = task.fn()
                except BaseException as exc:  # delivered to the UI thread, like a Future would
                    error = exc
            with self._cond:
                self._current = None
                if task_id in self._tasks:
                    self._tasks[task_id] = (task, result, error)
            task = result = error = None  # the UI thread drops the last references
            self._emit(self._finished, task_id)

    @staticmethod
    def _emit(signal, *args) -> None:
        with contextlib.suppress(RuntimeError):  # window already destroyed during shutdown
            signal.emit(*args)

    # ------------------------------------------------------------------ UI thread

    def _on_started(self, task_id: int) -> None:
        with self._cond:
            entry = self._tasks.get(task_id)
        if entry is not None and entry[0].on_start is not None and not self._cancel.is_set():
            entry[0].on_start()

    def _deliver(self, task_id: int) -> None:
        with self._cond:
            entry = self._tasks.pop(task_id, None)
        if entry is None:
            return
        task, result, error = entry
        self._pending -= 1
        if self._pending == 0:
            self.busy_changed.emit(False)
        if self._cancel.is_set():
            return  # stopped (the window is closing): nobody is waiting for results
        if error is not None:
            log.warning("Background task failed: %s", error)
            (task.on_error or self._default_on_error)(error)
        elif task.on_done is not None:
            task.on_done(result)

    def cancel(self) -> None:
        """Stop: drop queued tasks, ask the running one to stop after its current step."""
        self._cancel.set()

    def shutdown(self) -> None:
        """Cancel, and let the worker thread end once the running task returns."""
        self._closed = True
        self._cancel.set()
        with self._cond:
            self._stop = True
            self._cond.notify_all()

    def join(self, timeout: float | None = None) -> bool:
        """Wait for the worker thread to end (after shutdown). True if it has."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return thread is None or not thread.is_alive()
