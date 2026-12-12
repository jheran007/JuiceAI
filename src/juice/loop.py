"""The agent loop: send, run tool calls, feed results back, stop on an answer or a budget."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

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
            emit("tool", f"{call.name} {call.arguments}")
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
                if call.name == "http_get" and not is_error:
                    url = str(call.arguments.get("url", ""))
                    store.upsert_resource(chat_id, "link", url, url)
        provider.add_tool_results(results)

    text = turn.text if turn else ""
    return RunResult(text, max_steps, "step_limit", *totals)
