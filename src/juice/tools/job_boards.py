"""Search company job boards through the public feeds behind Greenhouse, Lever, Ashby and
Workday career pages.

The companies come from a text file in the workspace, one per line:

    greenhouse stripe Stripe
    lever      plaid  Plaid
    workday    acme.wd5/Careers  Acme Bank

that is: the system, the company's name in that system's URLs, and a display name. For
Workday the name is the start of the host and the site: acme.wd5.myworkdayjobs.com/Careers.
"""

from __future__ import annotations

import html
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from juice.providers.base import ToolSpec
from juice.tools.builtin import MAX_PAGE_CHARS, Tool, ToolError, html_to_text

BOARDS_FILE = "job-boards.txt"
MAX_LISTED = 80
API = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}?includeCompensation=true",
}
_SLUG = r"([A-Za-z0-9._%-]+)"
_WORKDAY = r"([a-z0-9-]+)\.(wd\d+)"
WORKDAY_PAUSE = 1.0  # seconds between requests; Workday refuses bursts
WORKDAY_LISTED = 10  # per employer
POSTING_URLS = {
    "greenhouse": re.compile(
        rf"https://(?:job-)?boards(?:\.eu)?\.greenhouse\.io/{_SLUG}/jobs/(\d+)"
    ),
    "lever": re.compile(rf"https://jobs\.lever\.co/{_SLUG}/([0-9a-f-]{{36}})"),
    "ashby": re.compile(rf"https://jobs\.ashbyhq\.com/{_SLUG}/([0-9a-f-]{{36}})"),
    "workday": re.compile(
        rf"https://({_WORKDAY})\.myworkdayjobs\.com/(?:[a-z]{{2}}-[A-Z]{{2}}/)?{_SLUG}(/job/[^?#]+)"
    ),
}


@dataclass(frozen=True)
class Board:
    system: str
    slug: str
    company: str


@dataclass(frozen=True)
class Posting:
    company: str
    title: str
    location: str
    posted: date | None
    url: str


def load_boards(path: Path) -> list[Board]:
    boards = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.split("#")[0].strip()
        if not line:
            continue
        system, slug, *name = line.split(maxsplit=2)[:3] if len(line.split()) > 1 else ("", "")
        shape = _WORKDAY + "/" + _SLUG if system == "workday" else _SLUG
        if system not in (*API, "workday") or not re.fullmatch(shape, slug):
            raise ToolError(
                f"{path.name} line {number}: expected '<{'|'.join(API)}|workday> <name in URL>'"
            )
        boards.append(Board(system, slug, name[0] if name else slug))
    return boards


def _day(value: Any) -> date | None:
    try:
        if isinstance(value, int | float):
            return datetime.fromtimestamp(value / 1000, UTC).date()
        return datetime.fromisoformat(str(value)).date()
    except (ValueError, OverflowError, OSError):
        return None


def _join(*parts: Any) -> str:
    return " · ".join(dict.fromkeys(str(p) for p in parts if p))


def parse_board(board: Board, data: Any) -> list[Posting]:
    if board.system == "greenhouse":
        return [
            Posting(
                board.company,
                j["title"],
                (j.get("location") or {}).get("name") or "",
                _day(j.get("first_published") or j.get("updated_at")),
                # Some companies link to their own site; this form always works with job_posting.
                f"https://job-boards.greenhouse.io/{board.slug}/jobs/{j['id']}",
            )
            for j in data["jobs"]
        ]
    if board.system == "lever":
        return [
            Posting(
                board.company,
                j["text"],
                _join((j.get("categories") or {}).get("location"), j.get("workplaceType")),
                _day(j.get("createdAt")),
                j["hostedUrl"],
            )
            for j in data
        ]
    return [
        Posting(
            board.company,
            j["title"],
            _join(
                j.get("location"),
                *(s.get("location") for s in j.get("secondaryLocations") or []),
                "Remote" if j.get("isRemote") else "",
                j.get("workplaceType"),
            ),
            _day(j.get("publishedAt")),
            j["jobUrl"],
        )
        for j in data["jobs"]
        if j.get("isListed", True)
    ]


