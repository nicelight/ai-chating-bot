import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import web

os.environ.setdefault("BOT_TOKEN", "test")
os.environ.setdefault("OPENAI_API_KEY", "test")

from src.slices.source_work.jobs import SourceJobs, _WAITING_MESSAGES, _render_result


class SourceWorkJobsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source_socket = str(self.root / "source.sock")
        self.deploy_socket = str(self.root / "deploy.sock")
        self.database = str(self.root / "jobs.db")
        self.jobs = self.new_ledger()
        self.bot = SimpleNamespace(send_message=AsyncMock())
        allowed = patch(
            "src.handlers.conversation.settings.is_client_group_allowed", new_callable=AsyncMock,
        )
        allowed.start().return_value = True
        self.addCleanup(allowed.stop)
        owners = patch("src.slices.source_work.jobs.BOT_OWNER_USER_IDS", {33})
        owners.start()
        self.addCleanup(owners.stop)
        await self.jobs.initialize()

    def new_ledger(self):
        ledger = SourceJobs(self.source_socket, self.database, self.deploy_socket)
        self.addAsyncCleanup(ledger.close)
        return ledger

    async def server(self, path, put, get):
        app = web.Application()
        app.router.add_put("/jobs/{id}", put)
        app.router.add_get("/jobs/{id}", get)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.UnixSite(runner, path).start()

    def message(self, message_id):
        return SimpleNamespace(
            chat=SimpleNamespace(id=-1001), is_topic_message=True, message_thread_id=3,
            message_id=message_id, sender_chat=None, from_user=SimpleNamespace(id=33),
        )

    async def settled(self, ledger, job_id):
        task = ledger._tasks.get(job_id)
        if task is not None:
            await asyncio.wait_for(asyncio.shield(task), 3)

    async def test_resumes_delivery_and_does_not_resubmit_an_acknowledged_job(self):
        submitted = []
        waiting = asyncio.Event()
        release = asyncio.Event()

        async def put(request):
            self.bot.send_message.assert_not_awaited()
            submitted.append(await request.json())
            return web.json_response({}, status=202)

        async def get(request):
            waiting.set()
            await release.wait()
            return web.json_response({
                "status": "done", "thread_id": "test-thread", "name": "Разбор", "draft": False,
                "summary": "Проверка использует policy.py:42.",
                "links": ["https://github.com/nicelight/ai-chating-bot/blob/main/policy.py#L42"],
                "used": 3100, "window": 10000,
            })

        await self.server(self.source_socket, put, get)
        self.assertTrue(await self.jobs.enqueue(self.bot, self.message(10), "read", "Вопрос", False))
        await asyncio.wait_for(waiting.wait(), 3)
        self.assertFalse(await self.jobs.enqueue(self.bot, self.message(11), "read", "Новый", False))
        self.assertTrue(await self.jobs.enqueue(self.bot, self.message(10), "read", "Дубль", False))
        await self.jobs.close()

        restarted = self.new_ledger()
        await restarted.resume(self.bot)
        release.set()
        await self.settled(restarted, "tg_-1001_10")
        self.assertEqual(len(submitted), 1)
        self.assertEqual(submitted[0]["workspace"], "-1001_3")
        self.assertEqual(self.bot.send_message.await_count, 2)
        acknowledgement = self.bot.send_message.await_args_list[0].kwargs["text"]
        self.assertIn("Сессия «Исходники Бригадира» открывается", acknowledgement)
        self.assertIn("Заполнение контекста пока неизвестно", acknowledgement)
        self.assertIn(acknowledgement.splitlines()[-1], _WAITING_MESSAGES)
        delivery = self.bot.send_message.await_args.kwargs
        self.assertEqual(delivery["message_thread_id"], 3)
        self.assertNotIn("Сессия", delivery["text"])
        self.assertNotIn("Контекст", delivery["text"])
        self.assertNotIn("policy.py", delivery["text"])
        self.assertNotIn("github.com", delivery["text"])
        self.assertEqual((await restarted.state(-1001, 3))["thread_id"], "test-thread")

    async def test_deploy_requires_current_draft_and_waits_for_separate_executor(self):
        sha = "a" * 40
        prepared = {}
        deployment = []

        async def put_source(request):
            prepared[request.match_info["id"]] = await request.json()
            return web.json_response({}, status=202)

        async def get_source(request):
            payload = prepared[request.match_info["id"]]
            action = payload["action"]
            if payload["text"] == "Сбой":
                return web.json_response({"status": "failed", "summary": "Ошибка правки"})
            return web.json_response({
                "status": "done", "thread_id": "test-thread", "name": "Релиз",
                "draft": action in {"edit", "deploy"},
                "summary": "Черновик готов",
                **({"release_sha": sha} if action == "deploy" else {}),
            })

        async def put_deploy(request):
            deployment.append(await request.json())
            if len(deployment) == 1:
                return web.json_response({"error": "release_busy"}, status=409)
            return web.json_response({}, status=202)

        async def get_deploy(request):
            return web.json_response({"status": "done", "summary": "Запущен новый контейнер", "release_sha": sha})

        await self.server(self.source_socket, put_source, get_source)
        await self.server(self.deploy_socket, put_deploy, get_deploy)
        for message_id, text in ((20, "Правка"), (21, "Сбой")):
            self.assertTrue(await self.jobs.enqueue(self.bot, self.message(message_id), "edit", text, False))
            await self.settled(self.jobs, f"tg_-1001_{message_id}")

        self.assertIsNone((await self.jobs.state(-1001, 3))["draft_job_id"])
        self.assertTrue(await self.jobs.enqueue(self.bot, self.message(22), "edit", "Правка", False))
        await self.settled(self.jobs, "tg_-1001_22")
        self.assertFalse(await self.jobs.enqueue(
            self.bot, self.message(23), "deploy", "Деплой", False, expected_draft_job_id="tg_-1001_20",
        ))
        self.assertEqual(deployment, [])
        state = await self.jobs.state(-1001, 3)
        self.assertEqual(state["draft_job_id"], "tg_-1001_22")
        self.assertTrue(await self.jobs.enqueue(
            self.bot, self.message(24), "deploy", "Деплой", False, expected_draft_job_id=state["draft_job_id"],
        ))
        await self.settled(self.jobs, "tg_-1001_24")
        self.assertIn("Другой релиз уже выполняется", self.bot.send_message.await_args.kwargs["text"])
        self.assertTrue((await self.jobs.state(-1001, 3))["draft"])
        self.assertTrue(await self.jobs.enqueue(
            self.bot, self.message(25), "deploy", "Деплой", False, expected_draft_job_id=state["draft_job_id"],
        ))
        await self.settled(self.jobs, "tg_-1001_25")
        self.assertEqual(deployment, [{"release_sha": sha}, {"release_sha": sha}])
        self.assertFalse((await self.jobs.state(-1001, 3))["draft"])
        delivery = self.bot.send_message.await_args.kwargs["text"]
        self.assertIn("Запущен новый контейнер", delivery)
        self.assertNotIn("Сессия", delivery)
        self.assertNotIn("Заполнение контекста", delivery)
        self.assertIn(sha[:12], delivery)


    async def test_release_admission_distinguishes_group_actor_creator_and_named_admin(self):
        check = AsyncMock()
        bot = SimpleNamespace(get_chat_member=check)
        self.assertTrue(await self.jobs._may_deploy(bot, -1001, -1001))
        self.assertFalse(await self.jobs._may_deploy(bot, -1001, -1002))
        check.assert_not_awaited()
        check.return_value = SimpleNamespace(status="creator")
        self.assertTrue(await self.jobs._may_deploy(bot, -1001, 98))
        check.return_value = SimpleNamespace(status="administrator")
        self.assertFalse(await self.jobs._may_deploy(bot, -1001, 98))


    def test_final_answer_strips_only_echoed_heading_prefixes(self):
        result = {"status": "done", "name": "Разбор", "used": 3000, "window": 10000,
                  "summary": "> Сессия «Разбор» · Контекст 3k / 10k (30%)\n"
                             "> **Сессия: «Разбор»**\n> **Контекст:** 4000 / 10000 токенов (40 %)\n"
                             'Сессия "Разбор" — Заполнение контекста пока неизвестно\n'
                             "Контекст обсуждения важен."}
        self.assertEqual(_render_result(result, allow_links=False), "Контекст обсуждения важен.")
