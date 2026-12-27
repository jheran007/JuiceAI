"""Built-in read-only tools.

Safety rules:
- File tools only see files inside the workspace folder (no `..`, no symlink escapes).
- web_search only talks to the SearXNG server you configured (`searxng_url`).
- http_get only allows http/https, caps response size, and by default refuses private,
  loopback and link-local addresses so a prompt-injected URL cannot probe your LAN.
  Set JUICE_ALLOW_PRIVATE_HTTP=1 to allow homelab addresses on purpose.
- Nothing here writes, deletes or runs commands. Those tools arrive in later phases,
  inside a sandbox and behind an approval prompt.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from juice.config import setting
from juice.providers.base import ToolSpec

MAX_FILE_BYTES = 200_000
MAX_HTTP_BYTES = 200_000
MAX_HTML_BYTES = 3_000_000  # raw HTML is mostly markup; only its text goes to the model
MAX_PAGE_CHARS = 40_000
MAX_SEARCH_RESULTS = 8
HTTP_TIMEOUT = 15.0


class ToolError(Exception):
    """A tool failed in a way the model should hear about."""


@dataclass
class Tool:
    spec: ToolSpec
    run: Callable[[dict[str, Any]], str]


def _resolve_inside(root: Path, rel: str) -> Path:
    root = root.resolve()
    target = (root / rel).resolve()
    if target != root and root not in target.parents:
        raise ToolError(f"Path is outside the workspace: {rel}")
    return target


def make_file_tools(workspace: Path) -> list[Tool]:
    def read_file(args: dict[str, Any]) -> str:
        path = _resolve_inside(workspace, str(args.get("path", "")))
        if not path.is_file():
            raise ToolError(f"Not a file: {args.get('path')}")
        data = path.read_bytes()[:MAX_FILE_BYTES]
        return data.decode("utf-8", errors="replace")

    def list_dir(args: dict[str, Any]) -> str:
        path = _resolve_inside(workspace, str(args.get("path", ".")))
        if not path.is_dir():
            raise ToolError(f"Not a folder: {args.get('path')}")
        entries = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        return "\n".join(p.name + ("/" if p.is_dir() else "") for p in entries[:500])

    path_schema = {
        "type": "object",
        "properties": {"path": {"type": "string", "description": "Path relative to workspace"}},
        "required": ["path"],
        "additionalProperties": False,
    }
    return [
        Tool(
            ToolSpec("read_file", "Read a UTF-8 text file in the workspace.", path_schema),
            read_file,
        ),
        Tool(ToolSpec("list_dir", "List a folder in the workspace.", path_schema), list_dir),
    ]


def _is_public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise ToolError(f"Cannot resolve host: {host}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
            or not ip.is_global  # includes 100.64.0.0/10, which Tailscale uses
        ):
            return False
    return True


def check_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ToolError("Only http and https URLs are allowed.")
    if os.environ.get("JUICE_ALLOW_PRIVATE_HTTP") != "1" and not _is_public_host(parsed.hostname):
        raise ToolError(
            "Private or local addresses are blocked. Set JUICE_ALLOW_PRIVATE_HTTP=1 to allow."
        )


class _PageText(HTMLParser):
    """Collects the readable text of a page, without scripts, styles or markup."""

    SKIP = {"script", "style", "noscript", "template", "svg"}
    BLOCK = {
        "article", "br", "dd", "div", "dt", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ol", "p",
        "pre", "section", "table", "title", "tr", "ul",
    }  # fmt: skip

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping: str | None = None

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if self._skipping:
            return
        if tag in self.SKIP:
            self._skipping = tag
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        if not self._skipping and tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == self._skipping:
            self._skipping = None
        elif not self._skipping and tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _PageText()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)


def http_get(args: dict[str, Any]) -> str:
    url = str(args.get("url", ""))
    check_url(url)
    # Follow redirects by hand so every hop is checked.
    with httpx.Client(timeout=HTTP_TIMEOUT, follow_redirects=False) as client:
        for _ in range(5):
            with client.stream("GET", url, headers={"User-Agent": "juice-agent/0.1"}) as resp:
                if resp.is_redirect and "location" in resp.headers:
                    url = str(resp.url.join(resp.headers["location"]))
                    check_url(url)
                    continue
                is_html = "html" in resp.headers.get("content-type", "").lower()
                limit = MAX_HTML_BYTES if is_html else MAX_HTTP_BYTES
                body = b""
                for chunk in resp.iter_bytes():
                    body += chunk
                    if len(body) >= limit:
                        break
                text = body[:limit].decode(resp.charset_encoding or "utf-8", errors="replace")
                if is_html:
                    text = html_to_text(text)
                    if len(text) > MAX_PAGE_CHARS:
                        text = text[:MAX_PAGE_CHARS] + "\n[page cut here]"
                return f"HTTP {resp.status_code}\n\n{text}"
    raise ToolError("Too many redirects.")


HTTP_TOOL = Tool(
    ToolSpec(
        "http_get",
        "Fetch a public web page or API over HTTP(S). Web pages come back as plain text.",
        {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
            "additionalProperties": False,
        },
    ),
    http_get,
)


def make_search_tool(base_url: str) -> Tool:
    """Web search through a SearXNG server. The address is the user's own setting, so unlike
    http_get it may be on the LAN; the model only controls the query."""

    def web_search(args: dict[str, Any]) -> str:
        query = str(args.get("query", "")).strip()
        if not query:
            raise ToolError("Give a search query.")
        try:
            resp = httpx.get(
                f"{base_url.rstrip('/')}/search",
                params={"q": query, "format": "json"},
                timeout=HTTP_TIMEOUT,
            )
            resp.raise_for_status()
            results = resp.json()["results"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise ToolError(f"Web search failed: {type(exc).__name__}: {exc}") from exc
        if not results:
            return "No results."
        return "\n\n".join(
            f"{i}. {r.get('title') or '(no title)'}\n{r.get('url', '')}\n"
            f"{' '.join(str(r.get('content') or '').split())[:500]}"
            for i, r in enumerate(results[:MAX_SEARCH_RESULTS], 1)
        )

    return Tool(
        ToolSpec(
            "web_search",
            "Search the web. Returns titles, URLs and short snippets; open a result with "
            "http_get when the snippet is not enough.",
            {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
        ),
        web_search,
    )


def default_tools(workspace: Path | None) -> list[Tool]:
    """File tools (when there is a workspace), http_get, and web search when it is set up."""
    files = make_file_tools(workspace) if workspace else []
    searxng = setting("searxng_url")
    search = [make_search_tool(searxng)] if searxng else []
    return [*files, *search, HTTP_TOOL]
