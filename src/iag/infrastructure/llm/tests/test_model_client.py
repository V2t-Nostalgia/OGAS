#!/usr/bin/env python3
"""Contract tests for OpenAI, Anthropic, and raw HTTP LLM transports."""

from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any

import httpx
import httpx2
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI

from iag.infrastructure.llm.anthropic_adapter import anthropic_message_body
from iag.infrastructure.llm.model_client import (
    LLMPartialResponseError,
    _run_async_from_sync,
    async_chat_completion_message,
    chat_completion_body,
)
from iag.infrastructure.llm.model_pool import ModelEndpoint
from iag.infrastructure.llm.providers import (
    AnthropicSDKTransport,
    OpenAISDKTransport,
    RawHTTPTransport,
    resolve_api_key,
    transport_from_endpoint,
)


def base_endpoint(**overrides: Any) -> ModelEndpoint:
    value: dict[str, Any] = {
        "endpoint_id": "test-endpoint",
        "model": "test-model",
        "model_transport": "openai_sdk",
        "provider": "chat_completions_compatible",
        "base_url": "https://model.example/v1",
        "supports_reasoning": True,
        "model_context_window_tokens": 64_000,
        "auth_mode": "bearer",
        "api_key": "test-secret",
        "max_output_tokens": 8_000,
        "priority": 0,
        "enabled": True,
        "supports_tools": True,
        "chat_completions_path": "/chat/completions",
        "responses_path": "/responses",
        "timeout_seconds": 30,
        "sdk_max_retries": 0,
    }
    value.update(overrides)
    return ModelEndpoint.model_validate(value)


def base_options(**overrides: Any) -> dict[str, Any]:
    value = {"temperature": 0.2, "request_body_overrides": {}}
    value.update(overrides)
    return value


def anthropic_endpoint(**overrides: Any) -> ModelEndpoint:
    value = base_endpoint().model_dump(mode="python")
    value.update(
        {
            "model_transport": "anthropic_sdk",
            "provider": "anthropic_messages_compatible",
            "base_url": "https://api.anthropic.com",
            "model": "claude-test",
            "messages_path": "/v1/messages",
            "models_path": "/v1/models",
            "api_key_header": "x-api-key",
            "api_key_prefix": "",
            "extra_headers": {"anthropic-version": "2023-06-01"},
        }
    )
    value.update(overrides)
    return ModelEndpoint.model_validate(value)


class RequestBudgetTests(unittest.TestCase):
    def test_chat_reserves_output_and_counts_tools_in_input(self) -> None:
        messages = [{"role": "user", "content": "Summarize the current situation."}]
        small = base_endpoint(model_context_window_tokens=128, max_output_tokens=64)
        bigger = base_endpoint(model_context_window_tokens=1200, max_output_tokens=64)
        tools = [{"type": "function", "function": {
            "name": "example", "description": "a game observation " * 18,
            "parameters": {"type": "object"},
        }}]
        self.assertEqual(chat_completion_body(small, messages)["max_tokens"], 64)
        with self.assertRaisesRegex(ValueError, "endpoint allows 64"):
            chat_completion_body(small, messages, tools=tools)
        self.assertEqual(chat_completion_body(bigger, messages, tools=tools)["tools"], tools)
        cap = bigger.model_copy(update={"max_input_tokens": 64})
        with self.assertRaisesRegex(ValueError, "endpoint allows 64"):
            chat_completion_body(cap, messages, tools=tools)

    def test_other_transports_enforce_input_cap_before_io(self) -> None:
        messages = [{"role": "user", "content": "long request " * 100}]
        endpoints = (base_endpoint(provider="responses_compatible", max_input_tokens=32),
                     anthropic_endpoint(max_input_tokens=32))
        for endpoint in endpoints:
            with self.subTest(endpoint=endpoint.provider):
                with self.assertRaisesRegex(ValueError, "endpoint allows 32"):
                    asyncio.run(async_chat_completion_message(endpoint, messages, transport=object()))


