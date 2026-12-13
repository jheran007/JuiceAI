"""Local API for the desktop app: REST for chats/settings, a WebSocket per chat for agent turns.

The server only listens on 127.0.0.1. When the desktop app starts it, the app passes a random
token (JUICE_SERVER_TOKEN) and every request must carry it, so other local programs and web
pages cannot drive the agent.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from juice import __version__
from juice.config import (
    SETTINGS,
    data_dir,
    delete_secret,
    get_secret,
    openai_compat_base_url,
    save_config,
    set_secret,
    setting,
    setting_source,
    workspace,
)
from juice.loop import run_agent
from juice.providers import make_provider
from juice.providers.base import Provider
from juice.store import Store
from juice.tools import Tool, default_tools

# Origins the Tauri webview uses on each OS, plus local dev servers.
ALLOWED_ORIGINS = (
    r"^(tauri://localhost|https?://tauri\.localhost|http://(localhost|127\.0\.0\.1)(:\d+)?)$"
)

CLAUDE_MODELS = [
    {"id": "claude:opus", "name": "Claude Opus 5.5", "note": "Deep reasoning, long agentic runs"},
    {"id": "claude:sonnet", "name": "Claude Sonnet 5.5", "note": "Balanced speed and quality"},
    {"id": "claude:haiku", "name": "Claude Haiku 5.5", "note": "Fastest and cheapest"},
    {"id": "claude:fable", "name": "Claude Fable 5.2", "note": "Most capable, hardest work"},
]

SECRET_PROVIDERS = ("anthropic", "openai_compat")


class _Locked:
    """Wraps the store so calls from worker threads and request handlers never interleave."""

    def __init__(self, store: Store):
        self._store = store
        self._lock = threading.RLock()

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._store, name)
        if not callable(attr):
            return attr

        def call(*args: Any, **kwargs: Any) -> Any:
            with self._lock:
                result = attr(*args, **kwargs)
                return [dict(r) for r in result] if isinstance(result, list) else result

        return call


class NewChat(BaseModel):
    model: str | None = None
    title: str | None = None


class ChatPatch(BaseModel):
    model: str | None = None
    title: str | None = None


class SecretBody(BaseModel):
    value: str


def _local_error(exc: Exception) -> str:
    """A short, plain reason the local server can't be listed (no raw exception text)."""
    import openai

    if isinstance(exc, openai.APIConnectionError):
        return "no answer from the server (is it running and reachable?)"
    if isinstance(exc, openai.NotFoundError):
        return "HTTP 404: the URL probably needs to end in /v1"
    if isinstance(exc, openai.AuthenticationError):
        return "HTTP 401: the server rejected the API key"
    if isinstance(exc, openai.APIStatusError):
        return f"HTTP {exc.status_code} from the server"
    return type(exc).__name__


def _norm_model(spec: str) -> str:
    """Accept full Claude ids from older chats (claude:claude-opus-5-5) as-is."""
    return spec.strip() or "claude"


