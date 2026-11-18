"""Native DeepSeek boundary checks with fake credentials and no network access."""

import asyncio
from contextlib import ExitStack
import importlib.util
import json
from pathlib import Path
import sys
import traceback
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp


DEEPSEEK_KEY = "sk-test-deepseek-only"
OPENAI_KEY = "sk-test-openai-must-not-cross-provider"


class DeepSeekProviderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.contexts = ExitStack()
        self.addCleanup(self.contexts.close)
        self.config = ModuleType("src.config")
        self.config.DEEPSEEK_API_KEY = DEEPSEEK_KEY
        self.config.DEEPSEEK_MODEL = "deepseek-flash"
        self.config.OPENAI_API_KEY = OPENAI_KEY
        group_display = ModuleType("src.utils.group_display")
        group_display.resolve_group_display_name = AsyncMock(return_value="Test group")
        self.contexts.enter_context(patch.dict(sys.modules, {
            "src.config": self.config, "src.utils.group_display": group_display,
        }))
        path = Path(__file__).resolve().parents[1] / "src/infrastructure/deepseek_api.py"
        spec = importlib.util.spec_from_file_location("_test_deepseek_boundary", path)
        self.provider = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.provider)
        self.contexts.enter_context(patch.object(self.provider, "notify_console"))

    def mock_http(self, *, status=200, data=None, exception=None, json_exception=None):
        response = SimpleNamespace(
            status=status,
            reason=f"untrusted metadata {DEEPSEEK_KEY}",
            headers={"Content-Type": "application/json"},
            json=AsyncMock(return_value=data, side_effect=json_exception),
            text=AsyncMock(return_value=f"untrusted body {DEEPSEEK_KEY}"),
        )
        request_context = MagicMock()
        request_context.__aenter__ = AsyncMock(return_value=response, side_effect=exception)
        request_context.__aexit__ = AsyncMock(return_value=False)
        session = MagicMock()
        session.post.return_value = request_context
        session_context = MagicMock()
        session_context.__aenter__ = AsyncMock(return_value=session)
        session_context.__aexit__ = AsyncMock(return_value=False)
        factory = self.contexts.enter_context(patch.object(
            self.provider.aiohttp, "ClientSession", return_value=session_context,
        ))
        return response, session, factory

    async def request(self, model="deepseek-flash"):
        return await self.provider.get_chat_completion(
            system_prompt="Slot B instructions", content="Participant question",
            model=model, group_name="Test group",
        )

    async def test_deepseek_endpoint_uses_only_its_own_key_and_preserves_prompts(self):
        self.assertTrue(self.provider.is_configured())
        for model in ("deepseek-flash", "custom-deepseek-model"):
            with self.subTest(model=model):
                _, session, factory = self.mock_http(data={
                    "choices": [{"message": {"content": "Answer B"}}],
                })
                self.assertEqual(await self.request(model), "Answer B")
                session.post.assert_called_once_with(
                    "https://api.deepseek.com/chat/completions",
                    headers={
                        "Authorization": f"Bearer {DEEPSEEK_KEY}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": "Slot B instructions"},
                            {"role": "user", "content": "Participant question"},
                        ],
                    },
                )
                self.assertNotIn(OPENAI_KEY, repr(session.post.call_args))
                timeout = factory.call_args.kwargs["timeout"]
                self.assertEqual((timeout.total, timeout.connect, timeout.sock_read), (120, 15, 120))

    async def test_missing_or_blank_key_never_uses_openai_key_or_creates_session(self):
        _, session, factory = self.mock_http()
        for key in ("", " \t "):
            with self.subTest(key=key), patch.object(self.config, "DEEPSEEK_API_KEY", key):
                self.assertFalse(self.provider.is_configured())
                with self.assertRaisesRegex(self.provider.DeepSeekProviderError, "not configured"):
                    await self.request()
        session.post.assert_not_called()
        factory.assert_not_called()

    async def test_empty_or_malformed_completion_is_a_typed_failure(self):
        invalid = [None, [], {}, {"choices": []}, {"choices": [{}]},
                   {"choices": [{"message": None}]}]
        for answer in (None, "", " \n ", 123, [], {"text": "bad shape"}):
            invalid.append({"choices": [{"message": {"content": answer}}]})
        for data in invalid:
            with self.subTest(data=data):
                _, session, _ = self.mock_http(data=data)
                with self.assertRaises(self.provider.DeepSeekProviderError):
                    await self.request()
                session.post.assert_called_once()
                self.assertFalse(self.provider._billing_suspended)

    async def test_invalid_json_is_a_typed_failure_without_raw_details(self):
        self.mock_http(json_exception=json.JSONDecodeError(DEEPSEEK_KEY, "<html>", 0))
        with self.assertLogs(self.provider.logger, level="ERROR") as captured:
            with self.assertRaises(self.provider.DeepSeekProviderError):
                await self.request()
        self.assertNotIn(DEEPSEEK_KEY, "\n".join(captured.output))

    async def test_http_failures_do_not_log_body_headers_or_credentials(self):
        for status in (401, 429, 500):
            with self.subTest(status=status):
                response, session, _ = self.mock_http(status=status)
                with self.assertLogs(self.provider.logger, level="ERROR") as captured:
                    # Each explicit call is allowed; there is no retry or latch.
                    for _ in range(2):
                        with self.assertRaises(self.provider.DeepSeekProviderError):
                            await self.request()
                self.assertEqual(session.post.call_count, 2)
                self.assertFalse(self.provider._billing_suspended)
                response.json.assert_not_awaited()
                response.text.assert_not_awaited()
                output = "\n".join(captured.output)
                self.assertIn(str(status), output)
                for secret in (DEEPSEEK_KEY, OPENAI_KEY, "untrusted", "Participant question"):
                    self.assertNotIn(secret, output)

    async def test_http_402_suspends_future_deepseek_requests(self):
        response, session, factory = self.mock_http(status=402)
        with self.assertLogs(self.provider.logger, level="ERROR") as captured:
            for model in ("deepseek-flash", "another-deepseek-model"):
                with self.assertRaises(self.provider.DeepSeekProviderError):
                    await self.request(model)
        self.assertTrue(self.provider._billing_suspended)
        session.post.assert_called_once()
        factory.assert_called_once()
        response.text.assert_not_awaited()
        response.json.assert_not_awaited()
        self.assertIn("402", "\n".join(captured.output))
        self.assertNotIn(DEEPSEEK_KEY, "\n".join(captured.output))

    async def test_pending_request_rechecks_suspension_after_await(self):
        lookup_started = asyncio.Event()
        finish_lookup = asyncio.Event()

        async def resolve_group(group_name):
            if group_name == "Waiting group":
                lookup_started.set()
                await finish_lookup.wait()
            return group_name

        _, session, _ = self.mock_http(status=402)
        with patch.object(self.provider, "resolve_group_display_name", side_effect=resolve_group):
            pending = asyncio.create_task(self.provider.get_chat_completion(
                system_prompt="System", content="Pending",
                model="deepseek-flash", group_name="Waiting group",
            ))
            try:
                await asyncio.wait_for(lookup_started.wait(), timeout=1)
                with self.assertRaises(self.provider.DeepSeekProviderError):
                    await self.request()
            finally:
                finish_lookup.set()
                with self.assertRaises(self.provider.DeepSeekProviderError):
                    await asyncio.wait_for(pending, timeout=1)
        session.post.assert_called_once()

    async def test_network_failures_never_retry_latch_or_expose_exception_secrets(self):
        for exception in (asyncio.TimeoutError(DEEPSEEK_KEY),
                          aiohttp.ClientConnectionError(f"Bearer {DEEPSEEK_KEY}")):
            with self.subTest(exception=type(exception).__name__):
                _, session, _ = self.mock_http(exception=exception)
                with self.assertLogs(self.provider.logger, level="ERROR") as captured:
                    try:
                        await self.request()
                    except self.provider.DeepSeekProviderError:
                        formatted_traceback = traceback.format_exc()
                    else:
                        self.fail("Expected typed provider error")
                session.post.assert_called_once()
                self.assertFalse(self.provider._billing_suspended)
                self.assertNotIn(DEEPSEEK_KEY, "\n".join(captured.output))
                self.assertNotIn(DEEPSEEK_KEY, formatted_traceback)


if __name__ == "__main__":
    unittest.main()
