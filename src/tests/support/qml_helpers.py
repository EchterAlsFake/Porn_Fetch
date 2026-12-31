"""Small helpers shared by QML integration tests and smoke runners."""
from pathlib import Path

UI = Path(__file__).resolve().parents[2] / "frontend/UI"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def visual_items(item):
    yield item
    for child in item.childItems():
        yield from visual_items(child)
