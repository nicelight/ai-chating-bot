"""Utilities for persisting and restoring chat history between bot restarts."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Iterable

from aiogram import Bot
from aiogram.fsm.storage.base import BaseStorage, StorageKey

from src.handlers.conversation.history_registry import bulk_register

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
HISTORY_DIRECTORY = PROJECT_ROOT / "logs/chats_history/for_startup"
HISTORY_LIMIT = 100


async def dump_history_to_disk(
    bot: Bot,
    storage: BaseStorage,
    chat_ids: Iterable[int],
    *,
    history_limit: int = HISTORY_LIMIT,
) -> None:
    """Persist the latest chat history per chat into individual JSONL files."""
    HISTORY_DIRECTORY.mkdir(parents=True, exist_ok=True)
    chat_ids = list(chat_ids)
    logger.info("Persisting history for %s chats", len(chat_ids))
    for chat_id in chat_ids:
        file_path = HISTORY_DIRECTORY / f"{chat_id}.jsonl"
        try:
            key = StorageKey(bot_id=bot.id, chat_id=chat_id, user_id=chat_id)
            data = await storage.get_data(key) or {}
            history = list(data.get("history") or [])
            if not history:
                if file_path.exists():
                    file_path.unlink()
                    logger.debug("Removed empty history file %s", file_path)
                continue

            limited_history = history[-history_limit:]
            if file_path.exists():
                file_path.unlink()

            with file_path.open("w", encoding="utf-8") as handle:
                for entry in limited_history:
                    json.dump(entry, handle, ensure_ascii=False)
                    handle.write("\n")
            logger.info("Wrote %s history entries to %s", len(limited_history), file_path)
        except Exception:
            logger.exception("Failed to dump history for chat_id=%s", chat_id)


async def load_history_from_disk(
    bot: Bot,
    storage: BaseStorage,
    *,
    history_limit: int = HISTORY_LIMIT,
) -> None:
    """Load chat history snapshots from disk into FSM storage."""
    HISTORY_DIRECTORY.mkdir(parents=True, exist_ok=True)
    restored_chat_ids: list[int] = []
    for file_path in HISTORY_DIRECTORY.glob("*.jsonl"):
        try:
            chat_id = int(file_path.stem)
        except ValueError:
            logger.warning("Skipping history file with non-integer name %s", file_path)
            continue

        try:
            entries = _read_history_file(file_path)
        except ValueError:
            logger.warning("History file %s failed validation and will be skipped", file_path)
            continue
        except Exception:
            logger.exception("Unexpected error while reading %s", file_path)
            continue

        if not entries:
            continue

        limited = entries[-history_limit:]
        key = StorageKey(bot_id=bot.id, chat_id=chat_id, user_id=chat_id)
        try:
            await storage.set_data(key, {"history": limited})
            restored_chat_ids.append(chat_id)
        except Exception:
            logger.exception("Failed to restore history for chat_id=%s", chat_id)

    if restored_chat_ids:
        bulk_register(restored_chat_ids)


def _read_history_file(file_path: Path) -> list[dict[str, object]]:
    """Return validated entries from a JSONL file or raise ValueError when invalid."""
    entries: list[dict[str, object]] = []
    with file_path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                payload = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON at line {line_number}") from exc

            if not isinstance(payload, dict):
                raise ValueError(f"Non-object payload at line {line_number}")

            role = payload.get("role")
            content = payload.get("content")
            if not isinstance(role, str) or not isinstance(content, str):
                raise ValueError(f"Missing or invalid role/content at line {line_number}")

            entry: dict[str, object] = {"role": role, "content": content}
            for field in ("message_id", "author_id"):
                value = payload.get(field)
                if type(value) is int:
                    entry[field] = value
            if isinstance(payload.get("raw_text"), str):
                entry["raw_text"] = payload["raw_text"]
            observed_at = payload.get("observed_at")
            if isinstance(observed_at, str):
                try:
                    datetime.fromisoformat(observed_at)
                except ValueError:
                    pass
                else:
                    entry["observed_at"] = observed_at
            entries.append(entry)
    return entries
