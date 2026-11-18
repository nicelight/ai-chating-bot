"""Exercise the native HTTP boundary without loading credentials or using the network."""

import asyncio
from contextlib import ExitStack
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import traceback
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp


PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEST_KEY = "sk-test-openai-boundary-only"


def load_module(name, relative_path):
    spec = importlib.util.spec_from_file_location(name, PROJECT_ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OpenAIProviderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.contexts = ExitStack()
        self.addCleanup(self.contexts.close)
        # Do not import the real config: it loads the operator's .env file.
        config = ModuleType("src.config")
        config.OPENAI_API_KEY = TEST_KEY
        config.OPENAI_MODEL = "gpt-6.2-sol"
        config.OPENAI_SPAM_MODEL = "gpt-6-luna"
        group_display = ModuleType("src.utils.group_display")
        group_display.resolve_group_display_name = AsyncMock(return_value="Test group")
        self.contexts.enter_context(patch.dict(sys.modules, {
            "src.config": config,
            "src.utils.group_display": group_display,
        }))
        self.provider = load_module(
            "_test_openai_boundary", "src/infrastructure/openai_api.py"
        )
        self.contexts.enter_context(patch.object(self.provider, "notify_console"))

    def mock_http(self, *, data=None, status=200, exception=None, json_exception=None):
        response = SimpleNamespace(
            status=status,
            reason="OK" if status == 200 else "Request failed",
            headers={"Content-Type": "application/json", "Content-Length": "123"},
            json=AsyncMock(return_value=data, side_effect=json_exception),
            text=AsyncMock(return_value=f"private response body containing {TEST_KEY}"),
        )
        request_context = MagicMock()
        request_context.__aenter__ = AsyncMock(
            return_value=response, side_effect=exception
        )
        request_context.__aexit__ = AsyncMock(return_value=False)
        session = MagicMock()
        session.post.return_value = request_context
        session_context = MagicMock()
        session_context.__aenter__ = AsyncMock(return_value=session)
        session_context.__aexit__ = AsyncMock(return_value=False)
        factory = self.contexts.enter_context(patch.object(
            self.provider.aiohttp, "ClientSession", return_value=session_context
        ))
        return response, session, factory

    async def request(self, model="gpt-6.2-sol"):
        return await self.provider.get_chat_completion(
            system_prompt="System instructions",
            content="Participant message",
            model=model,
            group_name="Test group",
        )

    def test_billing_suspension_accessor_is_read_only(self):
        self.assertFalse(self.provider.is_billing_suspended())
        with patch.object(self.provider, "_billing_failure_code", "credit_balance_exhausted"):
            self.assertTrue(self.provider.is_billing_suspended())
            self.assertEqual(self.provider._billing_failure_code, "credit_balance_exhausted")
        self.assertFalse(self.provider.is_billing_suspended())

    async def test_native_endpoint_credentials_models_and_prompt_roles(self):
        for model in ("gpt-6.2-sol", "gpt-6-luna", "custom-quiz-model"):
            with self.subTest(model=model):
                response, session, factory = self.mock_http(data={
                    "choices": [{"message": {"role": "assistant", "content": "Answer"}}]
                })
                self.assertEqual(await self.request(model), "Answer")
                session.post.assert_called_once_with(
                    "https://api.openai.com/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {TEST_KEY}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": "System instructions"},
                            {"role": "user", "content": "Participant message"},
                        ],
                    },
                )
                timeout = factory.call_args.kwargs["timeout"]
                self.assertEqual(timeout.total, 120)
                self.assertEqual(timeout.connect, 15)
                response.json.assert_awaited_once()

    async def test_malformed_and_empty_success_responses_are_provider_failures(self):
        invalid_responses = [
            None,
            [],
            {},
            {"choices": []},
            {"choices": [{}]},
            {"choices": [{"message": None}]},
            {"choices": [{"message": {}}]},
        ]
        for content in (None, "", " \n\t ", 42, [], {"text": "not assistant text"}):
            invalid_responses.append({"choices": [{"message": {"content": content}}]})
        for data in invalid_responses:
            with self.subTest(data=data):
                _, session, _ = self.mock_http(data=data)
                with self.assertRaises(self.provider.OpenAIProviderError):
                    await self.request()
                session.post.assert_called_once()

    async def test_invalid_json_is_a_provider_failure(self):
        self.mock_http(json_exception=json.JSONDecodeError("Invalid JSON", "<html>", 0))
        with self.assertRaises(self.provider.OpenAIProviderError):
            await self.request()

    async def test_http_errors_do_not_retry_or_log_credentials_and_response_body(self):
        for status in (401, 429, 500):
            with self.subTest(status=status):
                response, session, _ = self.mock_http(status=status)
                with self.assertLogs(self.provider.logger, level="ERROR") as captured:
                    with self.assertRaises(self.provider.OpenAIProviderError):
                        await self.request()
                output = "\n".join(captured.output)
                self.assertIn(str(status), output)
                self.assertNotIn(TEST_KEY, output)
                self.assertNotIn("private response body", output)
                self.assertNotIn("Participant message", output)
                response.text.assert_not_awaited()
                if status == 429:
                    response.json.assert_awaited_once()
                else:
                    response.json.assert_not_awaited()
                session.post.assert_called_once()

    async def test_timeout_and_connection_error_are_provider_failures_without_retry(self):
        for exc in (asyncio.TimeoutError(), aiohttp.ClientConnectionError("Disconnected")):
            with self.subTest(error=type(exc).__name__):
                _, session, _ = self.mock_http(exception=exc)
                with self.assertRaises(self.provider.OpenAIProviderError):
                    await self.request()
                session.post.assert_called_once()

    async def test_transport_error_details_are_not_exposed_in_logs_or_tracebacks(self):
        self.mock_http(exception=aiohttp.ClientConnectionError(f"Bearer {TEST_KEY}"))
        with self.assertLogs(self.provider.logger, level="ERROR") as captured:
            try:
                await self.request()
            except self.provider.OpenAIProviderError:
                formatted_traceback = traceback.format_exc()
            else:
                self.fail("Transport exception must become a provider failure")
        self.assertNotIn(TEST_KEY, "\n".join(captured.output))
        self.assertNotIn(TEST_KEY, formatted_traceback)

    async def test_billing_429_suspends_all_model_paths_without_more_http(self):
        billing_codes = (
            "credit_balance_exhausted", "organization_spend_limit_exceeded",
            "project_spend_limit_exceeded", "organization_usage_limit_exceeded",
            "insufficient_quota",
        )
        for code in billing_codes:
            with self.subTest(code=code), patch.object(self.provider, "_billing_failure_code", None):
                response, session, factory = self.mock_http(status=429, data={
                    "error": {"code": code, "message": f"private body {TEST_KEY}"}
                })
                with self.assertLogs(self.provider.logger, level="ERROR") as captured:
                    for model in ("gpt-6-luna", "gpt-6.2-sol", "custom-quiz-model"):
                        with self.assertRaises(self.provider.OpenAIProviderError):
                            await self.request(model)
                session.post.assert_called_once()
                factory.assert_called_once()
                response.json.assert_awaited_once()
                self.assertEqual(self.provider._billing_failure_code, code)
                output = "\n".join(captured.output)
                self.assertIn(code, output)
                self.assertNotIn(TEST_KEY, output)
                self.assertNotIn("private body", output)

    async def test_missing_error_code_with_insufficient_quota_type_suspends(self):
        _, session, _ = self.mock_http(status=429, data={
            "error": {"type": "insufficient_quota"}
        })
        for _ in range(2):
            with self.assertRaises(self.provider.OpenAIProviderError):
                await self.request()
        session.post.assert_called_once()

    async def test_pending_request_checks_billing_suspension_after_group_lookup(self):
        lookup_started = asyncio.Event()
        finish_lookup = asyncio.Event()

        async def resolve_group(group_name):
            if group_name == "Waiting group":
                lookup_started.set()
                await finish_lookup.wait()
            return group_name

        _, session, _ = self.mock_http(status=429, data={
            "error": {"code": "credit_balance_exhausted"}
        })
        with patch.object(self.provider, "resolve_group_display_name", side_effect=resolve_group):
            pending = asyncio.create_task(self.provider.get_chat_completion(
                system_prompt="System instructions", content="Pending request",
                model="gpt-6.2-sol", group_name="Waiting group",
            ))
            try:
                await asyncio.wait_for(lookup_started.wait(), timeout=1)
                # A different model's request exhausts credits while the first
                # request is still waiting for its group label.
                with self.assertRaises(self.provider.OpenAIProviderError):
                    await self.request("gpt-6-luna")
            finally:
                finish_lookup.set()
                with self.assertRaises(self.provider.OpenAIProviderError):
                    await asyncio.wait_for(pending, timeout=1)

        session.post.assert_called_once()
        self.assertEqual(session.post.call_args.kwargs["json"]["model"], "gpt-6-luna")

    async def test_other_rate_limits_and_untrusted_error_shapes_do_not_suspend(self):
        invalid_errors = [
            {"error": {"code": "rate_limit_exceeded"}},
            {"error": {"code": "rate_limit_exceeded", "type": "insufficient_quota"}},
            {"error": {"code": f"unexpected-{TEST_KEY}"}},
            {"error": {"code": ["insufficient_quota"]}},
            {"error": "insufficient_quota"},
            {"error": None},
            [],
            None,
        ]
        for data in invalid_errors:
            with self.subTest(data=data):
                response, session, _ = self.mock_http(status=429, data=data)
                with self.assertLogs(self.provider.logger, level="ERROR") as captured:
                    for _ in range(2):
                        with self.assertRaises(self.provider.OpenAIProviderError):
                            await self.request()
                self.assertEqual(session.post.call_count, 2)
                self.assertIsNone(self.provider._billing_failure_code)
                self.assertNotIn(TEST_KEY, "\n".join(captured.output))
                response.text.assert_not_awaited()

    async def test_invalid_json_rate_limit_does_not_suspend(self):
        _, session, _ = self.mock_http(
            status=429, json_exception=json.JSONDecodeError("Invalid JSON", "<html>", 0)
        )
        for _ in range(2):
            with self.assertRaises(self.provider.OpenAIProviderError):
                await self.request()
        self.assertEqual(session.post.call_count, 2)
        self.assertIsNone(self.provider._billing_failure_code)

    async def test_conversation_uses_main_model_and_returns_none_on_provider_failure(self):
        with patch.dict(sys.modules, {"src.infrastructure.openai_api": self.provider}):
            conversation = load_module(
                "_test_openai_conversation", "src/services/openai_api.py"
            )
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(conversation, "PROMPT_LOG_PATH", Path(temp_dir) / "prompt.md"):
                with patch.object(
                    conversation,
                    "get_chat_completion",
                    new=AsyncMock(return_value="Answer"),
                ) as complete:
                    self.assertEqual(
                        await conversation.get_llm_response("System", "Question", group_name="Group"),
                        "Answer",
                    )
                    complete.assert_awaited_once_with(
                        system_prompt="System", content="Question",
                        model="gpt-6.2-sol", group_name="Group",
                    )
                with patch.object(
                    conversation,
                    "get_chat_completion",
                    new=AsyncMock(side_effect=self.provider.OpenAIProviderError("Unavailable")),
                ):
                    self.assertIsNone(await conversation.get_llm_response("System", "Question"))


if __name__ == "__main__":
    unittest.main()
