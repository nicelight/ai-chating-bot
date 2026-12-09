"""Persist source work and deliver its result after the bot reconnects."""

import asyncio
import json
import logging
import re
from random import choice
from time import time
from urllib.parse import unquote, urlsplit

import aiohttp
import aiosqlite
from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter,
)
from aiogram.types import LinkPreviewOptions, Message, ReplyParameters

from src.config import BOT_OWNER_USER_IDS

logger = logging.getLogger(__name__)

_RETRY_SECONDS = 5
SOURCE_DISCUSSION_SECONDS = 15 * 60
_TERMINAL = {"done", "failed"}
_WAITING_MESSAGES = (
    "сейчас посмотрим..",
    "сейчас взгляну...",
    "давай посмотрим...",
    "секундочку ..",
    "пороюсь в настройках...",
    "тааксь, что там у нас...",
    "ща разберемся..",
    "будет сделано..",
)
_RELEASE_SHA = re.compile(r"[0-9a-f]{40}\Z")
_RESULT_SESSION_HEADER = re.compile(
    r"\A[> #*_\x60]*Сессия[ \t]*:?[ \t]*"
    r'(?:(?:«[^»\n]+»|"[^"\n]+")(?: открывается)?|не открыта)[ *_\x60]*'
    r"(?:[ \t]*[·•|—–-][ \t]*(?:\n[> *_\x60]*)?|[ \t]*\n[> *_\x60]*)"
    r"(?:Контекст[ :*_\x60\t]+\d+k?[ \t]*/[ \t]*\d+k?"
    r"(?:[ \t]+токенов)?(?:[ \t]*\(\d+[ \t]*%\))?|Заполнение контекста пока неизвестно)"
    r"[.*_\x60 \t]*(?:\n+|\Z)",
    re.IGNORECASE,
)
_LINK = re.compile(r"\[[^\]\n]+\]\([^\n)]+\)|(?:https?://|file://|www\.)[^\s>]+", re.IGNORECASE)
_FILE_REFERENCE = re.compile(
    r"(?<![\w@])(?:[\w.-]+/)*[\w.-]+\.(?:py|jsonl?|ya?ml|md|toml|ini|sh|sql|txt)"
    r"(?::\d+(?::\d+)?)?(?![\w.])",
    re.IGNORECASE,
)
_EMPTY_STATE = {
    "thread_id": None, "name": None, "used": None, "window": None,
    "draft": False, "draft_job_id": None, "summary": None, "discussion_until": 0,
}


class _Rejected(Exception):
    """The worker rejected this request without a recoverable transport error."""

    public_message = "Не удалось получить подтверждённый результат задачи."


class _ReleaseBusy(_Rejected):
    public_message = "Другой релиз уже выполняется. Когда он завершится, запросите деплой снова."


def _public_text(value: object, limit: int, *, allow_references: bool = False) -> str:
    if not isinstance(value, str):
        return ""
    text = _LINK.sub("", value)
    if not allow_references:
        text = _FILE_REFERENCE.sub("", text)
    text = "".join(character for character in text if character.isprintable() or character == "\n")
    return text.strip()[:limit]


def _valid_source_link(value: object) -> bool:
    if not isinstance(value, str) or len(value) > 350 or any(c.isspace() for c in value):
        return False
    try:
        url = urlsplit(value)
    except ValueError:
        return False
    return (
        url.scheme == "https"
        and url.netloc == "github.com"
        and url.path.startswith("/nicelight/ai-chating-bot/blob/")
        and not {".", ".."}.intersection(unquote(url.path).split("/"))
        and not url.query
    )


def _public_state(result: dict, *, allow_links: bool) -> dict:
    token_usage = {}
    for key in ("used", "window"):
        if key in result:
            value = result[key]
            token_usage[key] = value if type(value) is int and value >= 0 else None
    return {
        "thread_id": result.get("thread_id"),
        "name": _public_text(result.get("name"), 100) or None,
        "draft": result.get("draft") is True,
        "summary": _public_text(result.get("summary"), 800, allow_references=allow_links) or None,
        **token_usage,
    }


