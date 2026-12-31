"""Live highlighting for the filename template editor."""

import re
from collections.abc import Iterable, Iterator
from string import Template

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QTextDocument

from src.shared.download_options import PLACEHOLDERS, title_path_errors

# Template identifies malformed expressions by the dollar sign alone. Extend
# the underline through a closing brace or just the unfinished word, leaving
# neighboring placeholders and the rest of the filename alone.
_INVALID_EXPRESSION = re.compile(r"\$(?:\{[^${}]*\}|\{[^\s${}/\\]*|\w*)")
type Span = tuple[int, int, QTextCharFormat]


class TitleFormatHighlighter(QSyntaxHighlighter):
    def __init__(self, document: QTextDocument, dark: bool = True, high_contrast: bool = False):
        super().__init__(document)
        self._theme: tuple[bool, bool] | None = None
        self.set_theme(dark, high_contrast)

    def set_theme(self, dark: bool, high_contrast: bool) -> None:
        if self._theme == (dark, high_contrast):
            return
        self._theme = dark, high_contrast
        if high_contrast:
            placeholder = escaped = "#ffff00" if dark else "#000080"
            invalid = "#ffffff" if dark else "#000000"
        elif dark:
            placeholder, escaped, invalid = "#7dd3fc", "#86efac", "#fda4af"
        else:
            # Keep all three readable at the minimum light brightness (75%).
            placeholder, escaped, invalid = "#06476a", "#10532a", "#8f1515"

        self.placeholder = QTextCharFormat()
        self.placeholder.setForeground(QColor(placeholder))
        self.placeholder.setFontWeight(QFont.Weight.Bold)
        self.escaped = QTextCharFormat(self.placeholder)
        self.escaped.setForeground(QColor(escaped))
        self.invalid = QTextCharFormat()
        self.invalid.setForeground(QColor(invalid))
        self.invalid.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
        self.rehighlight()

    def _tokens(self, text: str) -> Iterator[Span]:
        for match in Template.pattern.finditer(text):
            start, end = match.span()
            if match["escaped"]:
                yield start, end, self.escaped
            elif (match["named"] or match["braced"]) in PLACEHOLDERS:
                yield start, end, self.placeholder
            else:
                if match["invalid"] is not None:
                    expression = _INVALID_EXPRESSION.match(text, start)
                    if expression:
                        end = expression.end()
                yield start, end, self.invalid

    def _format_ranges(self, text: str, spans: Iterable[Span]) -> None:
        # Qt counts UTF-16 units. Encode each gap and token only once, even
        # when many placeholders follow an emoji in a single pasted line.
        previous = position = 0
        ascii_only = text.isascii()
        for start, end, style in spans:
            if ascii_only:
                self.setFormat(start, end - start, style)
                continue
            position += len(text[previous:start].encode("utf-16-le")) // 2
            length = len(text[start:end].encode("utf-16-le")) // 2
            self.setFormat(position, length, style)
            previous = end
            position += length

    def highlightBlock(self, text: str) -> None:
        self._format_ranges(text, self._tokens(text))
        if ".." not in text and not text.endswith(("/", "\\")):
            return
        # A pasted newline isn't a path separator or the end of the template.
        block = self.currentBlock()
        prefix = "\n" if block.previous().isValid() else ""
        suffix = "\n" if block.next().isValid() else ""
        errors = title_path_errors(prefix + text + suffix)
        self._format_ranges(text, ((start - len(prefix), end - len(prefix), self.invalid)
                                   for start, end, _ in errors))
