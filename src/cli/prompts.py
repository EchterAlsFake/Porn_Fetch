"""One keyboard contract for interactive prompts, with a line-oriented fallback."""
from __future__ import annotations

import os

import questionary
from prompt_toolkit import Application
from prompt_toolkit.key_binding import KeyBindings, merge_key_bindings
from prompt_toolkit.layout import Dimension, HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.output import ColorDepth
from rich import get_console
from rich.text import Text

from .plain_prompts import PlainPrompt
from .prompt_choices import Selection, enabled, label
from .terminal import WIZARD_STYLE, plain_mode

Choice = questionary.Choice
Separator = questionary.Separator


class _Question(questionary.Question):
    """Treat a closed input stream like Back, leaving task cancellation intact."""

    def ask(self, patch_stdout=False, kbi_msg=""):
        try:
            return self.unsafe_ask(patch_stdout)
        except (EOFError, KeyboardInterrupt):
            return None

    async def ask_async(self, patch_stdout=False, kbi_msg=""):
        try:
            return await self.unsafe_ask_async(patch_stdout)
        except (EOFError, KeyboardInterrupt):
            return None


def _navigation(back=None) -> KeyBindings:
    bindings = KeyBindings()

    @bindings.add("c-c", eager=True)
    @bindings.add("c-d", eager=True)
    @bindings.add("c-q", eager=True)
    def cancel(event):
        event.app.exit(result=None)

    bindings.add("escape", eager=True)(back or cancel)
    return bindings


def _prompt(kind: str, message: str, **kwargs):
    if plain_mode():
        return PlainPrompt(kind, message, **kwargs)
    kwargs.setdefault("style", WIZARD_STYLE)
    if "NO_COLOR" in os.environ:
        kwargs["color_depth"] = ColorDepth.DEPTH_1_BIT
    if kind in {"select", "checkbox"}:
        return _menu(message, multiple=kind == "checkbox", **kwargs)
    kwargs.setdefault("qmark", "")
    application = getattr(questionary, kind)(message, **kwargs).application
    application.key_bindings = merge_key_bindings([application.key_bindings, _navigation()])
    return _Question(application)


