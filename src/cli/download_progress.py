"""Adapt callbacks once and ignore queued updates after the transfer ends."""
from __future__ import annotations

import asyncio
import inspect
from typing import Callable

from src.shared.download_progress import progress_counts
from src.shared.download_progress import progress_percentage as progress_percentage

ProgressCallback = Callable[..., None]


class DownloadProgress:
    def __init__(self, callback: ProgressCallback | None):
        self.callback = callback
        self.loop = asyncio.get_running_loop()
        self.closed = False
        self.last = -1
        self.arity = 1
        if callback:
            try:
                params = inspect.signature(callback).parameters.values()
                self.arity = sum(p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in params)
            except (ValueError, TypeError):
                pass

    def for_unit(self, unit):
        def report(position, total):
            if self.closed or not self.callback:
                return
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is self.loop:
                self.update(position, total, unit)
            else:
                self.loop.call_soon_threadsafe(self.update, position, total, unit)
        return report

    def update(self, position, total, unit="items"):
        if self.closed or not self.callback:
            return
        if self.arity >= 2:
            position, total = progress_counts(position, total)
            if total and position >= total:
                return  # Only validated output gets a completion notification.
            if self.arity >= 3:
                self.callback(position, total, unit)
            else:
                self.callback(position, total)
        else:
            percentage = progress_percentage(position, total)
            if percentage is None:
                if self.last == -1:
                    self.callback(None)
                    self.last = 0
            elif self.last < percentage < 100:
                self.last = percentage
                self.callback(percentage)

    def finish(self):
        self.closed = True
        if not self.callback:
            return
        if self.arity >= 3:
            self.callback(100, 100, "percent")
        elif self.arity == 2:
            self.callback(100, 100)
        else:
            self.callback(100)
