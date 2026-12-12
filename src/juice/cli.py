"""Command line interface: `juice chat`, `juice models`, `juice chats`, `juice auth`."""

from __future__ import annotations

from pathlib import Path

import typer

from juice import __version__
from juice.config import data_dir, delete_secret, set_secret
from juice.loop import run_agent
from juice.providers import make_provider
from juice.store import Store
from juice.tools import default_tools

app = typer.Typer(help="Juice: a homelab AI agent harness.", no_args_is_help=True)
auth_app = typer.Typer(help="Store API keys in the OS keychain.")
app.add_typer(auth_app, name="auth")


def _store() -> Store:
    return Store(data_dir() / "juice.db")


@app.command()
def version() -> None:
    """Print the Juice version."""
    typer.echo(f"juice {__version__}")


@app.command()
def chat(
    prompt: str = typer.Argument(..., help="What you want the agent to do."),
    model: str = typer.Option(
        "claude", "--model", "-m", help="claude, claude:sonnet, claude:haiku, or local:<model>"
    ),
    workspace: Path = typer.Option(
        Path("."), "--workspace", "-w", help="Folder the file tools may read."
    ),
    max_steps: int = typer.Option(12, help="Stop after this many model turns."),
    effort: str = typer.Option("high", help="Claude effort: low, medium, high, xhigh, max."),
) -> None:
    """Run one task with the agent and print the answer."""
    provider = make_provider(model, effort=effort)
    store = _store()
    chat_id = store.new_chat(prompt, f"{provider.name}:{provider.model}")

    def on_event(kind: str, text: str) -> None:
        if kind == "tool":
            typer.secho(f"  > {text}", fg=typer.colors.BRIGHT_BLACK)

    try:
        result = run_agent(
            provider, prompt, default_tools(workspace), store, chat_id, max_steps, on_event
        )
    except Exception as exc:  # noqa: BLE001 - show a clean message instead of a traceback
        typer.secho(
            f"Error from {provider.name}: {type(exc).__name__}: {exc}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(1) from exc
    typer.echo(result.text)
    typer.secho(
        f"\n[{provider.model} · {result.steps} steps · {result.input_tokens} in /"
        f" {result.output_tokens} out tokens · stop: {result.stop} · chat {chat_id}]",
        fg=typer.colors.BRIGHT_BLACK,
    )


@app.command()
def models() -> None:
    """List Claude aliases and the local models your Ollama/LM Studio server offers."""
    from juice.providers.anthropic_provider import ALIASES
    from juice.providers.openai_compat import OpenAICompatProvider

    typer.echo("Claude:")
    for alias, model_id in ALIASES.items():
        typer.echo(f"  claude:{alias:<8} {model_id}")
    typer.echo("Local:")
    try:
        for name in OpenAICompatProvider("probe").list_models():
            typer.echo(f"  local:{name}")
    except Exception as exc:  # noqa: BLE001
        typer.echo(f"  (no local server reachable: {type(exc).__name__})")


@app.command()
def chats(limit: int = 20) -> None:
    """Show recent chats and the resources each one produced."""
    store = _store()
    for row in store.recent_chats(limit):
        typer.echo(f"{row['id']}  {row['created_at']}  {row['model']}  {row['tokens']} tok")
        typer.echo(f"    {row['title']}")
        for res in store.resources(row["id"]):
            typer.echo(f"      [{res['type']}] {res['title']}")


@auth_app.command("set")
def auth_set(provider: str = typer.Argument(..., help="anthropic or openai_compat")) -> None:
    """Save an API key to the OS keychain (prompted, never echoed)."""
    value = typer.prompt(f"{provider} API key", hide_input=True)
    set_secret(provider, value.strip())
    typer.echo(f"Saved {provider} key to the OS keychain.")


@auth_app.command("clear")
def auth_clear(provider: str) -> None:
    """Remove a saved API key."""
    delete_secret(provider)
    typer.echo(f"Removed {provider} key.")
