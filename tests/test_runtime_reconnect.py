"""Runtime failures escape for deployment-managed process restart."""

import asyncio
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault("BOT_TOKEN", "123456:test-bot-token")
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key")

from src import main as runtime


class RuntimeLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_main_runs_runtime_once_on_normal_completion(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(runtime, "LOG_FILE", Path(directory) / "bot.log"),
            patch.object(runtime, "setup_logging"),
            patch.object(runtime, "initialize_db", AsyncMock()) as initialize,
            patch.object(runtime, "run_telegram_runtime_once", AsyncMock()) as run_once,
        ):
            await runtime.main()

        initialize.assert_awaited_once()
        run_once.assert_awaited_once()

    async def test_main_propagates_network_and_code_errors_without_recreating_runtime(self):
        for error in (asyncio.TimeoutError("network down"), RuntimeError("programming bug")):
            with (
                self.subTest(error=type(error).__name__),
                tempfile.TemporaryDirectory() as directory,
                patch.object(runtime, "LOG_FILE", Path(directory) / "bot.log"),
                patch.object(runtime, "setup_logging"),
                patch.object(runtime, "initialize_db", AsyncMock()) as initialize,
                patch.object(runtime, "run_telegram_runtime_once", AsyncMock(side_effect=error)) as run_once,
                patch.object(runtime, "notify_console"),
                self.assertLogs("src.main", level="ERROR"),
            ):
                with self.assertRaises(type(error)) as raised:
                    await runtime.main()
                self.assertIs(raised.exception, error)
                initialize.assert_awaited_once()
                run_once.assert_awaited_once()

    async def test_bootstrap_failure_closes_client_and_propagates(self):
        error = asyncio.TimeoutError("getMe unavailable")
        bot = SimpleNamespace(
            get_me=AsyncMock(side_effect=error),
            session=SimpleNamespace(close=AsyncMock()),
        )
        with (
            patch.object(runtime, "Bot", return_value=bot) as bot_factory,
            patch.object(runtime, "Dispatcher") as dispatcher_factory,
        ):
            with self.assertRaises(asyncio.TimeoutError) as raised:
                await runtime.run_telegram_runtime_once()

        self.assertIs(raised.exception, error)
        bot_factory.assert_called_once()
        dispatcher_factory.assert_not_called()
        bot.session.close.assert_awaited_once()

    async def test_failure_after_router_registration_cleans_up_without_retry(self):
        cancelled = set()

        async def background_job(name):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.add(name)

        error = asyncio.TimeoutError("deleteWebhook unavailable")

        async def fail_webhook(**kwargs):
            # Let both jobs start so their cancellation is observable.
            await asyncio.sleep(0)
            raise error

        bot = SimpleNamespace(
            get_me=AsyncMock(),
            set_my_commands=AsyncMock(),
            delete_webhook=AsyncMock(side_effect=fail_webhook),
            session=SimpleNamespace(close=AsyncMock()),
        )
        dispatcher = SimpleNamespace(include_router=MagicMock(), start_polling=AsyncMock())
        storage = object()
        router = object()
        with (
            patch.object(runtime, "Bot", return_value=bot) as bot_factory,
            patch.object(runtime, "MemoryStorage", return_value=storage),
            patch.object(runtime, "Dispatcher", return_value=dispatcher) as dispatcher_factory,
            patch.object(runtime, "build_application_router", return_value=router) as build_router,
            patch.object(runtime, "load_history_from_disk", AsyncMock()),
            patch.object(runtime, "trim_file_lines"),
            patch.object(runtime, "run_anti_spam_background_jobs", new=lambda **kwargs: background_job("anti_spam")),
            patch.object(runtime, "run_daily_quiz_background_jobs", new=lambda _: background_job("quiz")),
            patch.object(runtime, "get_tracked_chat_ids", return_value=(-100123,)),
            patch.object(runtime, "dump_history_to_disk", AsyncMock()) as dump_history,
        ):
            with self.assertRaises(asyncio.TimeoutError) as raised:
                await runtime.run_telegram_runtime_once()

        self.assertIs(raised.exception, error)
        self.assertEqual(cancelled, {"anti_spam", "quiz"})
        bot_factory.assert_called_once()
        dispatcher_factory.assert_called_once()
        build_router.assert_called_once()
        dispatcher.include_router.assert_called_once_with(router)
        self.assertFalse(bot.delete_webhook.await_args.kwargs.get("drop_pending_updates", False))
        command_scopes = {
            call.kwargs["scope"].type if "scope" in call.kwargs else "default": [
                item.command for item in call.args[0]
            ]
            for call in bot.set_my_commands.await_args_list
        }
        public_group_commands = ["about", "statusconv", "karma", "raiting", "debate_summary", "report"]
        self.assertEqual(
            command_scopes,
            {
                "default": ["multiagent"],
                "all_group_chats": public_group_commands,
                "all_chat_administrators": [*public_group_commands, "start", "help", "multiagent"],
            },
        )
        debate_command = next(
            cmd for cmd in bot.set_my_commands.await_args_list[1].args[0]
            if cmd.command == "debate_summary"
        )
        self.assertTrue(debate_command.is_ephemeral)
        self.assertEqual(debate_command.description, "Вызвать Бригадира на оценку чата")
        dispatcher.start_polling.assert_not_awaited()
        dump_history.assert_awaited_once_with(bot, storage, (-100123,))
        bot.session.close.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
