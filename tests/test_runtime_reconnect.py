import asyncio
import os
import unittest

from aiogram.utils.backoff import BackoffConfig

os.environ.setdefault("BOT_TOKEN", "123456:test-bot-token")
os.environ.setdefault("VOIDAI_API_KEY", "test-voidai-key")

from src.main import run_telegram_runtime_with_reconnect


class RuntimeReconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_retries_transient_telegram_runtime_failure(self):
        calls = 0
        sleeps: list[float] = []

        async def run_once():
            nonlocal calls
            calls += 1
            if calls == 1:
                raise asyncio.TimeoutError("network down")

        async def sleep(delay: float):
            sleeps.append(delay)

        with self.assertLogs("src.main", level="WARNING") as logs:
            await run_telegram_runtime_with_reconnect(
                run_once,
                sleep=sleep,
                backoff_config=BackoffConfig(
                    min_delay=0.01,
                    max_delay=0.02,
                    factor=1.1,
                    jitter=0.0,
                ),
            )

        self.assertEqual(calls, 2)
        self.assertEqual(sleeps, [0.01])
        self.assertIn("Telegram runtime connection failed", logs.output[0])

    async def test_non_transient_runtime_failure_is_fatal(self):
        calls = 0
        sleeps: list[float] = []

        async def run_once():
            nonlocal calls
            calls += 1
            raise RuntimeError("programming bug")

        async def sleep(delay: float):
            sleeps.append(delay)

        with self.assertRaisesRegex(RuntimeError, "programming bug"):
            await run_telegram_runtime_with_reconnect(
                run_once,
                sleep=sleep,
                backoff_config=BackoffConfig(
                    min_delay=0.01,
                    max_delay=0.02,
                    factor=1.1,
                    jitter=0.0,
                ),
            )

        self.assertEqual(calls, 1)
        self.assertEqual(sleeps, [])


if __name__ == "__main__":
    unittest.main()
