import plistlib
import sys

import pytest
from typer.testing import CliRunner

from juice import chat as chat_mod
from juice import jobs
from juice.cli import app
from juice.jobs import JobError, load_job, parse_days
from juice.providers.base import Provider, ToolCall, Turn, Usage
from juice.tools import ToolError
from juice.tools import job_boards as jb
from juice.tools.files import make_write_tools


class Scripted(Provider):
    name = "local"
    model = "test"

    def __init__(self, turns):
        self._messages = []
        self.turns = turns
        self.offered = []

    def add_user_message(self, text):
        self._messages.append(text)

    def add_tool_results(self, results):
        self._messages.append(results)

    def step(self, tools):
        self.offered = [t.name for t in tools]
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return turn


def say(text, stop="end"):
    return Turn(text, [], stop, Usage(1, 1))


@pytest.fixture
def workspace(tmp_path):
    folder = tmp_path / "ws"
    folder.mkdir()
    (folder / "tracker.md").write_text("# Tracker\n\n(empty)\n")
    (jobs.jobs_dir() / "scan.md").write_text("Do the scan.")
    (jobs.jobs_dir() / "scan.toml").write_text(
        f"workspace = '{folder}'\nwrite = ['tracker.md', 'apps/']\ntools = ['job_boards']\n"
        "at = '07:00'\n"
    )
    return folder


def run_with(monkeypatch, *turns):
    provider = Scripted(list(turns))
    monkeypatch.setattr(chat_mod, "make_provider", lambda spec, effort="high": provider)
    return provider, CliRunner().invoke(app, ["job", "run", "scan"])


def test_run_edits_the_tracker_and_saves_a_report(monkeypatch, workspace):
    edit = ToolCall("1", "replace_in_file", {"path": "tracker.md", "old": "(empty)", "new": "- A"})
    provider, result = run_with(
        monkeypatch, Turn("", [edit], "tool_use", Usage(1, 1)), say("One new role.")
    )
    assert result.exit_code == 0, result.output
    assert provider._messages[0] == "Do the scan."
    assert {"job_board_search", "job_posting", "create_file"} <= set(provider.offered)
    assert (workspace / "tracker.md").read_text() == "# Tracker\n\n- A\n"
    backups = list((jobs.jobs_dir() / "scan.backups").iterdir())
    assert [b.read_text() for b in backups] == ["# Tracker\n\n(empty)\n"]
    assert "One new role." in CliRunner().invoke(app, ["job", "last", "scan"]).output
    assert "finished" in CliRunner().invoke(app, ["jobs"]).output


@pytest.mark.parametrize(
    ("turn", "expected"),
    [(RuntimeError("boom"), "boom"), (say("half", "max_tokens"), "stopped early")],
)
def test_a_failed_run_says_so(monkeypatch, workspace, turn, expected):
    _, result = run_with(monkeypatch, turn)
    assert result.exit_code == 1
    report = CliRunner().invoke(app, ["job", "last", "scan"]).output
    assert "did not finish" in report and expected in report


def test_unreachable_model_is_reported(monkeypatch, workspace):
    monkeypatch.setattr(jobs.time, "sleep", lambda s: None)
    provider = Scripted([])
    provider.list_models = lambda: 1 / 0
    with pytest.raises(JobError, match="did not answer"):
        jobs._wait_for_model(provider)


def test_bad_settings_are_refused(workspace):
    path = jobs.jobs_dir() / "scan.toml"
    path.write_text(f"workspace = '{workspace}'\nwrites = ['x']\n")
    with pytest.raises(JobError, match="unknown setting writes"):
        load_job("scan")
    with pytest.raises(JobError):
        load_job("../scan")


def test_write_tools_stay_inside_what_the_job_allows(tmp_path):
    (tmp_path / "resume.md").write_text("mine")
    (tmp_path / "t.md").write_text("a a b")
    create, replace = make_write_tools(tmp_path, ["t.md", "apps/"], tmp_path / "bak")
    assert "Created" in create.run({"path": "apps/x.md", "content": "hi"})
    for path in ("resume.md", "apps/../resume.md", "../out.md", "apps", "apps/run.sh"):
        with pytest.raises(ToolError):
            create.run({"path": path, "content": "x"})
    with pytest.raises(ToolError):
        replace.run({"path": "resume.md", "old": "mine", "new": "x"})
    with pytest.raises(ToolError, match="2 times"):
        replace.run({"path": "t.md", "old": "a", "new": "c"})
    with pytest.raises(ToolError, match="exists"):
        create.run({"path": "t.md", "content": "x"})
    assert (tmp_path / "resume.md").read_text() == "mine"


def test_days():
    assert parse_days("mon-fri") == [1, 2, 3, 4, 5]
    assert parse_days("fri-mon") == [0, 1, 5, 6]
    assert parse_days("Mon, wed") == [1, 3]
    with pytest.raises(JobError):
        parse_days("weekdays")


