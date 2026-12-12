from pathlib import Path

from juice.loop import run_agent
from juice.providers.base import Provider, ToolCall, ToolResult, ToolSpec, Turn, Usage
from juice.store import Store
from juice.tools.builtin import make_file_tools


class FakeProvider(Provider):
    """Asks to read a file once, then answers with what it read."""

    name = "fake"
    model = "fake-1"

    def __init__(self):
        self.results: list[ToolResult] = []

    def add_user_message(self, text: str) -> None:
        pass

    def step(self, tools: list[ToolSpec]) -> Turn:
        if not self.results:
            return Turn(
                "", [ToolCall("c1", "read_file", {"path": "note.txt"})], "tool_use", Usage(10, 5)
            )
        return Turn(f"The note says: {self.results[-1].content}", [], "end", Usage(20, 8))

    def add_tool_results(self, results: list[ToolResult]) -> None:
        self.results.extend(results)


def test_loop_runs_tool_and_answers(tmp_path: Path):
    (tmp_path / "note.txt").write_text("backups at 2am")
    store = Store(tmp_path / "t.db")
    chat_id = store.new_chat("read the note", "fake:fake-1")
    result = run_agent(FakeProvider(), "read the note", make_file_tools(tmp_path), store, chat_id)
    assert result.text == "The note says: backups at 2am"
    assert result.steps == 2
    assert (result.input_tokens, result.output_tokens) == (30, 13)
    rows = store.conn.execute("SELECT name, is_error FROM tool_calls").fetchall()
    assert [tuple(r) for r in rows] == [("read_file", 0)]


def test_unknown_tool_is_reported_not_raised(tmp_path: Path):
    class Bad(FakeProvider):
        def step(self, tools):
            if not self.results:
                return Turn("", [ToolCall("c1", "rm_rf", {})], "tool_use")
            return Turn(self.results[-1].content, [], "end")

    result = run_agent(Bad(), "x", make_file_tools(tmp_path))
    assert "Unknown tool" in result.text


def test_step_limit(tmp_path: Path):
    class Loops(FakeProvider):
        def step(self, tools):
            return Turn("", [ToolCall("c", "list_dir", {"path": "."})], "tool_use")

    result = run_agent(Loops(), "x", make_file_tools(tmp_path), max_steps=3)
    assert result.stop == "step_limit"


def test_resources_upsert(tmp_path: Path):
    store = Store(tmp_path / "t.db")
    cid = store.new_chat("x", "m")
    store.upsert_resource(cid, "pr", "https://github.com/o/r/pull/1", "#1 Fix", "open")
    store.upsert_resource(cid, "pr", "https://github.com/o/r/pull/1", "#1 Fix", "merged")
    rows = store.resources(cid)
    assert len(rows) == 1 and rows[0]["status"] == "merged"
