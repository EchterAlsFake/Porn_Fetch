"""Choice normalization and navigation shared by both terminal modes."""
from __future__ import annotations

from prompt_toolkit.formatted_text import fragment_list_to_text, to_formatted_text
from questionary import Choice, Separator


def label(choice: Choice) -> str:
    if isinstance(choice.title, str):
        return choice.title
    return fragment_list_to_text(to_formatted_text(choice.title))


def enabled(choice: Choice) -> bool:
    return not isinstance(choice, Separator) and not choice.disabled


class Selection:
    """Keep focus and checked rows independent of filtered row numbers."""

    def __init__(self, choices, default=None):
        self.choices = [Choice.build(item) for item in choices]
        self.checked = {c for c in self.choices if enabled(c) and c.checked}
        self._search = [(c, f"{label(c)} {c.description or ''}".casefold()) for c in self.choices if enabled(c)]
        self.filter("")
        self.position = next((i for i, index in enumerate(self._indices)
                              if self.visible[index].value == default), 0)

    def filter(self, query: str) -> None:
        self.query = query
        needle = query.casefold()
        self.visible = [c for c, text in self._search if needle in text] if needle else self.choices
        self._indices = [i for i, choice in enumerate(self.visible) if enabled(choice)]
        self.position = 0

    @property
    def count(self) -> int:
        return len(self._indices)

    @property
    def index(self) -> int:
        return self._indices[self.position] if self._indices else -1

    @property
    def current(self) -> Choice | None:
        return self.visible[self.index] if self._indices else None

    def move(self, offset: int, *, wrap: bool = True) -> None:
        if self._indices:
            count = len(self._indices)
            new = self.position + offset
            self.position = new % count if wrap else max(0, min(new, count - 1))

    def toggle(self, choice: Choice) -> None:
        if enabled(choice):
            self.checked.symmetric_difference_update((choice,))

    def values(self) -> list:
        return [choice.value for choice in self.choices if choice in self.checked]
