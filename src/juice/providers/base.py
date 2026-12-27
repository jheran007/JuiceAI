"""Provider interface.

Each provider keeps the conversation in its own native message format, so nothing is
lost in translation (for example Claude's thinking blocks are passed back unchanged).
The agent loop only sees neutral `ToolCall`, `ToolResult` and `Turn` objects.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ToolResult:
    call_id: str
    content: str
    is_error: bool = False


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class Turn:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop: str = "end"  # end | tool_use | max_tokens | refusal | other
    usage: Usage = field(default_factory=Usage)


class Provider(ABC):
    """One conversation with one model."""

    name: str
    model: str
    # Set to receive answer text while it is being written. Providers that cannot stream
    # ignore it; the full text is always in the returned Turn.
    on_text: Callable[[str], None] | None = None
    _messages: list[Any]

    @abstractmethod
    def add_user_message(self, text: str) -> None: ...

    @abstractmethod
    def step(self, tools: list[ToolSpec]) -> Turn:
        """Send the conversation, record the reply in history, return it."""

    @abstractmethod
    def add_tool_results(self, results: list[ToolResult]) -> None: ...

    def add_assistant_text(self, text: str) -> None:
        """Replay an earlier assistant answer (used to resume a saved chat)."""
        raise NotImplementedError

    def checkpoint(self) -> int:
        """Mark this point in the conversation, for `rollback`."""
        return len(self._messages)

    def rollback(self, mark: int) -> None:
        """Forget everything after `mark`, so a failed or stopped turn leaves no half-finished
        tool call behind (servers reject a history that contains one)."""
        del self._messages[mark:]
