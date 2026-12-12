"""Built-in read-only tools.

Safety rules:
- File tools only see files inside the workspace folder (no `..`, no symlink escapes).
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
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from juice.providers.base import ToolSpec

MAX_FILE_BYTES = 200_000
MAX_HTTP_BYTES = 200_000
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
                body = b""
                for chunk in resp.iter_bytes():
                    body += chunk
                    if len(body) >= MAX_HTTP_BYTES:
                        break
                text = body[:MAX_HTTP_BYTES].decode("utf-8", errors="replace")
                return f"HTTP {resp.status_code}\n\n{text}"
    raise ToolError("Too many redirects.")


HTTP_TOOL = Tool(
    ToolSpec(
        "http_get",
        "Fetch a public web page or API over HTTP(S) and return the first 200 KB of text.",
        {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
            "additionalProperties": False,
        },
    ),
    http_get,
)


def default_tools(workspace: Path) -> list[Tool]:
    return [*make_file_tools(workspace), HTTP_TOOL]
