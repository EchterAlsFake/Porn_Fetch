"""Compatibility with the context-aware futures shipped in PySide6 6.12.1."""
import asyncio
import contextvars
import unittest

from scripts import patch_qtasyncio as patcher

QT_FUTURE = """\
import contextvars
from typing import Callable

class QAsyncioFuture:
    def _schedule_callbacks(self):
        for cb, context in self._callbacks:
            self._loop.call_soon(cb, self, context=context)

    def add_done_callback(self, cb: Callable, *,
                          context: contextvars.Context | None = None) -> None:
        if context is None:
            context = contextvars.copy_context()
        if self.done():
            self._loop.call_soon(cb, self, context=context)
        else:
            self._callbacks.append((cb, context))

    def remove_done_callback(self, cb: Callable) -> int:
        original_len = len(self._callbacks)
        self._callbacks = [(_cb, _context) for _cb, _context in self._callbacks if _cb != cb]
        return original_len - len(self._callbacks)
"""


class QtFutureTests(unittest.IsolatedAsyncioTestCase):
    async def test_dispatch_once_in_registered_context_and_release_callbacks(self):
        source, changes = patcher.patch_futures_source(QT_FUTURE, force=False)
        self.assertTrue(changes)
        self.assertEqual(patcher.patch_futures_source(source, force=False), (source, ()))
        namespace = {}
        exec(source, namespace)
        future = namespace["QAsyncioFuture"]()
        future._loop = asyncio.get_running_loop()
        future._callbacks = []
        future.done = lambda: False
        value = contextvars.ContextVar("value", default="empty")
        observed = []
        value.set("registered")
        future.add_done_callback(lambda _: observed.append(value.get()))
        future.add_done_callback(lambda _: observed.append(value.get()), context=contextvars.Context())
        future.add_done_callback(self.fail)
        self.assertEqual(future.remove_done_callback(self.fail), 1)
        value.set("dispatch")
        future._schedule_callbacks()
        self.assertEqual(future._callbacks, [])
        future._schedule_callbacks()
        await asyncio.sleep(0)
        self.assertEqual(observed, ["registered", "empty"])

    def test_refuse_unfamiliar_tuple_implementation(self):
        for marker in ("for cb, context in self._callbacks:", "original_len = len(self._callbacks)"):
            source = QT_FUTURE.replace(marker, "self.extra_operation()\n        " + marker)
            with self.subTest(marker=marker), self.assertRaises(patcher.PatchError):
                patcher.patch_futures_source(source, force=False)
