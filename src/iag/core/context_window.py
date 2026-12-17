#!/usr/bin/env python3
"""Token-budgeted conversation replay with loss-aware rolling summaries."""

from __future__ import annotations

import json
import math
import re
from typing import Any, Callable

from iag.core.conversation_store import ConversationStore, now_iso
from iag.infrastructure.llm.model_pool import ModelEndpoint

CJK_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]"
)


class ContextBudgetExceeded(ValueError):
    """The latest instruction cannot fit; replaying stale history is forbidden."""


def estimate_text_tokens(value: Any) -> int:
    """Conservative tokenizer-independent estimate for mixed Chinese/JSON text."""
    text = str(value or "")
    if not text:
        return 0
    cjk = len(CJK_RE.findall(text))
    remainder = CJK_RE.sub("", text)
    non_space = sum(1 for char in remainder if not char.isspace())
    whitespace = len(remainder) - non_space
    return max(1, cjk + math.ceil(non_space / 3.5) + math.ceil(whitespace / 12))


def estimate_message_tokens(message: dict[str, Any]) -> int:
    return 6 + estimate_text_tokens(
        json.dumps(message, ensure_ascii=False, separators=(",", ":"))
    )


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    return sum(estimate_message_tokens(item) for item in messages)


def _truncate_to_tokens(text: str, maximum_tokens: int) -> str:
    if estimate_text_tokens(text) <= maximum_tokens:
        return text.strip()
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_text_tokens(text[:middle]) <= maximum_tokens:
            low = middle
        else:
            high = middle - 1
    return text[:low].rstrip() + "\n[cut here to fit]"


# What a compaction keeps, following Codex (codex-rs/core/src/compact.rs): the player's own
# recent words, up to this many tokens, and one summary of everything else.
USER_MESSAGE_TOKENS = 20_000
# Inputs the system wrote, not the player; a summary covers them.
SYSTEM_INPUT_KINDS = {"wake", "autonomy_trigger"}
SUMMARY_PREFIX = (
    "You were working on this before your context was compacted, and wrote the summary below "
    "of everything up to that point. The player's own earlier messages are kept above it word "
    "for word. Continue from here. Your summary:"
)
COMPACTION_INSTRUCTION = {
    "role": "user",
    "content": (
        "CONTEXT CHECKPOINT. Your context is nearly full. Write the handoff summary you will resume from, and reply with the summary only.\n"
        "\n"
        "Include:\n"
        "- Progress so far and the decisions made, with game dates\n"
        "- What the player asked for and prefers, and anything they later withdrew\n"
        "- Standing plans: what each planet, fleet or relationship is meant for\n"
        "- Every order you gave and where it stands: done, in progress, or still to issue\n"
        "- What failed and why, and what you intend to try next\n"
        "- Names and identifiers you will need again\n"
        "\n"
        "Be concise and structured."
    ),
}


def _carried(retained: list[str], summary_text: str) -> list[dict[str, Any]]:
    """What stands in for compacted history: the player's kept messages, then the summary."""
    messages = [{"role": "user", "content": text} for text in retained]
    if summary_text:
        messages.append({"role": "user", "content": f"{SUMMARY_PREFIX}\n{summary_text}"})
    return messages


def _newest_within(texts: list[str], budget: int) -> list[str]:
    """The newest texts that fit the budget, oldest first; the one that overflows is cut."""
    kept: list[str] = []
    for text in reversed(texts):
        cost = estimate_text_tokens(text)
        if cost > budget:
            if budget > 0:
                kept.append(_truncate_to_tokens(text, budget))
            break
        kept.append(text)
        budget -= cost
    return kept[::-1]


def _reported_tokens(rows: list[dict[str, Any]]) -> int:
    """The context's size by the provider's own count: the input and output of the latest
    reply that reported usage, plus an estimate of what was stored after it. 0 if none did."""
    later = 0
    for row in reversed(rows):
        usage = row["metadata"].get("usage") if row["role"] == "assistant" else None
        if isinstance(usage, dict):
            counts = [usage.get(key) for key in (
                "prompt_tokens", "input_tokens", "cache_read_input_tokens",
                "cache_creation_input_tokens", "completion_tokens", "output_tokens")]
            total = sum(value for value in counts if type(value) is int)
            if total:
                return total + later
        later += 6 + estimate_text_tokens(row["content"]) + estimate_text_tokens(row["tool_calls"] or "")
    return 0


def _over_window(error: Exception) -> bool:
    text = str(error).lower()
    return isinstance(error, ContextBudgetExceeded) or "context" in text and any(
        word in text for word in ("exceed", "too long", "maximum", "length"))


