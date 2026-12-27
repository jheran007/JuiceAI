"""The agent loop: send, run tool calls, feed results back, stop on an answer or a budget."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from juice.providers.base import Provider, ToolResult, Turn
from juice.store import Store
from juice.tools import Tool, ToolError


@dataclass
class RunResult:
    text: str
    steps: int
    stop: str
    input_tokens: int
    output_tokens: int


def run_agent(
    provider: Provider,
    prompt: str,
    tools: list[Tool],
    store: Store | None = None,
    chat_id: str | None = None,
    max_steps: int = 12,
    on_event: Callable[[str, str], None] | None = None,
) -> RunResult:
    by_name = {t.spec.name: t for t in tools}
    specs = [t.spec for t in tools]
    emit = on_event or (lambda kind, text: None)

    provider.add_user_message(prompt)
    if store and chat_id:
        store.add_message(chat_id, "user", prompt)

    totals = [0, 0]
    turn: Turn | None = None
    for step in range(1, max_steps + 1):
        turn = provider.step(specs)
        totals[0] += turn.usage.input_tokens
        totals[1] += turn.usage.output_tokens
        if store and chat_id:
            store.add_message(chat_id, "assistant", turn.text, turn.usage)
        if turn.text:
            emit("text", turn.text)

        if not turn.tool_calls:
            return RunResult(turn.text, step, turn.stop, *totals)

        results: list[ToolResult] = []
        for call in turn.tool_calls:
            emit("tool", json.dumps({"name": call.name, "arguments": call.arguments}))
            tool = by_name.get(call.name)
            try:
                if tool is None:
                    raise ToolError(f"Unknown tool: {call.name}")
                output, is_error = tool.run(call.arguments), False
            except ToolError as exc:
                output, is_error = str(exc), True
            except Exception as exc:  # noqa: BLE001 - report any tool failure to the model
                output, is_error = f"{type(exc).__name__}: {exc}", True
            results.append(ToolResult(call.id, output, is_error))
            if store and chat_id:
                store.add_tool_call(chat_id, call.name, call.arguments, output, is_error)
                # Also kept in the message timeline so the chat view shows it in order.
                store.add_message(
                    chat_id,
                    "tool",
                    json.dumps({"name": call.name, "arguments": call.arguments, "error": is_error}),
                )
                _record_resource(store, chat_id, call.name, call.arguments, is_error)
            emit("tool_done", json.dumps({"name": call.name, "error": is_error}))
        provider.add_tool_results(results)

    text = turn.text if turn else ""
    return RunResult(text, max_steps, "step_limit", *totals)


def replay(provider: Provider, messages: Iterable[Mapping[str, Any]]) -> None:
    """Load a saved conversation (user prompts and answers, not tool output) into a provider.

    Prompts that never got an answer, because the turn failed or was stopped, are left out.
    """
    prompt: str | None = None
    answer: list[str] = []

    def flush() -> None:
        if prompt is not None and answer:
            provider.add_user_message(prompt)
            provider.add_assistant_text("\n\n".join(answer))

    for m in messages:
        if m["role"] == "user":
            flush()
            prompt, answer = m["content"], []
        elif m["role"] == "assistant" and m["content"]:
            answer.append(m["content"])
    flush()


def _record_resource(store: Store, chat_id: str, name: str, args: dict, is_error: bool) -> None:
    """Track what a chat touched, for the app's "In this chat" panel."""
    if is_error:
        return
    if name == "http_get":
        url = str(args.get("url", ""))
        store.upsert_resource(chat_id, "link", url, url)
    elif name == "read_file":
        path = str(args.get("path", ""))
        store.upsert_resource(chat_id, "file", path, path, "read")
