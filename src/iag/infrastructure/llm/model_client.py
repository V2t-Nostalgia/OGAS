#!/usr/bin/env python3
"""Provider-neutral JSON LLM client used by the IAG planner."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from contextvars import copy_context
from typing import Any, TypeVar

from iag.applications.economy_governance.planner import SYSTEM_PROMPT
from iag.infrastructure.llm.anthropic_adapter import (
    anthropic_message_body,
    anthropic_message_to_assistant,
)
from iag.infrastructure.llm.model_pool import ModelEndpoint
from iag.infrastructure.llm.request_session import current_role_session, role_request_session
from iag.infrastructure.llm.responses_adapter import (
    responses_message_body,
    responses_message_to_assistant,
)
from iag.infrastructure.llm.providers import (
    LLMTransport,
    api_headers,
    api_url,
    post_json,
    transport_from_endpoint,
)

__all__ = [
    "LLMPartialResponseError",
    "api_headers",
    "api_url",
    "async_call_model",
    "async_chat_completion_message",
    "call_model",
    "chat_completion_body",
    "chat_completion_message",
    "post_json",
    "request_body_overrides",
    "role_request_session",
]


PROTECTED_REQUEST_KEYS = {
    "model",
    "messages",
    "input",
    "instructions",
    "tools",
    "tool_choice",
    "response_format",
    "text",
    "stream",
    "stream_options",
    "system",
}


class LLMPartialResponseError(RuntimeError):
    """A streamed request failed after visible output made replay unsafe."""


def request_body_overrides(
    request_options: dict[str, Any] | None,
) -> dict[str, Any]:
    """Return JSON-safe provider parameters without exposing protocol fields."""
    options = request_options or {}
    value = options.get("request_body_overrides", {})
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise ValueError("request_body_overrides must be a JSON object.")
    if len(value) > 64:
        raise ValueError("request_body_overrides contains too many keys.")
    forbidden = sorted(str(key) for key in value if str(key) in PROTECTED_REQUEST_KEYS)
    if forbidden:
        raise ValueError(
            "request_body_overrides cannot replace protected keys: "
            + ", ".join(forbidden)
        )
    rendered = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if len(rendered) > 32_000:
        raise ValueError("request_body_overrides exceeds 32000 characters.")
    return json.loads(rendered)


def parse_model_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        first_newline = cleaned.find("\n")
        cleaned = cleaned[first_newline + 1 :] if first_newline >= 0 else cleaned
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
    value = json.loads(cleaned.strip())
    if not isinstance(value, dict):
        raise ValueError("Model output must be a JSON object.")
    return value


def response_output_text(raw: dict[str, Any]) -> str:
    if raw.get("output_text"):
        return str(raw["output_text"])
    chunks: list[str] = []
    for item in raw.get("output", []):
        for content in item.get("content", []):
            if content.get("type") == "output_text":
                chunks.append(str(content.get("text", "")))
    return "".join(chunks)


def request_input_tokens(body: dict[str, Any]) -> int:
    from iag.core.context_window import estimate_text_tokens

    # Measure the provider-specific input envelope, including the tool definitions.
    input_fields = {key: body[key] for key in ("messages", "input", "instructions", "system", "tools", "response_format", "text")
                    if key in body}
    return estimate_text_tokens(json.dumps(input_fields, ensure_ascii=False, separators=(",", ":")))


def planning_input_tokens(endpoint, messages, options, tools):
    """Measure the same input envelope used by the transport before sending."""
    overrides = request_body_overrides(options)
    if endpoint.provider == "responses_compatible":
        body = responses_message_body(endpoint, messages, options=options, overrides=overrides, tools=tools)
    elif endpoint.provider == "anthropic_messages_compatible":
        body = anthropic_message_body(endpoint, messages, request_options=options, overrides=overrides, tools=tools)
    else:
        body = _chat_input(messages, overrides, tools)
    return request_input_tokens(body)


def _chat_input(messages, overrides, tools):
    body = {"messages": [
        {k: v for k, v in message.items()
         if k not in {"anthropic_content", "responses_output", "usage", "finish_reason"}}
        for message in messages
    ], **overrides}
    if tools:
        body.update(tools=tools, tool_choice="auto")
    return body


def check_request_budget(endpoint: ModelEndpoint, body: dict[str, Any], output_key: str) -> None:
    from iag.core.context_window import ContextBudgetExceeded

    output = body[output_key]
    if type(output) is not int or not 0 < output <= endpoint.max_output_tokens:
        raise ValueError("Output token limit must be a positive integer within the endpoint ceiling.")
    estimated = request_input_tokens(body)
    limit = endpoint.input_token_limit(output)
    if estimated > limit:
        raise ContextBudgetExceeded(
            f"Estimated input requires {estimated} tokens but this endpoint allows {limit}. "
            "Increase its context or input budget, or shorten the request."
        )


def chat_completion_body(
    endpoint: ModelEndpoint,
    messages: list[dict[str, Any]],
    *,
    request_options: dict[str, Any] | None = None,
    tools: list[dict[str, Any]] | None = None,
    response_format: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one OpenAI-compatible chat request without leaking provider quirks."""
    options = request_options or {}
    overrides = request_body_overrides(options)
    body = {"model": endpoint.model, **_chat_input(messages, overrides, tools)}
    # Reserve accounting uses the endpoint ceiling. Do not silently drop that
    # ceiling on Chat requests, or allow a provider override to exceed it.
    limits = {key: options[key] for key in ("max_tokens", "max_completion_tokens") if key in options}
    limits.update({key: overrides[key] for key in ("max_tokens", "max_completion_tokens") if key in overrides})
    if len(limits) > 1:
        raise ValueError("Specify only one Chat output token limit.")
    limit_key, limit = next(iter(limits.items()), ("max_tokens", endpoint.max_output_tokens))
    if isinstance(limit, bool) or not isinstance(limit, int) or not 0 < limit <= endpoint.max_output_tokens:
        raise ValueError("Chat output token limit must be a positive integer within the endpoint ceiling.")
    body[limit_key] = limit
    thinking = options.get("thinking")
    thinking_enabled = (
        isinstance(thinking, dict)
        and str(thinking.get("type", "")).lower() == "enabled"
    )
    if isinstance(thinking, dict):
        body["thinking"] = thinking
    if options.get("reasoning_effort"):
        body["reasoning_effort"] = str(options["reasoning_effort"])
    if (
        not thinking_enabled
        and "temperature" not in overrides
        and options.get("temperature") is not None
    ):
        body["temperature"] = float(options["temperature"])
    if response_format:
        body["response_format"] = response_format
    check_request_budget(endpoint, body, limit_key)
    return body


