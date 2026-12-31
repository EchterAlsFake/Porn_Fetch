"""Line-oriented menus and cancellable input for limited terminals."""
from __future__ import annotations

import asyncio
import getpass
import os
import stat
import sys
import warnings
from contextlib import contextmanager

from questionary import Separator

from .prompt_choices import Selection, enabled, label
from .terminal import terminal_console

_RETRY = object()
_NO_SECRET_INPUT = "Hidden input is unavailable. Use an interactive terminal to enter this value."


@contextmanager
def _no_echo(fd: int):
    import termios

    try:
        original = termios.tcgetattr(fd)
        hidden = original.copy()
        hidden[3] &= ~(termios.ECHO | termios.ECHONL)
        termios.tcsetattr(fd, termios.TCSAFLUSH, hidden)
    except termios.error as error:
        raise getpass.GetPassWarning from error
    try:
        yield
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, original)
        print(flush=True)


async def _posix_line(fd: int, tty: bool) -> str:
    """Keep terminal line editing. Read pipes through one newline without read-ahead."""
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    data = bytearray()

    def ready():
        if future.done():
            return
        try:
            # Canonical TTY reads stop at a newline. A pipe may contain several answers.
            chunk = os.read(fd, 65536 if tty else 1)
        except BlockingIOError:
            return
        except OSError as error:
            future.set_exception(error)
            return
        if not chunk and not data:
            future.set_exception(EOFError())
            return
        data.extend(chunk)
        if tty or chunk in (b"\n", b""):
            future.set_result(None)

    loop.add_reader(fd, ready)
    try:
        await future
    finally:
        loop.remove_reader(fd)
    return data.decode(sys.stdin.encoding or "utf-8", errors=sys.stdin.errors or "strict").rstrip("\r\n")


async def _windows_console(secret: bool) -> str:
    import msvcrt

    chars = []
    while True:
        if not msvcrt.kbhit():
            await asyncio.sleep(0.02)
            continue
        key = msvcrt.getwch()
        if key in ("\x00", "\xe0"):
            msvcrt.getwch()  # extended key code
        elif key in ("\x03", "\x04", "\x1a", "\x1b"):
            print()
            raise EOFError
        elif key in ("\r", "\n"):
            print()
            return "".join(chars)
        elif key == "\b" and chars:
            chars.pop()
            if not secret:
                print("\b \b", end="", flush=True)
        elif key.isprintable():
            chars.append(key)
            if not secret:
                print(key, end="", flush=True)


async def _windows_pipe(fd: int) -> str:
    data = bytearray()
    blocking = os.get_blocking(fd)
    os.set_blocking(fd, False)
    try:
        while True:
            try:
                chunk = os.read(fd, 1)
            except BlockingIOError:
                await asyncio.sleep(0.02)
                continue
            if not chunk and not data:
                raise EOFError
            if chunk in (b"\n", b""):
                return data.decode(sys.stdin.encoding or "utf-8").rstrip("\r")
            data.extend(chunk)
    finally:
        os.set_blocking(fd, blocking)


async def _read_line(prompt: str, secret: bool) -> str:
    if sys.stdin is None:
        raise EOFError
    tty = sys.stdin.isatty()
    if secret and not tty:
        raise getpass.GetPassWarning
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError):
        if secret:
            raise getpass.GetPassWarning from None
        return input(prompt)  # in-memory streams
    if not tty and stat.S_ISREG(os.fstat(fd).st_mode):
        return input(prompt)
    if os.name == "nt":
        print(prompt, end="", flush=True)
        return await _windows_console(secret) if tty else await _windows_pipe(fd)
    if secret:
        with _no_echo(fd):
            print(prompt, end="", flush=True)
            return await _posix_line(fd, tty)
    print(prompt, end="", flush=True)
    try:
        return await _posix_line(fd, tty)
    except PermissionError:  # /dev/null cannot be registered with epoll.
        return input()


