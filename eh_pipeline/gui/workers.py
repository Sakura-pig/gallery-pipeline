# -*- coding: utf-8 -*-
"""Qt worker helpers: run blocking core calls off the GUI thread."""
from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, Signal


class WorkerSignals(QObject):
    done = Signal(object)
    error = Signal(str)
    progress = Signal(str)


class Worker(QRunnable):
    def __init__(self, fn: Callable[..., Any], *args: Any, **kwargs: Any):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            result = self.fn(*self.args, **self.kwargs)
            try:
                self.signals.done.emit(result)
            except RuntimeError:
                # Window closed while the worker was still running.
                pass
        except Exception as exc:  # noqa: BLE001
            try:
                self.signals.error.emit(
                    f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
                )
            except RuntimeError:
                pass