def test_schedule_and_unschedule(monkeypatch, tmp_path, workspace):
    calls = []

    def launchctl(*args):
        calls.append(args[0])
        return jobs.subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(jobs.os, "getuid", lambda: 501, raising=False)
    monkeypatch.setattr(jobs.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(jobs.shutil, "which", lambda name: "/bin/juice")
    monkeypatch.setattr(jobs, "_launchctl", launchctl)
    jobs.schedule(load_job("scan"))
    agent = plistlib.loads(jobs._agent_path("scan").read_bytes())
    assert agent["ProgramArguments"][-4:] == ["/bin/juice", "job", "run", "scan"]
    assert {"Weekday": 5, "Hour": 7, "Minute": 0} in agent["StartCalendarInterval"]
    assert len(agent["StartCalendarInterval"]) == 5
    assert jobs.unschedule("scan") and not jobs.is_scheduled("scan")
    assert calls == ["bootout", "bootstrap", "bootout"]


FEEDS = {
    "greenhouse": {
        "jobs": [
            {
                "id": 1,
                "title": "Principal Cloud Architect",
                "location": {"name": "Remote, US"},
                "first_published": "2099-01-02T00:00:00-05:00",
            },
            {
                "id": 2,
                "title": "Cloud Architect",
                "location": {"name": "Austin"},
                "first_published": "2099-01-01T00:00:00-05:00",
            },
        ]
    },
    "ashby": {
        "jobs": [
            {
                "id": "0" * 36,
                "title": "AI Architect",
                "location": "New York",
                "isRemote": True,
                "publishedAt": "2000-01-01T00:00:00Z",
                "jobUrl": f"https://jobs.ashbyhq.com/b/{'0' * 36}",
                "descriptionPlain": "Build it.",
            }
        ]
    },
}


@pytest.fixture
def board_tools(tmp_path, monkeypatch):
    def get(url, search=None):
        if "gone.wd1" in url:
            request = jb.httpx.Request("GET", url)
            raise jb.httpx.HTTPStatusError(
                "403", request=request, response=jb.httpx.Response(403, request=request)
            )
        if search:
            assert url == "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Jobs/jobs"
            path = "/job/Ohio/Lead-Architect_R-1"
            return {"jobPostings": [{"title": "Lead Architect", "externalPath": path}, {}]}
        if "/wday/cxs/acme/Jobs/job/Ohio/Lead-Architect_R-1" in url:
            info = {"title": "Lead Architect", "jobDescription": "<p>Own Azure.</p>"}
            return {"jobPostingInfo": info}
        if "lever" in url:
            raise ToolError("not found (404)")
        if url.endswith("/jobs/1"):
            content = "&lt;p&gt;Run &lt;b&gt;AKS&lt;/b&gt;&lt;/p&gt;"
            return {**FEEDS["greenhouse"]["jobs"][0], "content": content}
        return FEEDS["ashby" if "ashby" in url else "greenhouse"]

    monkeypatch.setattr(jb, "_get_json", get)
    path = tmp_path / "job-boards.txt"
    path.write_text(
        "# mine\ngreenhouse a Acme Co\nashby b\nlever c Gone\nworkday acme.wd5/Jobs Acme Bank\n"
    )
    monkeypatch.setattr(jb, "WORKDAY_PAUSE", 0)
    return jb.make_job_board_tools(path)


def test_board_search(board_tools):
    search = board_tools[0]
    out = search.run({"titles": ["architect"], "locations": ["us", "remote"]})
    assert "Read 2 of 3 boards, 3 open jobs. 2 match." in out
    assert "Could not read: Gone" in out
    assert "Principal Cloud Architect | Acme Co" in out and "Austin" not in out
    recent = search.run({"titles": ["architect"], "posted_within_days": 7})
    assert "AI Architect" not in recent


def test_reading_a_posting(board_tools):
    read = board_tools[2]
    assert "Run AKS" in read.run({"url": "https://job-boards.greenhouse.io/a/jobs/1"})
    assert "Build it." in read.run({"url": f"https://jobs.ashbyhq.com/b/{'0' * 36}"})
    with pytest.raises(ToolError, match="Not a"):
        read.run({"url": "https://example.com/jobs/1"})


def test_workday(board_tools):
    _, search, read = board_tools
    out = search.run({"query": "architect"})
    link = "https://acme.wd5.myworkdayjobs.com/Jobs/job/Ohio/Lead-Architect_R-1"
    assert "Searched 1 of 1" in out and link in out
    assert "Own Azure." in read.run({"url": link})
    assert "Own Azure." in read.run({"url": link.replace("/Jobs/", "/en-US/Jobs/")})
    with pytest.raises(ToolError, match="closed"):
        read.run({"url": "https://gone.wd1.myworkdayjobs.com/Jobs/job/X/Y_1"})


def test_bad_board_line(tmp_path):
    path = tmp_path / "job-boards.txt"
    path.write_text("monster acme\n")
    with pytest.raises(ToolError, match="line 1"):
        jb.load_boards(path)