def _menu(message, choices, *, multiple, searchable=False, default=None, **kwargs):
    state = Selection(choices, default)
    detail_offset = None

    def title():
        width = app.output.get_size().columns
        if detail_offset is not None:
            hint = "Up/Down scroll | F1 or Esc back"
        else:
            action = "Space toggles" if multiple else "Type to filter" if searchable else "Arrows move"
            hint = f"{action} | Enter confirms | Esc goes back | F1 details"
            if len(hint) > width:
                hint = f"{action}  Enter  Esc  F1"
        return [("class:question", message + "\n"), ("class:instruction", hint)]

    def wrap_text(text: str) -> list[str]:
        width = max(1, app.output.get_size().columns - 1)
        return [line.plain.rstrip() for line in Text(text).wrap(get_console(), width)]

    def help_lines():
        choice = state.current
        if not choice:
            return []
        text = label(choice)
        if choice.description:
            text += "\n" + choice.description
        return wrap_text(text)

    def rows():
        if detail_offset is not None:
            lines = help_lines()
            start = min(detail_offset, max(0, len(lines) - menu_height()))
            return [("class:text", "\n".join(lines[start:start + menu_height()]))]
        if not state.visible:
            return [("class:instruction", "No matches. Ctrl+U clears.")]
        result = []
        for index, choice in enumerate(state.visible):
            current = index == state.index
            if current:
                result.append(("[SetCursorPosition]", ""))
            style = "class:separator" if isinstance(choice, Separator) else (
                "class:disabled" if choice.disabled else "class:highlighted" if current else "class:text"
            )
            prefix = "> " if current else "  "
            if multiple and not isinstance(choice, Separator):
                prefix += "[x] " if choice in state.checked else "[ ] "
            suffix = f" ({choice.disabled})" if choice.disabled and not isinstance(choice, Separator) else ""
            result.append((style, prefix + label(choice) + suffix + "\n"))
        result[-1] = (result[-1][0], result[-1][1].rstrip("\n"))
        return result

    def details():
        choice = state.current
        if detail_offset is not None:
            count = len(help_lines())
            start = min(detail_offset, max(0, count - menu_height()))
            return [("class:instruction", f"Lines {start + 1}-{min(count, start + menu_height())} of {count}")]
        description = (choice.description or label(choice)) if choice else ""
        description = "\n".join(wrap_text(description))
        position = f"{state.position + 1}/{state.count}" if choice else "0 matches"
        query = f"Filter: {state.query} | " if state.query else ""
        checks = f" | {len(state.checked)} checked" if multiple else ""
        return [("class:instruction", f"{query}{position}{checks}\n{description}")]

    def footer_height():
        return 1 if detail_offset is not None else min(4, max(3, app.output.get_size().rows // 5))

    def menu_height():
        return max(1, app.output.get_size().rows - footer_height() - 3)

    menu = Window(FormattedTextControl(rows, focusable=True), wrap_lines=False, dont_extend_height=True,
                  height=lambda: Dimension(min=1, max=menu_height()))
    layout = Layout(HSplit([
        Window(FormattedTextControl(title), height=2, wrap_lines=False),
        menu,
        Window(FormattedTextControl(details), height=footer_height, wrap_lines=True),
    ]), focused_element=menu)

    def move(offset, *, wrap=True):
        nonlocal detail_offset
        if detail_offset is None:
            state.move(offset, wrap=wrap)
        else:
            detail_offset = max(0, min(detail_offset + offset, len(help_lines()) - menu_height()))

    def back(event):
        nonlocal detail_offset
        if detail_offset is None:
            event.app.exit(result=None)
        else:
            detail_offset = None

    bindings = _navigation(back)

    @bindings.add("up")
    @bindings.add("s-tab")
    @bindings.add("c-p")
    def previous(event):
        move(-1)

    @bindings.add("down")
    @bindings.add("tab")
    @bindings.add("c-n")
    def following(event):
        move(1)

    @bindings.add("pageup")
    @bindings.add("pagedown")
    @bindings.add("home")
    @bindings.add("end")
    def jump(event):
        key = event.key_sequence[0].key
        distance = menu_height()
        if key in {"home", "end"}:
            distance = len(state.visible) if detail_offset is None else len(help_lines())
        move(-distance if key in {"home", "pageup"} else distance, wrap=False)

    @bindings.add("f1")
    def show_help(event):
        nonlocal detail_offset
        if state.current:
            detail_offset = 0 if detail_offset is None else None

    @bindings.add("enter")
    def accept(event):
        if detail_offset is not None:
            back(event)
        elif state.current:
            event.app.exit(result=state.values() if multiple else state.current.value)

    @bindings.add("backspace")
    def erase(event):
        if searchable and detail_offset is None:
            state.filter(state.query[:-1])

    @bindings.add("c-u")
    def clear(event):
        if searchable and detail_offset is None:
            state.filter("")

    @bindings.add("<any>")
    def type_query(event):
        if detail_offset is not None:
            return
        if multiple and event.data == " " and state.current:
            state.toggle(state.current)
        elif searchable and event.data.isprintable():
            state.filter(state.query + event.data)
        elif multiple and event.data in {"a", "i"}:
            available = {choice for choice in state.visible if enabled(choice)}
            if event.data == "a" and not available.issubset(state.checked):
                state.checked.update(available)
            else:
                state.checked.symmetric_difference_update(available)
        elif multiple and event.data in {"j", "k"}:
            move(1 if event.data == "j" else -1)

    app = Application(layout=layout, key_bindings=bindings, style=kwargs.get("style", WIZARD_STYLE),
                      color_depth=kwargs.get("color_depth"))
    return _Question(app)


def select(message: str, choices, **kwargs):
    return _prompt("select", message, choices=choices, **kwargs)


def checkbox(message: str, choices, **kwargs):
    return _prompt("checkbox", message, choices=choices, **kwargs)


def text(message: str, **kwargs):
    return _prompt("text", message, **kwargs)


def password(message: str, **kwargs):
    # A configured secret must never be copied into an editable buffer.
    kwargs.pop("default", None)
    return _prompt("password", message, **kwargs)


def confirm(message: str, **kwargs):
    return _prompt("confirm", message, **kwargs)