class PlainPrompt:
    """Use the same parsing and validation for synchronous and async callers."""

    def __init__(self, kind: str, message: str, choices=(), **kwargs):
        self.kind, self.message, self.kwargs = kind, message, kwargs
        self.state = Selection(choices, kwargs.get("default"))
        self.console = terminal_console()

    def _print(self, message):
        self.console.print(message, markup=False, highlight=False)

    def _prompt(self):
        default = self.kwargs.get("default", "")
        if self.kind == "confirm":
            return "[Y/n/b] " if self.kwargs.get("default", True) else "[y/N/b] "
        if self.kind == "password":
            return "> "
        if self.kind == "text":
            return f"[{default}] (/clear to empty) " if default else "> "

        self.options = []
        for choice in self.state.visible:
            if isinstance(choice, Separator):
                self._print(label(choice))
                continue
            self.options.append(choice)
            title = label(choice)
            suffix = f" (unavailable: {choice.disabled})" if choice.disabled else ""
            if choice.value == self.kwargs.get("default") and enabled(choice):
                suffix += " [default]"
            if self.kind == "checkbox":
                title = ("[x] " if choice in self.state.checked else "[ ] ") + title
            self._print(f"  {len(self.options)}. {title}{suffix}")
            if choice.description:
                self._print(f"     {choice.description}")
        if not self.state.current:
            return "No matches. / to reset, /text to search, b to go back: "
        if self.kind == "checkbox":
            hidden = len(self.state.checked.difference(self.options))
            if hidden:
                self._print(f"{hidden} checked outside this filter. Use / to review all.")
            return "Numbers separated by commas, Enter to keep checks, /text to filter, b to go back: "
        return "Number, /text to filter, b to go back: "

    def _menu_answer(self, raw):
        if raw.startswith("/"):
            self.state.filter(raw[1:])
            return _RETRY
        if not self.state.current:
            return _RETRY
        if not raw:
            if self.kind == "checkbox":
                return self.state.values()
            for choice in self.options:
                if enabled(choice) and choice.value == self.kwargs.get("default"):
                    return choice.value
        try:
            numbers = list(dict.fromkeys(int(n) for n in raw.split(",")))
            if any(i < 1 or i > len(self.options) for i in numbers):
                raise ValueError
            selected = [self.options[i - 1] for i in numbers]
            if any(not enabled(c) for c in selected) or (self.kind == "select" and len(selected) != 1):
                raise ValueError
        except ValueError:
            self._print("Choose an available number from the list.")
            return _RETRY
        if self.kind == "select":
            return selected[0].value
        self.state.checked.difference_update(self.options)
        self.state.checked.update(selected)
        return self.state.values()

    def _answer(self, raw: str):
        if raw in ("\x03", "\x04", "\x1b"):
            return None
        if self.kind in {"select", "checkbox", "confirm"}:
            answer = raw.strip()
            if answer.lower() == "b":
                return None
            if self.kind != "confirm":
                return self._menu_answer(answer)
            if not answer:
                return self.kwargs.get("default", True)
            if answer.lower() in {"y", "yes", "n", "no"}:
                return answer.lower() in {"y", "yes"}
            self._print("Enter y, n, or b.")
            return _RETRY
        value = raw
        if self.kind == "text":
            value = "" if raw == "/clear" else raw or self.kwargs.get("default", "")
        validator = self.kwargs.get("validate")
        if callable(validator) and (result := validator(value)) is not True:
            self._print(str(result or "Enter a valid value."))
            return _RETRY
        return value

    async def ask_async(self):
        self._print(self.message)
        try:
            while True:
                raw = await _read_line(self._prompt(), self.kind == "password")
                if (answer := self._answer(raw)) is not _RETRY:
                    return answer
        except (EOFError, KeyboardInterrupt):
            return None
        except getpass.GetPassWarning:
            self._print(_NO_SECRET_INPUT)
            return None

    def ask(self):
        self._print(self.message)
        try:
            while True:
                if self.kind == "password":
                    with warnings.catch_warnings():
                        warnings.simplefilter("error", getpass.GetPassWarning)
                        raw = getpass.getpass(self._prompt())
                else:
                    raw = input(self._prompt())
                if (answer := self._answer(raw)) is not _RETRY:
                    return answer
        except (EOFError, KeyboardInterrupt):
            return None
        except getpass.GetPassWarning:
            self._print(_NO_SECRET_INPUT)
            return None
