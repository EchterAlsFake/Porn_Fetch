"""Progress arithmetic shared by the GUI queue and CLI."""
from __future__ import annotations

import math


def progress_counts(position: float, total: float | None) -> tuple[float, float]:
    """Keep unknown totals at zero for callbacks that expect two numeric counts."""
    completed = position if position > 0 and math.isfinite(position) else 0
    expected = total if total is not None and total > 0 and math.isfinite(total) else 0
    return completed, expected


def progress_percentage(position: float, total: float | None, *, allow_complete: bool = True) -> int | None:
    """Floor partial progress. Transfers awaiting validation must stay below 100%."""
    position, total = progress_counts(position, total)
    if not total:
        return None
    if position >= total:
        return 100 if allow_complete else 99
    if isinstance(position, int) and isinstance(total, int):
        return position * 100 // total
    scaled = position * 100
    return min(99, int(scaled / total if math.isfinite(scaled) else position / total * 100))
