"""Chat sessions in the terminal: `juice chat` with or without a task."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import typer

from juice.config import setting
from juice.loop import RunResult, replay, run_agent
from juice.providers import make_provider
from juice.providers.base import Provider
from juice.store import Store
from juice.tools import Tool, default_tools

GREY = typer.colors.BRIGHT_BLACK
HELP = """\
/new            start a fresh chat
/model <name>   switch model, e.g. /model claude:sonnet (keeps the conversation)
/help           show this
/exit           leave (Ctrl-D works too)
\"\"\"             start and end a message of several lines
Ctrl-C stops an answer."""


def _plain(text: str) -> str:
    """Drop control characters, so text copied from a web page cannot drive the terminal."""
    return "".join(c for c in text if c in "\n\t" or (c >= " " and not "\x7f" <= c <= "\x9f"))


class ChatError(Exception):
    """Something the user can fix, such as a chat id that does not exist."""


class ChatSession:
    """One conversation: a model, its tools, and where it is saved."""

    def __init__(
        self,
        store: Store,
        model: str | None = None,
        workspace: Path | None = None,
        chat_id: str | None = None,
        latest: bool = False,
        max_steps: int = 30,
        effort: str = "high",
        tools: list[Tool] | None = None,
        title: str | None = None,
    ):
        self.store = store
        self.workspace = workspace
        self.max_steps = max_steps
        self.effort = effort
        self.title = title
        self.last: RunResult | None = None
        self.error = ""
        self.chat_id: str | None = None
        self._streaming = False
        saved = None
        if chat_id:
            saved = store.get_chat(chat_id)
            if saved is None:
                raise ChatError(f"No chat with id {chat_id}. `juice chats` lists them.")
        elif latest:
            saved = next(iter(store.recent_chats(1)), None)
            if saved is None:
                raise ChatError("There is no earlier chat to continue.")
        self.provider = self._make(model or (saved["model"] if saved else setting("default_model")))
        self.tools = default_tools(workspace) if tools is None else tools
        if saved:
            self.chat_id = saved["id"]
            replay(self.provider, store.messages(saved["id"]))

    @property
    def model(self) -> str:
        return f"{self.provider.name}:{self.provider.model}"

    def _make(self, model: str) -> Provider:
        provider = make_provider(model, effort=self.effort)
        provider.on_text = self._write
        return provider

    def _write(self, text: str) -> None:
        self._streaming = True
        typer.echo(_plain(text), nl=False)
        sys.stdout.flush()

    def _on_event(self, kind: str, text: str) -> None:
        if kind == "text":
            # Already on screen if it streamed; otherwise print it now.
            typer.echo("" if self._streaming else _plain(text))
            self._streaming = False
        elif kind == "tool":
            call = json.loads(text)
            args = " ".join(str(v) for v in call["arguments"].values())
            typer.secho(f"  > {call['name']} {_plain(args)[:160]}", fg=GREY)
        elif kind == "tool_done" and json.loads(text)["error"]:
            typer.secho("    failed", fg=GREY)

    def send(self, prompt: str) -> bool:
        """Run one message to its answer. Returns False if it failed or was stopped."""
        if self.chat_id is None:
            self.chat_id = self.store.new_chat(self.title or prompt, self.model)
        mark = self.provider.checkpoint()
        self._streaming = False
        self.last, self.error = None, ""
        try:
            result = run_agent(
                self.provider,
                prompt,
                self.tools,
                self.store,
                self.chat_id,
                self.max_steps,
                self._on_event,
            )
        except KeyboardInterrupt:
            self.provider.rollback(mark)
            typer.secho("\nStopped. That message was dropped from the conversation.", fg=GREY)
            return False
        except Exception as exc:  # noqa: BLE001 - show a clean message instead of a traceback
            self.provider.rollback(mark)
            self.error = f"{type(exc).__name__}: {exc}"
            typer.secho(
                f"\nError from {self.provider.name}: {type(exc).__name__}: {exc}",
                fg=typer.colors.RED,
                err=True,
            )
            if "context" in str(exc).lower():
                typer.echo("This chat may be too long for the model. /new starts a fresh one.")
            return False
        self.last = result
        typer.secho(
            f"\n[{self.provider.model} · {result.steps} steps · {result.input_tokens} in /"
            f" {result.output_tokens} out tokens · stop: {result.stop} · chat {self.chat_id}]",
            fg=GREY,
        )
        if result.stop == "step_limit":
            typer.echo(f"Stopped after {result.steps} steps without finishing. Say 'continue'.")
        return True

    def new(self) -> None:
        self.provider = self._make(self.model)
        self.chat_id = None

    def switch_model(self, model: str) -> None:
        provider = self._make(model)
        if self.chat_id:
            replay(provider, self.store.messages(self.chat_id))
            self.store.update_chat(self.chat_id, model=f"{provider.name}:{provider.model}")
        self.provider = provider


def _read_message() -> str:
    """One message from the user. Text between two \"\"\" lines may span several lines."""
    line = input("\n› ").strip()
    if not line.startswith('"""'):
        return line
    lines = [line[3:]]
    while not lines[-1].rstrip().endswith('"""'):
        lines.append(input("… "))
    lines[-1] = lines[-1].rstrip()[:-3]
    return "\n".join(lines).strip()


def run_interactive(session: ChatSession) -> None:
    try:
        import readline  # noqa: F401 - gives input() arrow keys and history; absent on Windows
    except ImportError:
        pass

    names = ", ".join(t.spec.name for t in session.tools)
    typer.secho(f"Juice · {session.model} · tools: {names}", fg=GREY)
    if session.workspace is None:
        typer.secho("File tools are off in your home folder. -w <folder> allows one.", fg=GREY)
    if session.chat_id:
        typer.secho(f"Continuing chat {session.chat_id}.", fg=GREY)
    typer.secho("/help for commands, /exit to leave.", fg=GREY)

    while True:
        try:
            text = _read_message()
        except EOFError:
            typer.echo()
            break
        except KeyboardInterrupt:
            typer.echo("\n(/exit to leave)")
            continue
        command, _, arg = text.partition(" ")
        if not text:
            continue
        if command in ("/exit", "/quit"):
            break
        if command == "/help":
            typer.echo(HELP)
        elif command == "/new":
            session.new()
            typer.secho("New chat.", fg=GREY)
        elif command == "/model":
            try:
                if arg.strip():
                    session.switch_model(arg.strip())
                typer.secho(f"Model: {session.model}", fg=GREY)
            except Exception as exc:  # noqa: BLE001 - a bad model name must not end the chat
                typer.secho(str(exc), fg=typer.colors.RED, err=True)
        elif command.startswith("/") and "/" not in command[1:]:
            typer.echo(f"Unknown command {command}. /help lists them.")
        else:
            session.send(text)
    if session.chat_id:
        typer.secho(f"Pick it up again with: juice chat --resume {session.chat_id}", fg=GREY)