class ApiKeyResolutionTests(unittest.TestCase):
    def test_endpoint_key_is_unwrapped(self) -> None:
        endpoint = ModelEndpoint(
            model="test-model",
            model_transport="openai_sdk",
            provider="chat_completions_compatible",
            base_url="https://model.example/v1",
            supports_reasoning=True,
            model_context_window_tokens=64_000,
            auth_mode="bearer",
            api_key="endpoint-secret",
            endpoint_id="test-endpoint",
            max_output_tokens=8_000,
            priority=0,
            enabled=True,
            supports_tools=True,
        )

        self.assertEqual(resolve_api_key(endpoint), "endpoint-secret")

    def test_anthropic_sdk_rejects_non_native_messages_path(self) -> None:
        with self.assertRaisesRegex(ValueError, "/v1/messages"):
            anthropic_endpoint(messages_path="/messages")


class StubTransport:
    def __init__(self, response: dict[str, Any]) -> None:
        self.response = response
        self.chat_calls: list[dict[str, Any]] = []
        self.response_calls: list[dict[str, Any]] = []

    async def create_chat_completion(
        self,
        endpoint: ModelEndpoint,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        self.chat_calls.append(body)
        return self.response

    async def create_response(
        self,
        endpoint: ModelEndpoint,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        self.response_calls.append(body)
        return self.response


class ModelClientTests(unittest.IsolatedAsyncioTestCase):
    def test_chat_output_budget_defaults_and_explicit_limits(self) -> None:
        endpoint = base_endpoint()
        self.assertEqual(chat_completion_body(endpoint, [])["max_tokens"], 8000)
        for key in ("max_tokens", "max_completion_tokens"):
            for options in ({key: 128}, {"request_body_overrides": {key: 128}}):
                with self.subTest(options=options):
                    body = chat_completion_body(endpoint, [], request_options=options)
                    self.assertEqual(body[key], 128)
                    self.assertEqual(set(body) & {"max_tokens", "max_completion_tokens"}, {key})
        for value in (None, 0, -1, True, 1.5, "128", 8001):
            with self.subTest(value=value), self.assertRaises(ValueError):
                chat_completion_body(endpoint, [], request_options={"max_tokens": value})
        with self.assertRaises(ValueError):
            chat_completion_body(endpoint, [], request_options={
                "max_tokens": 16, "request_body_overrides": {"max_completion_tokens": 16},
            })

    async def test_chat_budget_and_truncation_metadata_survive_sdk_wire(self) -> None:
        observed = {}

        def handler(request: httpx.Request) -> httpx.Response:
            observed.update(json.loads(request.content))
            return httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": '{"actions":[]}'},
                             "finish_reason": "length"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 16, "total_tokens": 26},
            })

        def factory(**kwargs: Any) -> AsyncOpenAI:
            return AsyncOpenAI(**kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

        message = await async_chat_completion_message(base_endpoint(), [],
            request_options={"max_tokens": 16}, transport=OpenAISDKTransport(factory))
        self.assertEqual(observed["max_tokens"], 16)
        self.assertEqual(message["finish_reason"], "length")
        self.assertEqual(message["usage"]["completion_tokens"], 16)
        replay = chat_completion_body(base_endpoint(), [message])["messages"][0]
        self.assertNotIn("finish_reason", replay)
        self.assertNotIn("usage", replay)

    async def test_anthropic_tool_history_and_schema_are_native(self) -> None:
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "inspect_empire_state",
                    "description": "Read state.",
                    "parameters": {
                        "type": "object",
                        "properties": {"fresh": {"type": "boolean"}},
                    },
                },
            }
        ]
        body = anthropic_message_body(
            anthropic_endpoint(),
            [
                {"role": "system", "content": "govern safely"},
                {"role": "user", "content": "inspect"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "toolu_1",
                            "type": "function",
                            "function": {
                                "name": "inspect_empire_state",
                                "arguments": '{"fresh":true}',
                            },
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "toolu_1",
                    "content": '{"date":"2200.01.01"}',
                },
            ],
            request_options=base_options(),
            tools=tools,
        )

        self.assertEqual(
            [block["text"] for block in body["system"]],
            ["govern safely"],
        )
        self.assertEqual(
            body["system"][-1].get("cache_control"),
            {"type": "ephemeral"},
        )
        self.assertEqual(
            [item["role"] for item in body["messages"]],
            ["user", "assistant", "user"],
        )
        self.assertEqual(
            body["messages"][1]["content"][0],
            {
                "type": "tool_use",
                "id": "toolu_1",
                "name": "inspect_empire_state",
                "input": {"fresh": True},
            },
        )
        self.assertEqual(
            body["messages"][2]["content"][0]["tool_use_id"],
            "toolu_1",
        )
        self.assertEqual(
            body["tools"][0]["input_schema"],
            tools[0]["function"]["parameters"],
        )
        self.assertEqual(body["tool_choice"], {"type": "auto"})

    async def test_anthropic_sdk_normalizes_text_and_tool_use(self) -> None:
        observed: dict[str, Any] = {}

        class FakeMessages:
            async def create(self, **kwargs: Any) -> dict[str, Any]:
                observed["body"] = kwargs
                return {
                    "id": "msg_1",
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": "checking"},
                        {
                            "type": "tool_use",
                            "id": "toolu_1",
                            "name": "inspect_empire_state",
                            "input": {"fresh": True},
                        },
                    ],
                }

        class FakeClient:
            def __init__(self) -> None:
                self.messages = FakeMessages()

            async def close(self) -> None:
                observed["closed"] = True

        def client_factory(**kwargs: Any) -> FakeClient:
            observed["client"] = kwargs
            return FakeClient()

        message = await async_chat_completion_message(
            anthropic_endpoint(),
            [{"role": "user", "content": "inspect"}],
            request_options=base_options(),
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "inspect_empire_state",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ],
            transport=AnthropicSDKTransport(client_factory),
        )

        self.assertEqual(observed["client"]["api_key"], "test-secret")
        self.assertEqual(observed["client"]["base_url"], "https://api.anthropic.com")
        self.assertEqual(observed["body"]["model"], "claude-test")
        self.assertEqual(message["content"], "checking")
        self.assertEqual(
            message["tool_calls"][0]["function"],
            {
                "name": "inspect_empire_state",
                "arguments": '{"fresh":true}',
            },
        )
        self.assertTrue(observed["closed"])

    async def test_anthropic_thinking_signature_is_replayed_but_not_sent_to_openai(
        self,
    ) -> None:
        class ThinkingTransport(StubTransport):
            async def create_anthropic_message(
                self,
                endpoint: ModelEndpoint,
                body: dict[str, Any],
            ) -> dict[str, Any]:
                return {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "thinking",
                            "thinking": "private",
                            "signature": "signed-thinking",
                        },
                        {
                            "type": "tool_use",
                            "id": "toolu_1",
                            "name": "inspect_empire_state",
                            "input": {},
                        },
                    ],
                }

        assistant = await async_chat_completion_message(
            anthropic_endpoint(),
            [{"role": "user", "content": "inspect"}],
            transport=ThinkingTransport({}),
        )
        replay = anthropic_message_body(
            anthropic_endpoint(),
            [
                {"role": "user", "content": "inspect"},
                assistant,
                {
                    "role": "tool",
                    "tool_call_id": "toolu_1",
                    "content": "{}",
                },
            ],
        )
        openai = chat_completion_body(
            base_endpoint(),
            [
                {"role": "user", "content": "inspect"},
                assistant,
            ],
        )

        self.assertEqual(
            replay["messages"][1]["content"][0]["signature"],
            "signed-thinking",
        )
        self.assertNotIn("anthropic_content", openai["messages"][1])

    async def test_real_anthropic_sdk_uses_single_v1_path(self) -> None:
        observed: dict[str, Any] = {}

        def handler(request: Any) -> Any:
            observed["url"] = str(request.url)
            observed["api_key"] = request.headers.get("x-api-key")
            observed["body"] = json.loads(request.content)
            return httpx2.Response(
                200,
                json={
                    "id": "msg_test",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-test",
                    "content": [
                        {"type": "text", "text": "checking"},
                        {
                            "type": "tool_use",
                            "id": "toolu_2",
                            "name": "inspect",
                            "input": {},
                        },
                    ],
                    "stop_reason": "tool_use",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            )

        def client_factory(**kwargs: Any) -> AsyncAnthropic:
            return AsyncAnthropic(
                **kwargs,
                http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
            )

        message = await async_chat_completion_message(
            anthropic_endpoint(),
            [{"role": "user", "content": "hello"}],
            request_options=base_options(),
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "inspect",
                        "description": "Inspect state.",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ],
            transport=AnthropicSDKTransport(client_factory),
        )

        self.assertEqual(observed["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(observed["api_key"], "test-secret")
        self.assertEqual(observed["body"]["temperature"], 0.2)
        self.assertEqual(observed["body"]["tools"][0]["name"], "inspect")
        self.assertEqual(message["content"], "checking")
        self.assertEqual(message["tool_calls"][0]["function"]["name"], "inspect")

    async def test_anthropic_sdk_streams_only_visible_text(self) -> None:
        class FakeStream:
            @property
            def text_stream(self) -> Any:
                async def chunks() -> Any:
                    yield "first "
                    yield "second"

                return chunks()

            async def get_final_message(self) -> dict[str, Any]:
                return {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "first second"}],
                }

        class FakeManager:
            async def __aenter__(self) -> FakeStream:
                return FakeStream()

            async def __aexit__(self, *_args: object) -> None:
                return None

        class FakeMessages:
            def stream(self, **_kwargs: Any) -> FakeManager:
                return FakeManager()

        class FakeClient:
            messages = FakeMessages()

            async def close(self) -> None:
                return None

        visible: list[str] = []
        message = await async_chat_completion_message(
            anthropic_endpoint(),
            [{"role": "user", "content": "hello"}],
            transport=AnthropicSDKTransport(lambda **_kwargs: FakeClient()),
            visible_delta_callback=visible.append,
        )

        self.assertEqual(visible, ["first ", "second"])
        self.assertEqual(message["content"], "first second")

    async def test_stream_callback_receives_visible_content_only(self) -> None:
        class StreamingTransport(StubTransport):
            async def create_chat_completion_stream(
                self,
                endpoint: ModelEndpoint,
                body: dict[str, Any],
                visible_delta_callback: Any,
            ) -> dict[str, Any]:
                visible_delta_callback("first ")
                visible_delta_callback("second")
                return {
                    "role": "assistant",
                    "content": "first second",
                    "reasoning_content": "private",
                }

        visible: list[str] = []
        message = await async_chat_completion_message(
            base_endpoint(),
            [{"role": "user", "content": "hello"}],
            transport=StreamingTransport({}),
            visible_delta_callback=visible.append,
        )

        self.assertEqual(visible, ["first ", "second"])
        self.assertEqual(message["content"], "first second")
        self.assertEqual(message["reasoning_content"], "private")

    async def test_partial_stream_failure_is_marked_unsafe_to_replay(self) -> None:
        class BrokenStreamingTransport(StubTransport):
            async def create_chat_completion_stream(
                self,
                endpoint: ModelEndpoint,
                body: dict[str, Any],
                visible_delta_callback: Any,
            ) -> dict[str, Any]:
                visible_delta_callback("already visible")
                raise ConnectionError("stream ended")

        with self.assertRaises(LLMPartialResponseError):
            await async_chat_completion_message(
                base_endpoint(),
                [{"role": "user", "content": "hello"}],
                transport=BrokenStreamingTransport({}),
                visible_delta_callback=lambda _delta: None,
            )

    async def test_sdk_preserves_deepseek_reasoning_and_tool_calls(self) -> None:
        observed: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            observed["url"] = str(request.url)
            observed["authorization"] = request.headers.get("authorization")
            observed["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                json={
                    "id": "completion-1",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "deepseek-test",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "reasoning_content": "internal reasoning",
                                "tool_calls": [
                                    {
                                        "id": "call-1",
                                        "type": "function",
                                        "function": {
                                            "name": "inspect_empire_state",
                                            "arguments": "{}",
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 1,
                        "completion_tokens": 1,
                        "total_tokens": 2,
                    },
                },
            )

        def client_factory(**kwargs: Any) -> AsyncOpenAI:
            return AsyncOpenAI(
                **kwargs,
                http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            )

        endpoint = base_endpoint()
        options = base_options(
            thinking={"type": "enabled"},
            reasoning_effort="max",
            request_body_overrides={"top_p": 0.9},
        )
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "inspect_empire_state",
                    "description": "Read state.",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ]
        message = await async_chat_completion_message(
            endpoint,
            [{"role": "user", "content": "inspect"}],
            request_options=options,
            tools=tools,
            transport=OpenAISDKTransport(client_factory),
        )

        self.assertEqual(observed["url"], "https://model.example/v1/chat/completions")
        self.assertEqual(observed["authorization"], "Bearer test-secret")
        self.assertEqual(observed["body"]["thinking"], {"type": "enabled"})
        self.assertEqual(observed["body"]["top_p"], 0.9)
        self.assertNotIn("temperature", observed["body"])
        self.assertEqual(message["reasoning_content"], "internal reasoning")
        self.assertEqual(
            message["tool_calls"][0]["function"]["name"],
            "inspect_empire_state",
        )

    async def test_responses_tool_roundtrip_preserves_reasoning_and_call_identity(
        self,
    ) -> None:
        output = [
            {
                "id": "rs-1",
                "type": "reasoning",
                "summary": [],
                "encrypted_content": "opaque-fixture",
            },
            {
                "id": "fc-1",
                "type": "function_call",
                "call_id": "call-1",
                "name": "observe_empire",
                "arguments": "{}",
            },
        ]
        transport = StubTransport({"status": "completed", "output": output})
        endpoint = base_endpoint(provider="responses_compatible")
        first = await async_chat_completion_message(
            endpoint,
            [
                {"role": "system", "content": "Scoped empire"},
                {"role": "user", "content": "Observe"},
            ],
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "observe_empire",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ],
            request_options={"reasoning_effort": "low"},
            transport=transport,
        )
        self.assertEqual(first["tool_calls"][0]["id"], "call-1")
        body = transport.response_calls[0]
        self.assertEqual(body["tools"][0]["name"], "observe_empire")
        self.assertFalse(body["tools"][0]["strict"])
        self.assertFalse(body["store"])
        self.assertEqual(body["reasoning"], {"effort": "low"})
        await async_chat_completion_message(
            endpoint,
            [
                {"role": "user", "content": "Observe"},
                first,
                {
                    "role": "tool",
                    "tool_call_id": "call-1",
                    "content": '{"country_id":7}',
                },
            ],
            transport=transport,
        )
        replay = transport.response_calls[1]["input"]
        self.assertEqual(replay[1:3], output)
        self.assertEqual(
            replay[3],
            {
                "type": "function_call_output",
                "call_id": "call-1",
                "output": '{"country_id":7}',
            },
        )
        self.assertEqual(len(replay), 4)

    async def test_responses_incomplete_output_is_not_a_successful_plan(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            await async_chat_completion_message(
                base_endpoint(provider="responses_compatible"),
                [{"role": "user", "content": "Observe"}],
                transport=StubTransport(
                    {"status": "incomplete", "output_text": '{"actions":[]}'}
                ),
            )

    async def test_raw_http_transport_uses_exact_configured_endpoint(self) -> None:
        observed: dict[str, Any] = {}

        def post_function(
            url: str,
            headers: dict[str, str],
            body: dict[str, Any],
            timeout: int,
        ) -> dict[str, Any]:
            observed.update(
                url=url,
                headers=headers,
                body=body,
                timeout=timeout,
            )
            return {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}

        endpoint = base_endpoint(
            model_transport="raw_http",
            base_url="http://local.example/api",
            chat_completions_path="/custom/generate",
            auth_mode="none",
            api_key=None,
        )
        raw = await RawHTTPTransport(post_function).create_chat_completion(
            endpoint,
            {"model": "test-model", "messages": []},
        )
        self.assertEqual(observed["url"], "http://local.example/api/custom/generate")
        self.assertNotIn("Authorization", observed["headers"])
        self.assertEqual(raw["choices"][0]["message"]["content"], "ok")

    async def test_sdk_rejects_arbitrary_path_instead_of_silent_fallback(self) -> None:
        endpoint = base_endpoint(chat_completions_path="/custom/generate")
        with self.assertRaisesRegex(ValueError, "use 'raw_http'"):
            await OpenAISDKTransport().create_chat_completion(
                endpoint,
                {"model": "test-model", "messages": []},
            )

    def test_transport_selection_is_explicit(self) -> None:
        self.assertIsInstance(
            transport_from_endpoint(base_endpoint()),
            OpenAISDKTransport,
        )
        self.assertIsInstance(
            transport_from_endpoint(anthropic_endpoint()),
            AnthropicSDKTransport,
        )
        self.assertIsInstance(
            transport_from_endpoint(base_endpoint(model_transport="raw_http")),
            RawHTTPTransport,
        )
        invalid = base_endpoint().model_copy(
            update={"model_transport": "automatic_fallback"}
        )
        with self.assertRaisesRegex(ValueError, "Unsupported model_transport"):
            transport_from_endpoint(invalid)

    def test_provider_overrides_are_sent_outside_protocol_fields(self) -> None:
        body = chat_completion_body(
            base_endpoint(),
            [{"role": "user", "content": "hello"}],
            request_options=base_options(request_body_overrides={"top_p": 0.8}),
        )
        self.assertEqual(body["top_p"], 0.8)
        self.assertEqual(body["temperature"], 0.2)

    async def test_sync_bridge_is_safe_inside_an_existing_event_loop(self) -> None:
        self.assertEqual(
            _run_async_from_sync(asyncio.sleep(0, result="ok")),
            "ok",
        )


if __name__ == "__main__":
    unittest.main()


def test_prefix_annotation_preserves_system_text_and_merged_user_messages():
    history = [{"role": "system", "content": "policy"}, {"role": "system", "content": "state"},
               {"role": "user", "content": "first"}, {"role": "user", "content": "second"}]
    endpoint = anthropic_endpoint()
    marked = anthropic_message_body(endpoint, history, request_options={"stable_prefix_messages": 1})
    assert "\n\n".join(block["text"] for block in marked["system"]) == "policy\n\nstate"
    # The stable-prefix boundary and the rolling system-end marker both land in the system.
    assert [block.get("cache_control") for block in marked["system"]] == [{"type": "ephemeral"}, {"type": "ephemeral"}]
    marked = anthropic_message_body(endpoint, history, request_options={"stable_prefix_messages": 3})
    first, second = marked["messages"][1]["content"] if len(marked["messages"]) > 1 else (None, None)
    # Adjacent same-role messages merge; the stable boundary marks the end of the prefix
    # and the rolling marker marks the end of the final message.
    merged = marked["messages"][-1]["content"]
    assert [block.get("cache_control") for block in merged].count({"type": "ephemeral"}) >= 2
    assert merged[-1].get("cache_control") == {"type": "ephemeral"}
    assert all(block.get("type") == "text" for block in merged)
    assert [block["text"] for block in merged] == ["first", "second"]
    assert chat_completion_body(base_endpoint(), history, request_options={"stable_prefix_messages": 3}) == chat_completion_body(base_endpoint(), history)


def test_rolling_cache_markers_cover_tools_system_and_last_message():
    history = [
        {"role": "system", "content": "policy"},
        {"role": "user", "content": "first"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "toolu_9", "type": "function",
                 "function": {"name": "inspect", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "toolu_9", "content": '{"ok":true}'},
    ]
    tools = [
        {"type": "function", "function": {
            "name": "inspect", "description": "d",
            "parameters": {"type": "object", "properties": {}}}},
        {"type": "function", "function": {
            "name": "act", "description": "d",
            "parameters": {"type": "object", "properties": {}}}},
    ]
    body = anthropic_message_body(anthropic_endpoint(), history, tools=tools)
    # Tool table end carries the first marker.
    assert body["tools"][-1].get("cache_control") == {"type": "ephemeral"}
    assert body["tools"][0].get("cache_control") is None
    # The system prompt end carries the second marker.
    assert isinstance(body["system"], list)
    assert body["system"][-1].get("cache_control") == {"type": "ephemeral"}
    # The final message (the tool result user block) carries the rolling marker.
    last_message = body["messages"][-1]
    assert last_message["role"] == "user"
    assert last_message["content"][-1].get("cache_control") == {"type": "ephemeral"}
    assert last_message["content"][-1]["type"] == "tool_result"
    # No stray markers in earlier messages.
    for message in body["messages"][:-1]:
        for block in message["content"]:
            assert block.get("cache_control") is None


def test_rolling_marker_skips_trailing_thinking_blocks():
    history = [
        {"role": "system", "content": "policy"},
        {"role": "user", "content": "again"},
        {
            "role": "assistant",
            "content": "",
            "anthropic_content": [
                {"type": "thinking", "thinking": "hmm", "signature": "sig"},
                {"type": "text", "text": "working"},
                {"type": "thinking", "thinking": "more", "signature": "sig2"},
            ],
        },
    ]
    body = anthropic_message_body(anthropic_endpoint(), history)
    blocks = body["messages"][-1]["content"]
    by_index = {index: block.get("cache_control") for index, block in enumerate(blocks)}
    assert by_index[1] == {"type": "ephemeral"}  # last cacheable text block
    assert by_index[2] is None  # trailing thinking stays unmarked


def test_cache_meter_keeps_reported_zero_distinct_from_missing():
    class Transport:
        async def create_chat_completion(self, endpoint, body):
            return {"choices": [{"message": {"content": "ok"}}], "usage": self.usage}

    transport = Transport()
    for usage, expected in [({}, None), ({"prompt_tokens_details": {"cached_tokens": 0}}, 0),
                            ({"prompt_tokens_details": {"cached_tokens": 128}, "total_tokens": 200}, 128)]:
        transport.usage = usage
        result = asyncio.run(async_chat_completion_message(base_endpoint(), [], transport=transport))
        assert result["usage"].get("cached_input_tokens") == expected
        assert {k:v for k,v in result["usage"].items() if k != "cached_input_tokens"} == usage


def test_default_ca_context_reuse_respects_explicit_trust_and_bundle_updates(tmp_path, monkeypatch):
    from iag.infrastructure.llm import providers

    bundle = tmp_path / "test-ca.pem"
    bundle.write_bytes(b"first")
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.setattr(providers.certifi, "where", lambda: str(bundle))
    monkeypatch.setattr(providers.ssl, "create_default_context", lambda **kwargs: object())
    first = providers._default_tls_context(AsyncOpenAI)
    assert providers._default_tls_context(AsyncOpenAI) is first
    bundle.write_bytes(b"replacement")
    assert providers._default_tls_context(AsyncOpenAI) is not first
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    assert providers._default_tls_context(AsyncOpenAI) is None

def test_role_client_reuse_is_scoped_to_route_and_released_on_error(monkeypatch):
    import pytest
    from iag.infrastructure.llm import providers
    from iag.infrastructure.llm.model_client import chat_completion_message, role_request_session

    clients = []
    headers = []
    async def handler(request):
        headers.append((request.headers["authorization"], request.headers.get("cookie")))
        return httpx.Response(200, headers={"set-cookie": "session=from-last-reply"}, json={
            "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
        })

    def http_client(**kwargs):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        clients.append(client)
        return client

    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    monkeypatch.setattr(providers, "CompletionsHTTPClient", http_client)
    with pytest.raises(ValueError, match="role failed"), role_request_session():
        for key in ("first", "first", "second"):
            chat_completion_message(base_endpoint(api_key=key), [{"role": "user", "content": "test"}])
        assert len(clients) == 2
        raise ValueError("role failed")
    assert all(client.is_closed for client in clients)
    assert headers == [("Bearer first", None), ("Bearer first", None), ("Bearer second", None)]