def _get_json(url: str, search: str | None = None) -> Any:
    headers = {"User-Agent": "juice-agent/0.5"}
    if search is None:
        resp = httpx.get(url, timeout=25, headers=headers)
    else:
        body = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": search}
        resp = httpx.post(url, json=body, timeout=25, headers=headers)
    if resp.status_code == 404:
        raise ToolError("not found (404)")
    if resp.status_code == 429:
        raise ToolError("the site is limiting requests (429); try again later, not now")
    resp.raise_for_status()
    return resp.json()


def _workday_api(host: str, site: str) -> str:
    return f"https://{host}.myworkdayjobs.com/wday/cxs/{host.split('.')[0]}/{site}"


def _words(value: Any) -> list[str]:
    items = value if isinstance(value, list) else [value] if value else []
    return [str(v).lower() for v in items if str(v).strip()]


def _matcher(words: list[str]) -> Callable[[str], bool]:
    """Whole-word match, so "us" does not match "Austin"."""
    if not words:
        return lambda text: True
    pattern = re.compile("|".join(rf"(?<!\w){re.escape(w)}(?!\w)" for w in words), re.IGNORECASE)
    return lambda text: bool(pattern.search(text))


def _describe_workday(host: str, site: str, path: str, feed: Callable[[str], Any]) -> str:
    try:
        j = feed(_workday_api(host, site) + path)["jobPostingInfo"]
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 403:
            raise ToolError("This posting is closed; the employer took it down.") from exc
        raise
    places = _join(j.get("location"), *(j.get("additionalLocations") or []), j.get("remoteType"))
    head = [j["title"], places, _join(j.get("timeType"), j.get("postedOn"))]
    return "\n".join(filter(None, head)) + "\n\n" + html_to_text(j["jobDescription"])


def _describe(system: str, slug: str, job_id: str, feed: Callable[[str], Any]) -> str:
    if system == "greenhouse":
        j = feed(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}")
        head = [j["title"], (j.get("location") or {}).get("name")]
        return "\n".join(filter(None, head)) + "\n\n" + html_to_text(html.unescape(j["content"]))
    if system == "lever":
        j = feed(f"https://api.lever.co/v0/postings/{slug}/{job_id}")
        parts = [j["text"], _join((j.get("categories") or {}).get("location"), j["workplaceType"])]
        parts.append(j.get("descriptionPlain"))
        for section in j.get("lists") or []:
            parts += [section.get("text"), html_to_text(section.get("content") or "")]
        parts.append(j.get("additionalPlain"))
        pay = j.get("salaryRange")
        if pay:
            parts.append(f"Pay: {pay.get('min')} to {pay.get('max')} {pay.get('currency')}")
        return "\n\n".join(p.strip() for p in parts if p)
    for j in feed(API["ashby"].format(slug))["jobs"]:
        if j["id"] == job_id:
            pay = (j.get("compensation") or {}).get("compensationTierSummary")
            place = _join(j.get("location"), j.get("workplaceType"))
            return "\n\n".join(
                filter(None, [j["title"], place, pay and f"Pay: {pay}", j.get("descriptionPlain")])
            )
    raise ToolError("not found: the posting is no longer listed")


