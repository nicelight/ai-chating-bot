"""Utility helpers for consistent logging behaviour across the bot."""

from __future__ import annotations

import sys


def notify_console(message: str, prefix: str = "Bot") -> None:
    """Send a short human-readable message to stderr so it's visible in the terminal."""
    print(f"[{prefix}] {message}", file=sys.stderr)