def build_context_messages(
    store: ConversationStore,
    config: dict[str, Any],
    *,
    endpoint: ModelEndpoint,
    request_options: dict[str, Any],
    system_prompt: str,
    tool_schemas: list[dict[str, Any]],
    completion_fn: Callable[..., dict[str, Any]],
    application_id: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build one bounded model context, compacting only the replayed copy."""
    maximum = endpoint.model_context_window_tokens
    reserve = endpoint.max_output_tokens
    usable = endpoint.input_token_limit()
    # Compact when the context reaches 90% of the model's window (Codex's rule); a configured
    # percentage can only make it earlier.
    trigger_percent = max(30.0, min(float(config.get("context_compression_trigger_percent", 90)), 90.0))
    limit = min(int(maximum * trigger_percent / 100), int(usable * 0.95))
    enabled = bool(config.get("context_compression_enabled", True))
    summary_key = (
        f"context_summary:{application_id}"
        if application_id
        else "context_summary"
    )
    summary_state = store.get_state(summary_key, {})
    if not isinstance(summary_state, dict):
        summary_state = {}
    through_id = int(summary_state.get("through_message_id") or 0)
    summary_text = str(summary_state.get("content") or "").strip()
    retained = [str(text) for text in summary_state.get("retained_user_messages") or []]
    segments = store.protocol_segments(
        after_id=through_id,
        application_id=application_id,
    )
    system_tokens = estimate_text_tokens(system_prompt) + estimate_text_tokens(tool_schemas) + 24

    def segment_tokens(segment: dict[str, Any]) -> int:
        return estimate_messages_tokens(segment["messages"])

    history_tokens = sum(segment_tokens(item) for item in segments)
    input_tokens = system_tokens + estimate_messages_tokens(_carried(retained, summary_text)) + history_tokens
    rows = store.rows(after_id=through_id) if application_id is None else []
    used = max(_reported_tokens(rows) or 0, input_tokens)
    utilization = used / max(maximum, 1) * 100
    compression_error: str | None = None
    compacted_now = False

    # An input the agent has not answered yet stays out of the compaction and is replayed raw.
    pending = bool(segments) and segments[-1]["messages"][-1]["role"] == "user"
    span = segments[:-1] if pending else segments
    if enabled and used >= limit and span:
        # Summarise a prefix once, leaving recent complete exchanges verbatim.
        tail = 0
        while (len(span) > 1 and span[-1]["messages"][-1]["role"] == "tool"
               and tail + segment_tokens(span[-1]) <= usable // 4):
            tail += segment_tokens(span[-1])
            span = span[:-1]
        try:
            attempt = list(span)
            while True:
                try:
                    response = completion_fn(
                        endpoint,
                        [
                            {"role": "system", "content": system_prompt},
                            *_carried(retained, summary_text),
                            *(message for segment in attempt for message in segment["messages"]),
                            COMPACTION_INSTRUCTION,
                        ],
                        request_options=request_options,
                        tools=tool_schemas or None,
                    )
                    break
                except Exception as error:
                    if not _over_window(error) or len(attempt) < 2:
                        raise
                    attempt = attempt[:max(1, len(attempt) * 3 // 4)]
                    span = attempt
            generated = str(response.get("content") or "").strip()
            if not generated:
                raise RuntimeError("The model returned no summary.")
            last_id = int(span[-1]["last_id"])
            words = ([str(row["metadata"].get("display_text") or row["content"]) for row in rows
                      if row["role"] == "user" and row["kind"] not in SYSTEM_INPUT_KINDS and row["id"] <= last_id]
                     if application_id is None else
                     [str(message["content"]) for segment in span for message in segment["messages"]
                      if message["role"] == "user"])
            retained = _newest_within([*retained, *words], USER_MESSAGE_TOKENS)
            summary_text, through_id = generated, last_id
            store.set_state(summary_key, {
                "schema": "iag.context_summary.v2",
                "through_message_id": through_id,
                "content": summary_text,
                "retained_user_messages": retained,
                "generated_at": now_iso(),
                "source_segment_count": len(span),
                "estimated_summary_tokens": estimate_text_tokens(summary_text),
            })
            segments = segments[len(span):]
            compacted_now = True
        except Exception as error:  # A failed summary must not erase history.
            compression_error = f"{type(error).__name__}: {error}"

    carried = _carried(retained, summary_text)
    base_tokens = system_tokens + estimate_messages_tokens(carried)
    newest_cost = segment_tokens(segments[-1]) if segments else 0
    if carried and base_tokens + newest_cost > usable:
        carried = []
        base_tokens = system_tokens
    if base_tokens + newest_cost > usable:
        raise ContextBudgetExceeded(
            "The system, tools and latest instruction exceed the model context budget. "
            "Choose a larger context window or shorten the current request."
        )
    # Leave room for the history-omission notice, without dropping the new turn.
    if len(segments) > 1 and base_tokens + newest_cost + 96 <= usable:
        base_tokens += 96
    selected: list[dict[str, Any]] = []
    selected_tokens = 0
    for segment in reversed(segments):
        cost = segment_tokens(segment)
        if selected and base_tokens + selected_tokens + cost > usable:
            break
        if not selected and base_tokens + cost > usable:
            raise ContextBudgetExceeded("The latest instruction cannot be omitted.")
        selected.append(segment)
        selected_tokens += cost
    selected.reverse()
    omitted_segments = len(segments) - len(selected)

    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}, *carried]
    if omitted_segments:
        messages.append(
            {
                "role": "system",
                "content": (
                    f"{omitted_segments} earlier exchange(s) are not shown: they do not fit the model's window."
                ),
            }
        )
    for segment in selected:
        messages.extend(segment["messages"])

    final_estimate = estimate_messages_tokens(messages) + estimate_text_tokens(tool_schemas)
    if final_estimate > usable:
        raise ContextBudgetExceeded("Compiled context exceeds the usable input budget.")
    stats = {
        "schema": "iag.context_window.v1",
        "maximum_tokens": maximum,
        "output_reserve_tokens": reserve,
        "usable_input_tokens": usable,
        "estimated_input_tokens_before": input_tokens,
        "estimated_input_tokens_after": final_estimate,
        "utilization_percent_before": round(utilization, 2),
        "compression_enabled": enabled,
        "compression_trigger_percent": trigger_percent,
        "compacted_now": compacted_now,
        "summary_through_message_id": through_id or None,
        "summary_estimated_tokens": estimate_text_tokens(summary_text),
        "included_segments": len(selected),
        "omitted_segments": omitted_segments,
        # Keep the pre-token-budget API fields for older frontends and tests.
        "stored_messages": sum(len(item["messages"]) for item in segments),
        "included_messages": sum(len(item["messages"]) for item in selected),
        "omitted_messages": sum(
            len(item["messages"]) for item in segments[:omitted_segments]
        ),
        "compression_error": compression_error,
    }
    return messages, stats
