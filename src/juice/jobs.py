"""Saved jobs: instructions the agent runs on its own, by hand or on a schedule.

A job is two files in <data folder>/jobs: `<name>.toml` (settings) and the prompt it names.
Every run is a new chat, so a job never fills up its own context over time.
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field, fields
from datetime import datetime
from pathlib import Path

import typer

from juice.chat import ChatSession
from juice.config import data_dir, setting
from juice.providers.base import Provider
from juice.store import Store
from juice.tools import Tool, default_tools
from juice.tools.files import make_write_tools
from juice.tools.job_boards import BOARDS_FILE, make_job_board_tools

DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]  # launchd counts from Sunday


class JobError(Exception):
    """A problem with a job the user can fix."""


@dataclass
class Job:
    name: str
    workspace: str
    prompt: str = ""
    model: str = ""
    write: list[str] = field(default_factory=list)  # files, or folders ending in /
    tools: list[str] = field(default_factory=list)  # extra tools: "job_boards"
    max_steps: int = 60
    at: str = ""  # HH:MM, local time
    days: str = "mon-fri"

    @property
    def folder(self) -> Path:
        return Path(self.workspace).expanduser()

    def instructions(self) -> str:
        path = jobs_dir() / (self.prompt or f"{self.name}.md")
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            raise JobError(f"{path} is missing.") from exc


def jobs_dir() -> Path:
    path = data_dir() / "jobs"
    path.mkdir(exist_ok=True)
    return path


def job_names() -> list[str]:
    return sorted(p.stem for p in jobs_dir().glob("*.toml"))


def load_job(name: str) -> Job:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
        raise JobError("Job names use lowercase letters, digits and dashes.")
    path = jobs_dir() / f"{name}.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise JobError(f"No job called {name}. Looked for {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise JobError(f"{path}: {exc}") from exc
    known = {f.name for f in fields(Job)} - {"name"}
    if unknown := set(data) - known:
        raise JobError(f"{path}: unknown setting {', '.join(sorted(unknown))}")
    if not data.get("workspace"):
        raise JobError(f"{path}: `workspace` is required.")
    if extra := set(data.get("tools", [])) - {"job_boards"}:
        raise JobError(f"{path}: unknown tool {', '.join(sorted(extra))}")
    job = Job(name=name, **data)
    if not job.folder.is_dir():
        raise JobError(f"{path}: {job.folder} is not a folder.")
    return job


def job_tools(job: Job) -> list[Tool]:
    tools = default_tools(job.folder)
    if "job_boards" in job.tools:
        tools += make_job_board_tools(job.folder / BOARDS_FILE)
    if job.write:
        tools += make_write_tools(job.folder, job.write, jobs_dir() / f"{job.name}.backups")
    return tools


# ---- Running -------------------------------------------------------------------------------


def last_run(name: str) -> dict | None:
    try:
        return json.loads((jobs_dir() / f"{name}.last.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _wait_for_model(provider: Provider, tries: int = 10, pause: float = 30) -> None:
    """A Mac that just woke up may not have its network back yet."""
    list_models = getattr(provider, "list_models", None)
    if list_models is None:
        return
    for left in range(tries - 1, -1, -1):
        try:
            list_models()
            return
        except Exception as exc:  # noqa: BLE001 - any failure means "not reachable yet"
            if not left:
                raise JobError(f"The model server did not answer: {type(exc).__name__}") from exc
            time.sleep(pause)


def run_job(job: Job, store: Store) -> bool:
    """Run a job once and save its report. Returns False if it did not finish."""
    started = datetime.now()
    session = None
    problem, answer = "", ""
    try:
        session = ChatSession(
            store,
            model=job.model or setting("default_model"),
            workspace=job.folder,
            max_steps=job.max_steps,
            tools=job_tools(job),
            title=f"{job.name} {started:%Y-%m-%d %H:%M}",
        )
        _wait_for_model(session.provider)
        if session.send(job.instructions()):
            answer = session.last.text
            if session.last.stop != "end":
                problem = f"it stopped early ({session.last.stop})"
        else:
            problem = session.error or "it was stopped"
    except (JobError, ValueError) as exc:
        problem = str(exc)

    minutes = (datetime.now() - started).total_seconds() / 60
    text = answer.strip()
    if problem:
        text = f"**This run did not finish: {problem}.**\n\n{text}".strip()
    footer = f"_{job.name} · {started:%Y-%m-%d %H:%M} · {minutes:.0f} min_"
    report = job.folder / "reports" / f"{started:%Y-%m-%d-%H%M}-{job.name}.md"
    report.parent.mkdir(exist_ok=True)
    report.write_text(f"{text}\n\n{footer}\n", encoding="utf-8")
    state = {
        "at": started.isoformat(timespec="seconds"),
        "ok": not problem,
        "problem": problem,
        "report": str(report),
        "chat_id": session.chat_id if session else None,
    }
    (jobs_dir() / f"{job.name}.last.json").write_text(json.dumps(state, indent=2), encoding="utf-8")
    typer.echo(f"\n{'Finished' if not problem else 'Did not finish: ' + problem}. Report: {report}")
    return not problem


# ---- Scheduling (macOS launchd) ------------------------------------------------------------


def parse_days(text: str) -> list[int]:
    out: list[int] = []
    for part in text.lower().replace(" ", "").split(","):
        first, _, last = part.partition("-")
        if first not in DAYS or (last and last not in DAYS):
            raise JobError(f"Cannot read days '{text}'. Use for example mon-fri or mon,wed.")
        i, end = DAYS.index(first), DAYS.index(last or first)
        out.append(i)
        while i != end:
            i = (i + 1) % 7
            out.append(i)
    return sorted(set(out))


def _label(name: str) -> str:
    return f"lab.juice.job.{name}"


def _agent_path(name: str) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{_label(name)}.plist"


def launch_agent(job: Job, juice: str) -> dict:
    match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", job.at)
    if not match:
        raise JobError(f'Set `at = "07:00"` in {jobs_dir() / job.name}.toml first.')
    hour, minute = int(match[1]), int(match[2])
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
    if os.environ.get("JUICE_HOME"):
        env["JUICE_HOME"] = os.environ["JUICE_HOME"]
    log = str(jobs_dir() / f"{job.name}.log")
    return {
        "Label": _label(job.name),
        # caffeinate keeps the Mac from idling to sleep in the middle of a run.
        "ProgramArguments": ["/usr/bin/caffeinate", "-i", juice, "job", "run", job.name],
        "StartCalendarInterval": [
            {"Weekday": d, "Hour": hour, "Minute": minute} for d in parse_days(job.days)
        ],
        "EnvironmentVariables": env,
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }


def is_scheduled(name: str) -> bool:
    return sys.platform == "darwin" and _agent_path(name).exists()


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    command = ["/bin/launchctl", *args]  # no shell; job names are checked by load_job
    return subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603


def schedule(job: Job) -> None:
    if sys.platform != "darwin":
        raise JobError(
            f"Scheduling is macOS only for now. Run `juice job run {job.name}` from cron "
            "or Task Scheduler instead."
        )
    juice = shutil.which("juice")
    if not juice:
        raise JobError("The `juice` command is not on your PATH.")
    agent = launch_agent(job, juice)
    path = _agent_path(job.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    _launchctl("bootout", f"gui/{os.getuid()}/{_label(job.name)}")
    path.write_bytes(plistlib.dumps(agent))
    done = _launchctl("bootstrap", f"gui/{os.getuid()}", str(path))
    if done.returncode:
        path.unlink()
        raise JobError(f"launchd refused the schedule: {done.stderr.strip()}")


def unschedule(name: str) -> bool:
    if not is_scheduled(name):
        return False
    _launchctl("bootout", f"gui/{os.getuid()}/{_label(name)}")
    _agent_path(name).unlink(missing_ok=True)
    return True