def make_job_board_tools(boards_file: Path) -> list[Tool]:
    feeds: dict[str, Any] = {}  # one run reads each feed once

    def feed(url: str) -> Any:
        if url not in feeds:
            feeds[url] = _get_json(url)
        return feeds[url]

    def search(args: dict[str, Any]) -> str:
        if not boards_file.is_file():
            raise ToolError(f"There is no {boards_file.name} in the workspace.")
        boards = [b for b in load_boards(boards_file) if b.system != "workday"]
        title_ok, place_ok = _matcher(_words(args.get("titles"))), _matcher(
            _words(args.get("locations"))
        )
        days = args.get("posted_within_days")
        since = datetime.now(UTC).date() - timedelta(days=int(days)) if days else None

        def read(board: Board) -> list[Posting] | str:
            try:
                return parse_board(board, feed(API[board.system].format(board.slug)))
            except Exception as exc:  # noqa: BLE001 - one dead board must not hide the others
                return f"{board.company} ({type(exc).__name__}: {str(exc)[:80]})"

        with ThreadPoolExecutor(8) as pool:
            answers = list(pool.map(read, boards))
        failed = [a for a in answers if isinstance(a, str)]
        everything = [p for a in answers if not isinstance(a, str) for p in a]
        found = [
            p
            for p in everything
            if title_ok(p.title)
            and place_ok(p.location)
            and (since is None or p.posted is None or p.posted >= since)
        ]
        found.sort(key=lambda p: p.posted or date.min, reverse=True)
        lines = [
            f"Read {len(boards) - len(failed)} of {len(boards)} boards, {len(everything)} open"
            f" jobs. {len(found)} match."
        ]
        if failed:
            lines.append("Could not read: " + "; ".join(failed))
        if len(found) > MAX_LISTED:
            lines.append(f"Showing the newest {MAX_LISTED}. Narrow the search to see the rest.")
        lines += [
            f"- {p.title} | {p.company} | {p.location or 'no location given'} |"
            f" posted {p.posted or 'unknown'} | {p.url}"
            for p in found[:MAX_LISTED]
        ]
        return "\n".join(lines)

    def workday(args: dict[str, Any]) -> str:
        query = str(args.get("query", "")).strip()
        if not query:
            raise ToolError("Give a search query.")
        if not boards_file.is_file():
            raise ToolError(f"There is no {boards_file.name} in the workspace.")
        boards = [b for b in load_boards(boards_file) if b.system == "workday"]
        lines, failed = [], []
        for i, board in enumerate(boards):
            if i:
                time.sleep(WORKDAY_PAUSE)
            host, site = board.slug.split("/")
            try:
                jobs = _get_json(_workday_api(host, site) + "/jobs", search=query)["jobPostings"]
            except Exception as exc:  # noqa: BLE001 - one dead site must not hide the others
                failed.append(f"{board.company} ({str(exc)[:80] or type(exc).__name__})")
                continue
            lines += [
                f"- {j['title']} | {board.company} | {j.get('locationsText') or 'see posting'} |"
                f" {j.get('postedOn') or 'date unknown'} |"
                f" https://{host}.myworkdayjobs.com/{site}{j['externalPath']}"
                for j in [j for j in jobs if j.get("title")][:WORKDAY_LISTED]
            ]
        head = [f"Searched {len(boards) - len(failed)} of {len(boards)} employers."]
        if failed:
            head.append("Could not read: " + "; ".join(failed))
        return "\n".join(head + lines)

    def posting(args: dict[str, Any]) -> str:
        url = str(args.get("url", ""))
        for system, pattern in POSTING_URLS.items():
            match = pattern.match(url)
            if match:
                try:
                    if system == "workday":
                        host, _, _, site, path = match.groups()
                        return _describe_workday(host, site, path, feed)[:MAX_PAGE_CHARS]
                    return _describe(system, *match.groups(), feed)[:MAX_PAGE_CHARS]
                except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
                    raise ToolError(f"Could not read it: {type(exc).__name__}: {exc}") from exc
        raise ToolError(
            "Not a Greenhouse, Lever, Ashby or Workday posting. Use http_get for other pages."
        )

    words = {"type": "array", "items": {"type": "string"}}
    return [
        Tool(
            ToolSpec(
                "job_board_search",
                "List open jobs across the company boards in job-boards.txt. A job matches when "
                "its title contains any of `titles` and its location any of `locations`. Returns "
                "title, company, location, date and link; read one in full with job_posting.",
                {
                    "type": "object",
                    "properties": {
                        "titles": {**words, "description": 'e.g. ["architect", "head of cloud"]'},
                        "locations": {**words, "description": 'e.g. ["remote", "ohio"]'},
                        "posted_within_days": {"type": "integer"},
                    },
                    "required": ["titles"],
                    "additionalProperties": False,
                },
            ),
            search,
        ),
        Tool(
            ToolSpec(
                "workday_search",
                "Search the Workday career sites of the employers in job-boards.txt. Returns the "
                f"{WORKDAY_LISTED} best matches per employer in any country, so check the "
                "location. Slow on purpose: use one or two broad queries, not many.",
                {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": 'e.g. "cloud architect"'}
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
            ),
            workday,
        ),
        Tool(
            ToolSpec(
                "job_posting",
                "Read the full text of one Greenhouse, Lever, Ashby or Workday (myworkdayjobs.com) "
                "job posting by its link.",
                {
                    "type": "object",
                    "properties": {"url": {"type": "string"}},
                    "required": ["url"],
                    "additionalProperties": False,
                },
            ),
            posting,
        ),
    ]
