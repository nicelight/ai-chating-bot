"""Miscellaneous helpers for file maintenance tasks."""

from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Iterable, Optional


def trim_file_lines(path: Path, max_lines: int) -> None:
    """Keep only the last `max_lines` lines of the given text file."""
    if max_lines <= 0:
        path.write_text("", encoding="utf-8")
        return

    if not path.exists():
        return

    with path.open("r", encoding="utf-8") as handle:
        tail = deque(handle, maxlen=max_lines)

    with path.open("w", encoding="utf-8") as handle:
        handle.writelines(tail)

