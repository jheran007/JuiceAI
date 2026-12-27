import json
from pathlib import Path

import httpx
import pytest
from openai import OpenAI
from typer.testing import CliRunner

from juice import chat as chat_mod
from juice.chat import ChatError, ChatSession, _plain
from juice.cli import app
from juice.providers.base import Provider, ToolCall, Turn, Usage
from juice.providers.openai_compat import OpenAICompatProvider
from juice.store import Store


class Echo(Provider):
    """Answers with every user message it can see, so tests can check what it remembers."""

    name = "local"

    def __init__(self, model: str):
        self.model = model
        self._messages = []
        self.fail: BaseException | None = None

    def add_user_message(self, text):
        self._messages.append(("user", text))

    def add_assistant_text(self, text):
        self._messages.append(("assistant", text))

    def add_tool_results(self, results):
        self._messages.append(("tool", results))

    def step(self, tools):
        if self.fail:
            self._messages.append(("assistant", "half a tool call"))
            exc, self.fail = self.fail, None
            raise exc
        text = "heard: " + ", ".join(t for r, t in self._messages if r == "user")
        self._messages.append(("assistant", text))
        return Turn(text, [], "end", Usage(1, 1))


@pytest.fixture
def made(monkeypatch):
    providers: list[Echo] = []

    def factory(spec: str, effort: str = "high") -> Echo:
        providers.append(Echo(spec.partition(":")[2]))
        return providers[-1]

    monkeypatch.setattr(chat_mod, "make_provider", factory)
    return providers


def run(args: list[str], typed: str = ""):
    return CliRunner().invoke(app, ["chat", *args], input=typed)


def test_chat_remembers_earlier_messages(made):
    result = run(["-m", "local:m"], "one\ntwo\n/exit\n")
    assert result.exit_code == 0
    assert "heard: one, two" in result.output


def test_new_forgets_and_end_of_input_leaves(made):
    result = run(["-m", "local:m"], "one\n/new\ntwo\n")
    assert result.exit_code == 0
    assert "heard: two" in result.output


def test_continue_and_resume_pick_up_a_saved_chat(made):
    run(["-m", "local:m"], "one\n/exit\n")
    result = run(["--continue"], "two\n/exit\n")
    assert "heard: one, two" in result.output
    chat_id = result.output.strip().split()[-1]
    result = run(["--resume", chat_id, "three"])
    assert "heard: one, two, three" in result.output
    assert made[-1].model == "m"  # the saved chat's model, not the default


def test_resume_unknown_chat_is_a_clean_error(made):
    result = run(["--resume", "nope"])
    assert result.exit_code == 2 and "No chat with id nope" in result.output


def test_one_shot_still_works_and_reports_failure(made, monkeypatch):
    assert "heard: hi" in run(["hi", "-m", "local:m"]).output
    monkeypatch.setattr(Echo, "step", lambda self, tools: 1 / 0)
    result = run(["hi", "-m", "local:m"])
    assert result.exit_code == 1 and "ZeroDivisionError" in result.output


@pytest.mark.parametrize("exc", [KeyboardInterrupt(), RuntimeError("boom")])
def test_failed_or_stopped_message_is_forgotten(made, tmp_path: Path, exc):
    store = Store(tmp_path / "t.db")
    session = ChatSession(store, model="local:m")
    assert session.send("one")
    before = list(made[0]._messages)
    made[0].fail = exc
    assert not session.send("two")
    assert made[0]._messages == before
    # ...and it stays forgotten when the chat is loaded again.
    ChatSession(store, chat_id=session.chat_id)
    assert made[-1]._messages == before


def test_switch_model_keeps_the_conversation(made):
    result = run(["-m", "local:m"], "one\n/model local:other\ntwo\n/exit\n")
    assert "Model: local:other" in result.output
    assert "heard: one, two" in result.output


def test_multi_line_message(made):
    result = run(["-m", "local:m"], '"""first\nsecond"""\n/exit\n')
    assert "heard: first\nsecond" in result.output


def test_default_model_setting_is_used(made, monkeypatch):
    monkeypatch.setenv("JUICE_DEFAULT_MODEL", "local:mine")
    assert "local:mine" in run([], "/exit\n").output


def test_no_file_tools_in_home_folder_unless_asked(made, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.chdir(tmp_path)
    assert "read_file" not in run([], "/exit\n").output
    assert "read_file" in run(["-w", str(tmp_path)], "/exit\n").output
    (tmp_path / "project").mkdir()
    monkeypatch.chdir(tmp_path / "project")
    assert "read_file" in run([], "/exit\n").output


def test_control_characters_are_dropped():
    assert _plain("a\x1b]0;x\x07b\n\tc\x9bé") == "a]0;xb\n\tcé"


def test_no_chat_to_continue(tmp_path: Path):
    with pytest.raises(ChatError):
        ChatSession(Store(tmp_path / "t.db"), latest=True)


# ---- Streaming from an OpenAI-compatible server --------------------------------------------


def _sse(*chunks: dict) -> bytes:
    base = {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "m"}
    lines = [f"data: {json.dumps({**base, **c})}\n\n" for c in chunks]
    return "".join([*lines, "data: [DONE]\n\n"]).encode()


def _delta(finish=None, **delta) -> dict:
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def _streaming_provider(body: bytes, monkeypatch) -> tuple[OpenAICompatProvider, list[str]]:
    monkeypatch.setenv("JUICE_OPENAI_COMPAT_API_KEY", "x")
    provider = OpenAICompatProvider("m", "http://test/v1")
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)
    )
    provider._client = OpenAI(
        base_url="http://test/v1", api_key="x", http_client=httpx.Client(transport=transport)
    )
    seen: list[str] = []
    provider.on_text = seen.append
    provider.add_user_message("hi")
    return provider, seen


def test_streamed_text_and_usage(monkeypatch):
    usage = {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}
    body = _sse(
        _delta(role="assistant", content="Hel"),
        _delta(content="lo"),
        _delta(finish="stop"),
        {"choices": [], "usage": usage},
    )
    provider, seen = _streaming_provider(body, monkeypatch)
    turn = provider.step([])
    assert seen == ["Hel", "lo"]
    assert (turn.text, turn.stop, turn.usage) == ("Hello", "end", Usage(7, 2))


def test_streamed_tool_call_is_put_back_together(monkeypatch):
    def first(index, id_, name):
        return {"index": index, "id": id_, "type": "function", "function": {"name": name}}

    def more(index, arguments):
        return {"index": index, "function": {"arguments": arguments}}

    body = _sse(
        _delta(tool_calls=[first(0, "a", "f")]),
        _delta(tool_calls=[more(0, '{"q":')]),
        _delta(tool_calls=[first(1, "b", "g")]),
        _delta(tool_calls=[more(0, ' "x"}')]),
        _delta(finish="tool_calls"),
    )
    provider, _ = _streaming_provider(body, monkeypatch)
    turn = provider.step([])
    assert turn.stop == "tool_use"
    assert turn.tool_calls == [ToolCall("a", "f", {"q": "x"}), ToolCall("b", "g", {})]
    assert provider._messages[-1]["tool_calls"][0]["function"]["arguments"] == '{"q": "x"}'


def test_cut_off_stream_is_an_error(monkeypatch):
    provider, _ = _streaming_provider(_sse(_delta(content="Hel")), monkeypatch)
    with pytest.raises(ConnectionError):
        provider.step([])
