from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from juice.providers.base import Provider, ToolCall, ToolResult, ToolSpec, Turn, Usage
from juice.server import create_app
from juice.tools.builtin import make_file_tools


class Scripted(Provider):
    """Reads note.txt once per user turn, then answers with it and the history length."""

    name = "fake"

    def __init__(self, model: str):
        self.model = model
        self.history: list[tuple[str, str]] = []
        self.pending_tool = False

    def add_user_message(self, text: str) -> None:
        self.history.append(("user", text))
        self.pending_tool = True

    def add_assistant_text(self, text: str) -> None:
        self.history.append(("assistant", text))

    def step(self, tools: list[ToolSpec]) -> Turn:
        if self.pending_tool:
            self.pending_tool = False
            return Turn(
                "Looking.",
                [ToolCall("c1", "read_file", {"path": "note.txt"})],
                "tool_use",
                Usage(5, 2),
            )
        users = sum(1 for role, _ in self.history if role == "user")
        return Turn(f"{self.model} turn {users}: {self.last}", [], "end", Usage(7, 3))

    def add_tool_results(self, results: list[ToolResult]) -> None:
        self.last = results[-1].content


@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("JUICE_HOME", str(tmp_path / "home"))
    (tmp_path / "note.txt").write_text("backups at 2am")
    made: list[Scripted] = []

    def factory(model: str) -> Scripted:
        made.append(Scripted(model))
        return made[-1]

    app = create_app(
        tmp_path / "t.db",
        token="s3cret",
        provider_factory=factory,
        tools_factory=lambda: make_file_tools(tmp_path),
    )
    c = TestClient(app, headers={"x-juice-token": "s3cret"})
    c.made = made
    return c


def test_token_required(client):
    assert client.get("/api/chats", headers={"x-juice-token": "nope"}).status_code == 401
    assert client.get("/api/health", headers={}).status_code == 200


def test_chat_turn_over_websocket(client):
    chat = client.post("/api/chats", json={"model": "local:qwen"}).json()
    assert chat["title"] == "New chat"
    with client.websocket_connect(f"/api/chats/{chat['id']}/ws?token=s3cret") as ws:
        ws.send_json({"type": "send", "text": "What does the note say?"})
        events = []
        while True:
            ev = ws.receive_json()
            events.append(ev)
            if ev["type"] in ("done", "error"):
                break
    kinds = [e["type"] for e in events]
    assert kinds == ["started", "text", "tool", "tool_done", "text", "done"]
    assert events[2]["name"] == "read_file"
    done = events[-1]
    assert done["chat"]["title"] == "What does the note say?"
    assert done["chat"]["counts"]["files"] == 1
    roles = [m["role"] for m in done["chat"]["messages"]]
    assert roles == ["user", "assistant", "tool", "assistant"]
    assert done["chat"]["resources"]["file"][0]["ref"] == "note.txt"
    assert done["chat"]["messages"][-1]["text"] == "local:qwen turn 1: backups at 2am"


def test_history_replayed_when_model_changes(client):
    chat = client.post("/api/chats", json={"model": "local:a"}).json()
    url = f"/api/chats/{chat['id']}/ws?token=s3cret"
    for model in ("local:a", "claude:sonnet"):
        with client.websocket_connect(url) as ws:
            ws.send_json({"type": "send", "text": "again", "model": model})
            while (ev := ws.receive_json())["type"] not in ("done", "error"):
                pass
    assert ev["type"] == "done"
    assert ev["chat"]["model"] == "claude:sonnet"
    # New provider got the earlier user turn and answer replayed, so this is turn 2.
    assert ev["chat"]["messages"][-1]["text"].startswith("claude:sonnet turn 2")
    assert client.made[-1].history[1][0] == "assistant"


def test_ws_rejects_bad_token(client):
    chat = client.post("/api/chats", json={}).json()
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/api/chats/{chat['id']}/ws?token=bad") as ws:
            ws.receive_json()


def test_list_search_rename_delete(client):
    a = client.post("/api/chats", json={"title": "Bicep module"}).json()
    client.post("/api/chats", json={"title": "NAS backup"})
    assert [c["title"] for c in client.get("/api/chats", params={"q": "bicep"}).json()] == [
        "Bicep module"
    ]
    client.patch(f"/api/chats/{a['id']}", json={"title": "Hub VNet"})
    assert client.get(f"/api/chats/{a['id']}").json()["title"] == "Hub VNet"
    assert client.delete(f"/api/chats/{a['id']}").json() == {"ok": True}
    assert client.get(f"/api/chats/{a['id']}").status_code == 404


def test_config_saved_to_file(client):
    r = client.put("/api/config", json={"openai_compat_base_url": "http://10.0.0.5:8080/v1"})
    s = r.json()["settings"]["openai_compat_base_url"]
    assert s == {**s, "value": "http://10.0.0.5:8080/v1", "source": "config"}
    assert client.put("/api/config", json={"bogus": "x"}).status_code == 400


def test_pid_alive():
    import os

    from juice.server_main import _pid_alive

    assert _pid_alive(os.getpid())
    assert not _pid_alive(2**22 + 12345)


def test_models_reports_unreachable_local_server(client, monkeypatch):
    monkeypatch.setenv("JUICE_OPENAI_COMPAT_BASE_URL", "http://127.0.0.1:9/v1")
    body = client.get("/api/models").json()
    assert body["local"] == []
    assert body["local_error"].startswith("no answer from the server")
    assert [m["id"] for m in body["claude"]][0] == "claude:opus"
