"""Local models (Ollama, LM Studio, vLLM) through an OpenAI-compatible endpoint."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from openai import OpenAI
from openai.types.chat import ChatCompletion

from juice.config import get_secret, openai_compat_base_url
from juice.providers.anthropic_provider import system_prompt
from juice.providers.base import Provider, ToolCall, ToolResult, ToolSpec, Turn, Usage


class OpenAICompatProvider(Provider):
    name = "local"

    def __init__(self, model: str, base_url: str | None = None):
        self.model = model
        # Local servers ignore the key, but the client requires a value.
        api_key = get_secret("openai_compat") or "not-needed"
        self._client = OpenAI(base_url=base_url or openai_compat_base_url(), api_key=api_key)
        self._messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt()}]

    def add_user_message(self, text: str) -> None:
        self._messages.append({"role": "user", "content": text})

    def add_assistant_text(self, text: str) -> None:
        self._messages.append({"role": "assistant", "content": text})

    def step(self, tools: list[ToolSpec]) -> Turn:
        request: dict[str, Any] = {
            "model": self.model,
            "messages": self._messages,
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.input_schema,
                    },
                }
                for t in tools
            ],
        }
        if self.on_text:
            response = self._stream(request, self.on_text)
        else:
            response = self._client.chat.completions.create(**request)
        choice = response.choices[0]
        msg = choice.message
        calls: list[ToolCall] = []
        for tc in msg.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {"_invalid_json": tc.function.arguments}
            calls.append(ToolCall(id=tc.id, name=tc.function.name, arguments=args))

        self._messages.append(msg.model_dump(exclude_none=True))
        stop = (
            "tool_use"
            if calls
            else {"stop": "end", "length": "max_tokens"}.get(choice.finish_reason or "", "other")
        )
        usage = Usage(
            getattr(response.usage, "prompt_tokens", 0) or 0,
            getattr(response.usage, "completion_tokens", 0) or 0,
        )
        return Turn(text=msg.content or "", tool_calls=calls, stop=stop, usage=usage)

    def _stream(self, request: dict[str, Any], on_text: Callable[[str], None]) -> ChatCompletion:
        """Stream the reply to `on_text` and return it assembled, as if it had not streamed."""
        text: list[str] = []
        calls: dict[int, dict[str, Any]] = {}
        finish, usage = None, None
        with self._client.chat.completions.create(
            **request, stream=True, stream_options={"include_usage": True}
        ) as chunks:
            for chunk in chunks:
                usage = chunk.usage or usage
                for choice in chunk.choices:
                    finish = choice.finish_reason or finish
                    if choice.delta.content:
                        text.append(choice.delta.content)
                        on_text(choice.delta.content)
                    for part in choice.delta.tool_calls or []:
                        call = calls.setdefault(part.index, {"id": "", "name": "", "arguments": ""})
                        call["id"] = part.id or call["id"]
                        if part.function:
                            call["name"] = part.function.name or call["name"]
                            call["arguments"] += part.function.arguments or ""
        if finish is None:
            raise ConnectionError("The server closed the connection before finishing its reply.")
        message: dict[str, Any] = {"role": "assistant", "content": "".join(text)}
        if calls:
            message["tool_calls"] = [
                {
                    "id": c["id"] or f"call_{i}",
                    "type": "function",
                    "function": {"name": c["name"], "arguments": c["arguments"]},
                }
                for i, c in sorted(calls.items())
            ]
        return ChatCompletion.model_validate(
            {
                "id": "stream",
                "object": "chat.completion",
                "created": 0,
                "model": self.model,
                "choices": [{"index": 0, "finish_reason": finish, "message": message}],
                "usage": usage.model_dump() if usage else None,
            }
        )

    def add_tool_results(self, results: list[ToolResult]) -> None:
        for r in results:
            self._messages.append({"role": "tool", "tool_call_id": r.call_id, "content": r.content})

    def list_models(self) -> list[str]:
        return sorted(m.id for m in self._client.models.list())