def _with_cache_usage(message: dict[str, Any]) -> dict[str, Any]:
    usage = message.get("usage")
    if isinstance(usage, dict):
        cached = usage.get("cache_read_input_tokens")
        for field in ("prompt_tokens_details", "input_tokens_details"):
            details = usage.get(field)
            if isinstance(details, dict) and type(details.get("cached_tokens")) is int:
                cached = details["cached_tokens"]
                break
        if type(cached) is int:
            message["usage"] = {**usage, "cached_input_tokens": cached}
    return message


async def async_chat_completion_message(
    endpoint: ModelEndpoint,
    messages: list[dict[str, Any]],
    *,
    request_options: dict[str, Any] | None = None,
    tools: list[dict[str, Any]] | None = None,
    transport: LLMTransport | None = None,
    visible_delta_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Count stable leading messages with request_options['stable_prefix_messages']."""
    prefix = (request_options or {}).get("stable_prefix_messages", 0)
    if type(prefix) is not int or not 0 <= prefix <= len(messages):
        raise ValueError("stable_prefix_messages must count leading messages in this request.")
    selected = transport or transport_from_endpoint(endpoint)
    if endpoint.provider == "responses_compatible":
        body = responses_message_body(
            endpoint,
            messages,
            options=request_options or {},
            overrides=request_body_overrides(request_options),
            tools=tools,
        )
        check_request_budget(endpoint, body, "max_output_tokens")
        method = getattr(selected, "create_response", None)
        if not callable(method):
            raise NotImplementedError(
                "The selected transport does not implement Responses."
            )
        message = responses_message_to_assistant(await method(endpoint, body))
        if visible_delta_callback is not None and message["content"]:
            visible_delta_callback(message["content"])
        return _with_cache_usage(message)
    if endpoint.provider == "anthropic_messages_compatible":
        body = anthropic_message_body(
            endpoint,
            messages,
            request_options=request_options,
            tools=tools,
            overrides=request_body_overrides(request_options),
        )
        check_request_budget(endpoint, body, "max_tokens")
        if visible_delta_callback is not None:
            emitted = False

            def forward_anthropic(delta: str) -> None:
                nonlocal emitted
                if not delta:
                    return
                emitted = True
                visible_delta_callback(delta)

            stream_method = getattr(
                selected,
                "create_anthropic_message_stream",
                None,
            )
            if callable(stream_method):
                try:
                    raw = await stream_method(endpoint, body, forward_anthropic)
                except Exception as error:
                    if emitted:
                        raise LLMPartialResponseError(
                            "The model stream failed after visible output was "
                            "emitted; the request will not be replayed on another "
                            "endpoint."
                        ) from error
                    raise
                return _with_cache_usage(anthropic_message_to_assistant(raw))
        method = getattr(selected, "create_anthropic_message", None)
        if not callable(method):
            raise RuntimeError(
                "The selected transport does not implement Anthropic Messages."
            )
        raw = await method(endpoint, body)
        message = anthropic_message_to_assistant(raw)
        if visible_delta_callback is not None and message["content"]:
            visible_delta_callback(str(message["content"]))
        return _with_cache_usage(message)
    if endpoint.provider != "chat_completions_compatible":
        raise ValueError(
            f"Provider {endpoint.provider!r} cannot run the persistent tool loop."
        )
    body = chat_completion_body(
        endpoint,
        messages,
        request_options=request_options,
        tools=tools,
    )
    if visible_delta_callback is not None:
        emitted = False

        def forward(delta: str) -> None:
            nonlocal emitted
            if not delta:
                return
            emitted = True
            visible_delta_callback(delta)

        stream_method = getattr(selected, "create_chat_completion_stream", None)
        if callable(stream_method):
            try:
                message = await stream_method(endpoint, body, forward)
            except Exception as error:
                if emitted:
                    raise LLMPartialResponseError(
                        "The model stream failed after visible output was emitted; "
                        "the request will not be replayed on another endpoint."
                    ) from error
                raise
            if not isinstance(message, dict):
                raise RuntimeError(
                    "Chat Completions stream returned no assistant message."
                )
            return _with_cache_usage(message)

    method = getattr(selected, "create_chat_completion", None)
    if not callable(method):
        raise NotImplementedError(
            "The selected transport does not implement Chat Completions."
        )
    raw = await method(endpoint, body)
    choices = raw.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("Chat Completions API returned no choices.")
    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise RuntimeError("Chat Completions API returned no assistant message.")
    message = dict(message)
    if choices[0].get("finish_reason") is not None:
        message["finish_reason"] = choices[0]["finish_reason"]
    if isinstance(raw.get("usage"), dict):
        message["usage"] = raw["usage"]
    if visible_delta_callback is not None:
        content = str(message.get("content") or "")
        if content:
            visible_delta_callback(content)
    return _with_cache_usage(message)


async def async_call_model(
    endpoint: ModelEndpoint,
    decision_request: dict[str, Any],
    *,
    request_options: dict[str, Any] | None = None,
    transport: LLMTransport | None = None,
) -> dict[str, Any]:
    """Complete one planner request through the selected asynchronous transport."""
    provider = endpoint.provider
    selected = transport or transport_from_endpoint(endpoint)
    user_text = json.dumps(
        decision_request,
        ensure_ascii=False,
        separators=(",", ":"),
    )

    if provider == "responses_compatible":
        body = {
            "model": endpoint.model,
            "instructions": SYSTEM_PROMPT,
            "input": user_text,
            "text": {"format": {"type": "json_object"}},
        }
        body["max_output_tokens"] = endpoint.max_output_tokens
        body.update(request_body_overrides(request_options))
        check_request_budget(endpoint, body, "max_output_tokens")
        method = getattr(selected, "create_response", None)
        if not callable(method):
            raise NotImplementedError(
                "The selected transport does not implement Responses."
            )
        raw = await method(endpoint, body)
        output_text = response_output_text(raw)
        if not output_text:
            raise RuntimeError("Responses-compatible API returned no text.")
        return parse_model_json(output_text)

    if provider == "chat_completions_compatible":
        body = chat_completion_body(
            endpoint,
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_text},
            ],
            request_options=request_options,
            response_format={"type": "json_object"},
        )
        method = getattr(selected, "create_chat_completion", None)
        if not callable(method):
            raise NotImplementedError(
                "The selected transport does not implement Chat Completions."
            )
        raw = await method(endpoint, body)
        if raw["choices"][0].get("finish_reason") == "length":
            raise LLMPartialResponseError("Model output reached its token limit; no plan was accepted.")
        return parse_model_json(str(raw["choices"][0]["message"]["content"]))

    if provider == "anthropic_messages_compatible":
        message = await async_chat_completion_message(
            endpoint,
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_text},
            ],
            request_options=request_options,
            transport=selected,
        )
        content = str(message.get("content") or "")
        if not content:
            raise RuntimeError("Anthropic Messages API returned no text.")
        return parse_model_json(content)

    raise ValueError(f"Unsupported provider: {provider}")


_ResultT = TypeVar("_ResultT")


def _run_async_from_sync(awaitable: Coroutine[Any, Any, _ResultT]) -> _ResultT:
    """Run an async provider without forcing the current synchronous app to change."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        if session := current_role_session():
            return session.runner.run(awaitable, context=copy_context())
        return asyncio.run(awaitable)

    # A synchronous compatibility call made from an async host cannot nest its
    # running event loop.  Isolate this one request in a short-lived worker.
    result: Future[_ResultT] = Future()

    def worker() -> None:
        try:
            result.set_result(asyncio.run(awaitable))
        except BaseException as error:
            result.set_exception(error)

    thread = threading.Thread(target=worker, name="iag-llm-sdk", daemon=True)
    thread.start()
    return result.result()


def chat_completion_message(
    endpoint: ModelEndpoint,
    messages: list[dict[str, Any]],
    *,
    request_options: dict[str, Any] | None = None,
    tools: list[dict[str, Any]] | None = None,
    visible_delta_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Synchronous compatibility facade for the persistent tool loop."""
    return _run_async_from_sync(
        async_chat_completion_message(
            endpoint,
            messages,
            request_options=request_options,
            tools=tools,
            visible_delta_callback=visible_delta_callback,
        )
    )


def call_model(
    endpoint: ModelEndpoint,
    decision_request: dict[str, Any],
    *,
    request_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Synchronous compatibility facade for the one-shot planner."""
    return _run_async_from_sync(
        async_call_model(
            endpoint,
            decision_request,
            request_options=request_options,
        )
    )