def session_header(state: dict, *, starting: bool = False) -> str:
    name = _public_text(state.get("name"), 100)
    if name:
        session = f"Сессия «{name}»"
    else:
        session = "Сессия «Исходники Бригадира» открывается" if starting else "Сессия не открыта"
    used, window = state.get("used"), state.get("window")
    if type(used) is int and used >= 0 and type(window) is int and window > 0:
        used_k = (used + 500) // 1000
        window_k = (window + 500) // 1000
        percent = (used * 100 + window // 2) // window
        usage = f"Контекст {used_k}k / {window_k}k ({percent}%)"
    else:
        usage = "Заполнение контекста пока неизвестно"
    return f"{session} · {usage}"


def _render_result(result: dict, *, allow_links: bool) -> str:
    summary = _public_text(result.get("summary"), 2300, allow_references=allow_links)
    while (cleaned := _RESULT_SESSION_HEADER.sub("", summary, count=1)) != summary:
        summary = cleaned.lstrip()
    if not summary:
        summary = (
            "Задача завершена." if result["status"] == "done"
            else "Не удалось завершить задачу."
        )
    sha = result.get("release_sha")
    message = f"Коммит {sha[:12]}\n{summary}" if isinstance(sha, str) and _RELEASE_SHA.fullmatch(sha) else summary
    links = result.get("links")
    if allow_links and isinstance(links, list):
        valid_links = [link for link in links[:4] if _valid_source_link(link)]
        if valid_links:
            message += "\n\n" + "\n".join(valid_links)
    return message


class SourceJobs:
    def __init__(
        self, socket_path: str, database_path: str, deploy_socket_path: str | None = None,
    ) -> None:
        self.socket_path = socket_path
        self.database_path = database_path
        self.deploy_socket_path = deploy_socket_path
        self._clients: dict[str, aiohttp.ClientSession] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    async def initialize(self) -> None:
        async with aiosqlite.connect(self.database_path) as db:
            await db.executescript("""
                CREATE TABLE IF NOT EXISTS SourceWorkSessions (
                    chat_id INTEGER NOT NULL,
                    topic_id INTEGER NOT NULL,
                    state TEXT NOT NULL,
                    PRIMARY KEY (chat_id, topic_id)
                );
                CREATE TABLE IF NOT EXISTS SourceWorkJobs (
                    id TEXT PRIMARY KEY,
                    chat_id INTEGER NOT NULL,
                    topic_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    sender_id INTEGER,
                    payload TEXT,
                    phase TEXT NOT NULL DEFAULT 'source_put',
                    result TEXT
                );
                CREATE UNIQUE INDEX IF NOT EXISTS source_work_active_scope
                ON SourceWorkJobs(chat_id, topic_id)
                WHERE phase IN ('source_put', 'source_wait', 'deploy_put', 'deploy_wait');
            """)

    async def state(self, chat_id: int, topic_id: int | None) -> dict:
        async with aiosqlite.connect(self.database_path) as db:
            return await self._read_state(db, chat_id, topic_id or 0)

    async def _read_state(self, db: aiosqlite.Connection, chat_id: int, topic_id: int) -> dict:
        async with db.execute(
            "SELECT state FROM SourceWorkSessions WHERE chat_id = ? AND topic_id = ?",
            (chat_id, topic_id),
        ) as cursor:
            row = await cursor.fetchone()
        return {**_EMPTY_STATE, **(json.loads(row[0]) if row else {})}

    async def enqueue(
        self, bot: Bot, message: Message, action: str, text: str, allow_links: bool,
        expected_draft_job_id: str | None = None,
    ) -> bool:
        chat_id = message.chat.id
        topic_id = (message.message_thread_id or 0) if message.is_topic_message else 0
        job_id = f"tg_{chat_id}_{message.message_id}"
        sender = message.from_user
        sender_chat = message.sender_chat
        # Telegram chat IDs are negative; user IDs are positive.
        sender_id = (
            chat_id if sender_chat is not None and sender_chat.id == chat_id
            else sender.id if sender_chat is None and sender and not getattr(sender, "is_bot", False)
            else None
        )
        if getattr(message, "is_automatic_forward", False) or sender_id is None:
            return False
        if action == "deploy" and (
            not self.deploy_socket_path
            or not await self._may_deploy(bot, chat_id, sender_id)
        ):
            return False
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute("SELECT phase FROM SourceWorkJobs WHERE id = ?", (job_id,)) as cursor:
                existing = await cursor.fetchone()
            if existing:
                if existing[0] != "done":
                    self._schedule(bot, job_id)
                return True
            async with db.execute(
                """SELECT 1 FROM SourceWorkJobs WHERE chat_id = ? AND topic_id = ?
                   AND phase IN ('source_put', 'source_wait', 'deploy_put', 'deploy_wait')""",
                (chat_id, topic_id),
            ) as cursor:
                if await cursor.fetchone():
                    return False
            state = await self._read_state(db, chat_id, topic_id)
            if action == "deploy" and (
                not expected_draft_job_id
                or expected_draft_job_id != state["draft_job_id"]
            ):
                return False
            payload = {
                "action": action,
                "thread_id": state["thread_id"],
                "text": text,
                "workspace": f"{chat_id}_{topic_id}",
                "allow_links": allow_links,
            }
            await db.execute(
                """INSERT INTO SourceWorkJobs
                   (id, chat_id, topic_id, message_id, sender_id, payload)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (job_id, chat_id, topic_id, message.message_id, sender_id, json.dumps(payload)),
            )
            if action == "edit" and state["draft_job_id"]:
                state.update(draft=False, draft_job_id=None)
                await db.execute(
                    "UPDATE SourceWorkSessions SET state = ? WHERE chat_id = ? AND topic_id = ?",
                    (json.dumps(state), chat_id, topic_id),
                )
            await db.commit()
        self._schedule(bot, job_id)
        return True

    async def resume(self, bot: Bot) -> None:
        async with aiosqlite.connect(self.database_path) as db:
            async with db.execute("SELECT id FROM SourceWorkJobs WHERE phase != 'done'") as cursor:
                rows = await cursor.fetchall()
        for (job_id,) in rows:
            self._schedule(bot, job_id)

    async def close(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for client in self._clients.values():
            await client.close()
        self._tasks.clear()
        self._clients.clear()

    def _schedule(self, bot: Bot, job_id: str) -> None:
        task = self._tasks.get(job_id)
        if task is None or task.done():
            self._tasks[job_id] = asyncio.create_task(self._drive(bot, job_id), name=job_id)

    async def _drive(self, bot: Bot, job_id: str) -> None:
        try:
            while True:
                try:
                    async with aiosqlite.connect(self.database_path) as db:
                        db.row_factory = aiosqlite.Row
                        async with db.execute(
                            "SELECT * FROM SourceWorkJobs WHERE id = ?", (job_id,),
                        ) as cursor:
                            job = await cursor.fetchone()
                    if job is None or job["phase"] == "done":
                        return
                    await self._advance(bot, job)
                except _Rejected as error:
                    try:
                        await self._failure(job_id, error.public_message)
                    except aiosqlite.OperationalError:
                        await asyncio.sleep(_RETRY_SECONDS)
                except TelegramRetryAfter as error:
                    await asyncio.sleep(max(_RETRY_SECONDS, error.retry_after))
                except (aiohttp.ClientError, asyncio.TimeoutError, aiosqlite.OperationalError, TelegramAPIError):
                    await asyncio.sleep(_RETRY_SECONDS)
        except Exception as error:
            logger.error("Source job %s stopped (%s)", job_id, type(error).__name__)
        finally:
            if self._tasks.get(job_id) is asyncio.current_task():
                self._tasks.pop(job_id, None)

    async def _advance(self, bot: Bot, job: aiosqlite.Row) -> None:
        payload = json.loads(job["payload"])
        phase = job["phase"]
        if phase == "source_put":
            await self._request(self.socket_path, "PUT", job["id"], payload)
            await self._update(job["id"], "source_wait")
            starting = payload["action"] == "new" or not payload["thread_id"]
            try:
                state = {} if starting else await self.state(job["chat_id"], job["topic_id"])
                await self._send_message(
                    bot, job["chat_id"], job["topic_id"], job["message_id"],
                    f"{session_header(state, starting=starting)}\n{choice(_WAITING_MESSAGES)}",
                )
            except TelegramAPIError as error:
                logger.info("Could not acknowledge source job %s (%s)", job["id"], type(error).__name__)
            return
        if phase == "source_wait":
            result = await self._request(self.socket_path, "GET", job["id"])
            if result["status"] in _TERMINAL:
                await self._finish_source(job, payload, result)
            return
        result = json.loads(job["result"])
        if phase == "deploy_put":
            if not self.deploy_socket_path or not await self._may_deploy(bot, job["chat_id"], job["sender_id"]):
                await self._failure(job["id"], "Деплой не выполнен. Право на релиз или доступ к нему недоступны.")
                return
            await self._request(
                self.deploy_socket_path, "PUT", job["id"], {"release_sha": result["release_sha"]},
            )
            await self._update(job["id"], "deploy_wait", result)
            return
        if phase == "deploy_wait":
            if not self.deploy_socket_path:
                await self._failure(job["id"])
                return
            deployed = await self._request(self.deploy_socket_path, "GET", job["id"])
            if deployed.get("release_sha") != result["release_sha"]:
                raise _Rejected()
            if deployed["status"] in _TERMINAL:
                result.update(
                    status=deployed["status"], summary=_public_text(deployed.get("summary"), 2300),
                )
                await self._finish_deploy(job, result)
            return
        if phase == "delivery":
            await self._deliver(bot, job, result, allow_links=payload["allow_links"])
            await self._update(job["id"], "done", clear_payload=True)

    async def _finish_source(self, job: aiosqlite.Row, payload: dict, result: dict) -> None:
        next_phase = "delivery"
        if payload["action"] == "deploy" and result["status"] == "done":
            sha = result.get("release_sha")
            if not isinstance(sha, str) or not _RELEASE_SHA.fullmatch(sha):
                raise _Rejected()
            next_phase = "deploy_put"
        allow_links = payload["allow_links"]
        result = {key: result[key] for key in (
            "status", "thread_id", "name", "used", "window", "draft", "summary", "links", "release_sha",
        ) if key in result}
        result["summary"] = _public_text(result.get("summary"), 2300, allow_references=allow_links)
        result["name"] = _public_text(result.get("name"), 100)
        links = result.get("links")
        result["links"] = (
            [link for link in links[:4] if _valid_source_link(link)]
            if allow_links and isinstance(links, list) else []
        )
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            thread_id = result.get("thread_id")
            if result["status"] == "done" and isinstance(thread_id, str) and 0 < len(thread_id) <= 128:
                previous = await self._read_state(db, job["chat_id"], job["topic_id"])
                state = _public_state(result, allow_links=allow_links)
                if previous["thread_id"] == thread_id:
                    state = {**previous, **state}
                state["draft_job_id"] = (
                    job["id"] if payload["action"] == "edit"
                    else previous["draft_job_id"] if previous["thread_id"] == thread_id
                    else None
                ) if state["draft"] else None
                state["draft"] = state["draft_job_id"] is not None
                if payload["action"] in {"read", "edit", "new"}:
                    state["discussion_until"] = int(time()) + SOURCE_DISCUSSION_SECONDS
                await db.execute(
                    """INSERT INTO SourceWorkSessions(chat_id, topic_id, state) VALUES (?, ?, ?)
                       ON CONFLICT(chat_id, topic_id) DO UPDATE SET state = excluded.state""",
                    (job["chat_id"], job["topic_id"], json.dumps(state)),
                )
            await db.execute(
                "UPDATE SourceWorkJobs SET phase = ?, result = ? WHERE id = ?",
                (next_phase, json.dumps(result), job["id"]),
            )
            await db.commit()

    async def _finish_deploy(self, job: aiosqlite.Row, result: dict) -> None:
        async with aiosqlite.connect(self.database_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            if result["status"] == "done":
                state = await self._read_state(db, job["chat_id"], job["topic_id"])
                if state["thread_id"] == result.get("thread_id"):
                    state.update(draft=False, draft_job_id=None)
                    await db.execute(
                        "UPDATE SourceWorkSessions SET state = ? WHERE chat_id = ? AND topic_id = ?",
                        (json.dumps(state), job["chat_id"], job["topic_id"]),
                    )
            await db.execute(
                "UPDATE SourceWorkJobs SET phase = 'delivery', result = ? WHERE id = ?",
                (json.dumps(result), job["id"]),
            )
            await db.commit()

    async def _request(
        self, path: str, method: str, job_id: str, payload: dict | None = None,
    ) -> dict:
        client = self._clients.get(path)
        if client is None:
            client = aiohttp.ClientSession(
                connector=aiohttp.UnixConnector(path=path),
                timeout=aiohttp.ClientTimeout(total=35, sock_connect=3),
            )
            self._clients[path] = client
        options = {"params": {"wait": 25}} if method == "GET" else {"json": payload}
        async with client.request(method, f"http://localhost/jobs/{job_id}", **options) as response:
            if response.status >= 500 or response.status in {408, 429}:
                response.raise_for_status()
            if response.status == 409 and path == self.deploy_socket_path:
                try:
                    conflict = await response.json()
                except (ValueError, aiohttp.ContentTypeError) as error:
                    raise _Rejected() from error
                if isinstance(conflict, dict) and conflict.get("error") == "release_busy":
                    raise _ReleaseBusy()
            if response.status not in {200, 202}:
                raise _Rejected()
            if method == "PUT":
                return {}
            try:
                data = await response.json()
            except (ValueError, aiohttp.ContentTypeError) as error:
                raise _Rejected() from error
        if not isinstance(data, dict) or data.get("status") not in ("done", "failed", "pending"):
            raise _Rejected()
        return data

    async def _may_deploy(self, bot: Bot, chat_id: int, sender_id: int | None) -> bool:
        from src.handlers.conversation.settings import is_client_group_allowed
        from src.handlers.conversation.utils import is_group_creator

        if not await is_client_group_allowed(chat_id):
            return False
        if sender_id == chat_id or sender_id in BOT_OWNER_USER_IDS:
            return True
        return sender_id is not None and sender_id > 0 and await is_group_creator(bot, chat_id, sender_id)

    async def _deliver(
        self, bot: Bot, job: aiosqlite.Row, result: dict, *, allow_links: bool,
    ) -> None:
        from src.handlers.conversation.settings import is_client_group_allowed

        if not await is_client_group_allowed(job["chat_id"]):
            return
        if not result.get("thread_id"):
            saved = await self.state(job["chat_id"], job["topic_id"])
            result = {**result, **{key: saved[key] for key in ("name", "used", "window")}}
        try:
            await self._send_message(
                bot, job["chat_id"], job["topic_id"], job["message_id"],
                _render_result(result, allow_links=allow_links),
            )
        except (TelegramForbiddenError, TelegramBadRequest) as error:
            logger.info("Could not deliver source job %s (%s)", job["id"], type(error).__name__)

    async def _send_message(
        self, bot: Bot, chat_id: int, topic_id: int, message_id: int, text: str,
    ) -> None:
        await bot.send_message(
            chat_id=chat_id,
            message_thread_id=topic_id or None,
            reply_parameters=ReplyParameters(
                message_id=message_id, allow_sending_without_reply=True,
            ),
            text=text,
            parse_mode=None,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )

    async def _failure(
        self, job_id: str, summary: str = "Не удалось получить подтверждённый результат задачи.",
    ) -> None:
        await self._update(job_id, "delivery", {"status": "failed", "summary": summary})

    async def _update(
        self, job_id: str, phase: str, result: dict | None = None, *, clear_payload: bool = False,
    ) -> None:
        async with aiosqlite.connect(self.database_path) as db:
            if clear_payload:
                await db.execute(
                    """UPDATE SourceWorkJobs SET phase = ?, payload = NULL, result = NULL,
                       sender_id = NULL WHERE id = ?""",
                    (phase, job_id),
                )
            else:
                await db.execute(
                    "UPDATE SourceWorkJobs SET phase = ?, result = ? WHERE id = ?",
                    (phase, json.dumps(result) if result is not None else None, job_id),
                )
            await db.commit()
