"""Command line interface: `juice chat`, `juice models`, `juice chats`, `juice auth`."""

from __future__ import annotations

import os
from pathlib import Path

import typer

from juice import __version__
from juice.config import (
    SETTINGS,
    config_path,
    data_dir,
    delete_secret,
    save_config,
    set_secret,
    setting,
    setting_source,
)
from juice.store import Store

app = typer.Typer(help="Juice: a homelab AI agent harness.", no_args_is_help=True)
auth_app = typer.Typer(help="Store API keys in the OS keychain.")
app.add_typer(auth_app, name="auth")
config_app = typer.Typer(help="Show or change saved settings (config.json).")
app.add_typer(config_app, name="config")
job_app = typer.Typer(help="Run saved jobs, now or on a schedule. `juice jobs` lists them.")
app.add_typer(job_app, name="job")


def _store() -> Store:
    return Store(data_dir() / "juice.db")


@app.command()
def version() -> None:
    """Print the Juice version."""
    typer.echo(f"juice {__version__}")


@app.command()
def chat(
    prompt: str = typer.Argument(None, help="A task to run once. Leave out to chat."),
    model: str = typer.Option(
        None,
        "--model",
        "-m",
        help="claude, claude:sonnet, claude:haiku, or local:<model>"
        " (default: the default_model setting)",
    ),
    workspace: Path = typer.Option(
        None,
        "--workspace",
        "-w",
        help="Folder the file tools may read (default: this folder, unless it is your home folder)",
    ),
    resume: str = typer.Option(None, "--resume", "-r", help="Continue a saved chat by its id."),
    last: bool = typer.Option(False, "--continue", "-c", help="Continue your latest chat."),
    max_steps: int = typer.Option(None, help="Model turns per message (default 12, 30 in a chat)"),
    effort: str = typer.Option("high", help="Claude effort: low, medium, high, xhigh, max."),
) -> None:
    """Chat with the agent, or give it one task and print the answer."""
    from juice.chat import ChatError, ChatSession, run_interactive

    # From a launcher the current folder is often the home folder. Reading all of it is a big
    # thing to hand an agent that also browses the web, so that has to be asked for with -w.
    if workspace is None and Path.cwd().resolve() != Path.home().resolve():
        workspace = Path(".")
    try:
        session = ChatSession(
            _store(),
            model=model,
            workspace=workspace,
            chat_id=resume,
            latest=last,
            max_steps=max_steps or (30 if prompt is None else 12),
            effort=effort,
        )
    except (ChatError, ValueError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(2) from exc
    if prompt is None:
        run_interactive(session)
    elif not session.send(prompt):
        raise typer.Exit(1)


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


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Address to listen on."),
    port: int = typer.Option(8765, help="Port to listen on."),
) -> None:
    """Run the local API the desktop app talks to."""
    from juice.server import serve as run_server

    if host not in ("127.0.0.1", "localhost", "::1"):
        typer.secho("Warning: listening beyond this machine.", fg=typer.colors.YELLOW, err=True)
    token = os.environ.get("JUICE_SERVER_TOKEN") or None
    typer.echo(f"Juice API on http://{host}:{port} (token {'set' if token else 'off'})")
    run_server(host, port, token)


@config_app.command("show")
def config_show() -> None:
    """Show every setting, its value and where it came from."""
    typer.echo(f"File: {config_path()}")
    for key in SETTINGS:
        typer.echo(f"  {key:<24} {setting(key) or '(home folder)'}  [{setting_source(key)}]")


@config_app.command("set")
def config_set(
    key: str = typer.Argument(..., help=", ".join(SETTINGS)),
    value: str = typer.Argument(..., help="New value. Use \"\" to clear it."),
) -> None:
    """Save a setting, e.g. `juice config set openai_compat_base_url http://host:8080/v1`."""
    try:
        save_config({key: value})
    except KeyError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"{key} = {setting(key)}  [{setting_source(key)}]")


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


# ---- Jobs ----------------------------------------------------------------------------------


@app.command("jobs")
def jobs_list() -> None:
    """List saved jobs, when they run and how the last run went."""
    from juice.jobs import JobError, is_scheduled, job_names, jobs_dir, last_run, load_job

    names = job_names()
    if not names:
        typer.echo(f"No jobs yet. Put <name>.toml and <name>.md in {jobs_dir()}")
    for name in names:
        try:
            job = load_job(name)
        except JobError as exc:
            typer.echo(f"{name}  (broken: {exc})")
            continue
        when = f"{job.days} at {job.at}" if is_scheduled(name) else "not scheduled"
        last = last_run(name)
        result = "never run"
        if last:
            result = f"last run {last['at']}: " + ("finished" if last["ok"] else last["problem"])
        typer.echo(f"{name}  {when}  {result}")


def _job_or_exit(action):
    from juice.jobs import JobError

    try:
        return action()
    except JobError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(2) from exc


@job_app.command("run")
def job_run(name: str) -> None:
    """Run a saved job now."""
    from juice.jobs import load_job, run_job

    job = _job_or_exit(lambda: load_job(name))
    if not run_job(job, _store()):
        raise typer.Exit(1)


@job_app.command("last")
def job_last(name: str) -> None:
    """Print the report of a job's last run."""
    from juice.jobs import last_run

    last = last_run(name)
    if not last:
        typer.secho(f"{name} has not run yet.", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)
    typer.echo(Path(last["report"]).read_text(encoding="utf-8"))


@job_app.command("schedule")
def job_schedule(name: str) -> None:
    """Run a job at the `at` and `days` in its settings (macOS)."""
    from juice.jobs import load_job, schedule

    job = _job_or_exit(lambda: load_job(name))
    _job_or_exit(lambda: schedule(job))
    typer.echo(f"{name} runs {job.days} at {job.at}.")


@job_app.command("unschedule")
def job_unschedule(name: str) -> None:
    """Stop running a job on its schedule. The job itself stays."""
    from juice.jobs import unschedule

    typer.echo(f"{name} is off the schedule." if unschedule(name) else f"{name} was not scheduled.")