def create_app(
    db_path: Path | None = None,
    token: str | None = None,
    provider_factory: Callable[[str], Provider] = make_provider,
    tools_factory: Callable[[], list[Tool]] | None = None,
) -> FastAPI:
    store = _Locked(Store(db_path or data_dir() / "juice.db"))
    providers: dict[str, tuple[str, Provider]] = {}
    running: set[str] = set()
    tools_for = tools_factory or (lambda: default_tools(workspace()))

    app = FastAPI(title="Juice", version=__version__, docs_url=None, redoc_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=ALLOWED_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def check_token(request: Request) -> None:
        if token and not secrets.compare_digest(request.headers.get("x-juice-token", ""), token):
            raise HTTPException(401, "Missing or wrong token")

    auth = [Depends(check_token)]

    def chat_or_404(chat_id: str) -> dict:
        row = store.get_chat(chat_id)
        if row is None:
            raise HTTPException(404, "No such chat")
        return dict(row)

    def chat_summary(row: dict) -> dict:
        return {
            "id": row["id"],
            "title": row["title"],
            "model": row["model"],
            "created_at": row["created_at"],
            "last_at": row.get("last_at", row["created_at"]),
            "counts": {k: row.get(k, 0) for k in ("prs", "artifacts", "files", "links")},
        }

    def timeline(chat_id: str) -> list[dict]:
        items = []
        for m in store.messages(chat_id):
            if m["role"] == "tool":
                try:
                    data = json.loads(m["content"])
                except json.JSONDecodeError:
                    data = {"name": m["content"], "arguments": {}, "error": False}
                items.append({"id": m["id"], "role": "tool", **data, "at": m["created_at"]})
            elif m["content"]:
                items.append(
                    {"id": m["id"], "role": m["role"], "text": m["content"], "at": m["created_at"]}
                )
        return items

    def resources(chat_id: str) -> dict[str, list[dict]]:
        groups: dict[str, list[dict]] = {"pr": [], "artifact": [], "file": [], "link": []}
        for r in store.resources(chat_id):
            groups.setdefault(r["type"], []).append(
                {k: r[k] for k in ("type", "ref", "title", "status", "updated_at")}
            )
        return groups

    def provider_for(chat_id: str, model: str) -> Provider:
        cached = providers.get(chat_id)
        if cached and cached[0] == model:
            return cached[1]
        provider = provider_factory(model)
        # Replay the saved conversation (user prompts and final answers) into the new provider.
        pending: list[str] = []
        for m in store.messages(chat_id):
            if m["role"] == "user":
                if pending:
                    provider.add_assistant_text("\n\n".join(pending))
                    pending = []
                provider.add_user_message(m["content"])
            elif m["role"] == "assistant" and m["content"]:
                pending.append(m["content"])
        if pending:
            provider.add_assistant_text("\n\n".join(pending))
        providers[chat_id] = (model, provider)
        return provider

    # ---- REST -----------------------------------------------------------------------------

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True, "version": __version__}

    @app.get("/api/config", dependencies=auth)
    def get_config() -> dict:
        return {
            "settings": {
                key: {"value": setting(key), "source": setting_source(key), "help": spec["help"]}
                for key, spec in SETTINGS.items()
            },
            "secrets": {p: bool(get_secret(p)) for p in SECRET_PROVIDERS},
            "data_dir": str(data_dir()),
        }

    @app.put("/api/config", dependencies=auth)
    def put_config(values: dict[str, str | None]) -> dict:
        try:
            save_config(values)
        except KeyError as exc:
            raise HTTPException(400, str(exc)) from exc
        providers.clear()  # pick up a new endpoint on the next turn
        return get_config()

    @app.put("/api/secrets/{provider}", dependencies=auth)
    def put_secret(provider: str, body: SecretBody) -> dict:
        if provider not in SECRET_PROVIDERS:
            raise HTTPException(404, "Unknown provider")
        set_secret(provider, body.value.strip())
        providers.clear()
        return {"ok": True}

    @app.delete("/api/secrets/{provider}", dependencies=auth)
    def remove_secret(provider: str) -> dict:
        if provider not in SECRET_PROVIDERS:
            raise HTTPException(404, "Unknown provider")
        try:
            delete_secret(provider)
        except Exception:  # noqa: BLE001, S110 - already absent is fine
            pass
        providers.clear()
        return {"ok": True}

    @app.get("/api/models", dependencies=auth)
    def models() -> dict:
        from openai import OpenAI

        base_url = openai_compat_base_url()
        local: list[dict] = []
        error = None
        try:
            client = OpenAI(
                base_url=base_url,
                api_key=get_secret("openai_compat") or "not-needed",
                timeout=5.0,
                max_retries=0,
            )
            for m in sorted(m.id for m in client.models.list()):
                local.append({"id": f"local:{m}", "name": m, "note": base_url})
        except Exception as exc:  # noqa: BLE001 - shown in the picker, not fatal
            error = _local_error(exc)
        return {
            "claude": CLAUDE_MODELS,
            "local": local,
            "local_url": base_url,
            "local_error": error,
            "default": setting("default_model"),
        }

    @app.get("/api/chats", dependencies=auth)
    def list_chats(q: str = "", limit: int = 100) -> list[dict]:
        return [chat_summary(r) for r in store.recent_chats(limit, q)]

    @app.post("/api/chats", dependencies=auth)
    def new_chat(body: NewChat) -> dict:
        model = _norm_model(body.model or setting("default_model"))
        chat_id = store.new_chat(body.title or "New chat", model)
        return get_chat(chat_id)

    @app.get("/api/chats/{chat_id}", dependencies=auth)
    def get_chat(chat_id: str) -> dict:
        row = chat_or_404(chat_id)
        res = resources(chat_id)
        summary = chat_summary(row)
        summary["counts"] = {
            k + "s": len(res.get(k, [])) for k in ("pr", "artifact", "file", "link")
        }
        return {
            **summary,
            "messages": timeline(chat_id),
            "resources": res,
            "running": chat_id in running,
        }

    @app.patch("/api/chats/{chat_id}", dependencies=auth)
    def patch_chat(chat_id: str, body: ChatPatch) -> dict:
        chat_or_404(chat_id)
        store.update_chat(chat_id, title=body.title, model=body.model)
        return get_chat(chat_id)

    @app.delete("/api/chats/{chat_id}", dependencies=auth)
    def delete_chat(chat_id: str) -> dict:
        chat_or_404(chat_id)
        if chat_id in running:
            raise HTTPException(409, "This chat is still running")
        store.delete_chat(chat_id)
        providers.pop(chat_id, None)
        return {"ok": True}

    # ---- WebSocket: one agent turn per "send" -----------------------------------------------

    @app.websocket("/api/chats/{chat_id}/ws")
    async def chat_ws(ws: WebSocket, chat_id: str) -> None:
        if token and not secrets.compare_digest(ws.query_params.get("token", ""), token):
            await ws.close(code=4401)
            return
        await ws.accept()
        if store.get_chat(chat_id) is None:
            await ws.send_json({"type": "error", "message": "No such chat"})
            await ws.close()
            return
        loop = asyncio.get_running_loop()
        try:
            while True:
                msg = await ws.receive_json()
                if msg.get("type") != "send" or not str(msg.get("text", "")).strip():
                    continue
                if chat_id in running:
                    await ws.send_json({"type": "error", "message": "Already running"})
                    continue
                await _run_turn(ws, loop, chat_id, str(msg["text"]).strip(), msg.get("model"))
        except WebSocketDisconnect:
            return

    async def _run_turn(
        ws: WebSocket,
        loop: asyncio.AbstractEventLoop,
        chat_id: str,
        text: str,
        model: str | None,
    ) -> None:
        chat = chat_or_404(chat_id)
        model = _norm_model(model or chat["model"])
        if model != chat["model"]:
            store.update_chat(chat_id, model=model)
        if not store.messages(chat_id) and chat["title"] in ("New chat", ""):
            store.update_chat(chat_id, title=text.splitlines()[0][:80])

        queue: asyncio.Queue[dict | None] = asyncio.Queue()

        def emit(kind: str, payload: str) -> None:
            if kind == "text":
                event: dict = {"type": "text", "text": payload}
            elif kind == "tool":
                event = {"type": "tool", **json.loads(payload)}
            elif kind == "tool_done":
                event = {"type": "tool_done", **json.loads(payload)}
            else:
                return
            loop.call_soon_threadsafe(queue.put_nowait, event)

        def work() -> dict:
            try:
                provider = provider_for(chat_id, model)
                result = run_agent(provider, text, tools_for(), store, chat_id, on_event=emit)
                return {
                    "type": "done",
                    "stop": result.stop,
                    "steps": result.steps,
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                }
            except Exception as exc:  # noqa: BLE001 - reported to the app
                providers.pop(chat_id, None)  # history may be half-written; rebuild next time
                return {"type": "error", "message": f"{type(exc).__name__}: {exc}"[:2000]}
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        running.add(chat_id)
        try:
            await ws.send_json({"type": "started", "model": model})
            task = asyncio.create_task(asyncio.to_thread(work))
            while (event := await queue.get()) is not None:
                await ws.send_json(event)
            final = await task
            final["chat"] = get_chat(chat_id)
            await ws.send_json(final)
        finally:
            running.discard(chat_id)

    return app


def serve(host: str = "127.0.0.1", port: int = 8765, token: str | None = None) -> None:
    import uvicorn

    uvicorn.run(
        create_app(token=token),
        host=host,
        port=port,
        log_level="warning",
        ws="websockets-sansio",
        http="h11",
        loop="asyncio",
        lifespan="off",
    )
