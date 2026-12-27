"""Writing tools for saved jobs.

They are never on by default. A job lists the exact files and folders it may write, only
text files are allowed, and the old version is copied to a backup folder before each change.
"""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from juice.providers.base import ToolSpec
from juice.tools.builtin import Tool, ToolError, _resolve_inside

TEXT_TYPES = {".md", ".txt"}
MAX_WRITE_CHARS = 400_000


def make_write_tools(workspace: Path, allowed: list[str], backups: Path) -> list[Tool]:
    """`allowed` holds paths relative to the workspace; one ending in / allows that folder."""
    root = workspace.resolve()
    folders = [_resolve_inside(root, a) for a in allowed if a.endswith("/")]
    files = [_resolve_inside(root, a) for a in allowed if not a.endswith("/")]

    def target(args: dict[str, Any]) -> Path:
        path = _resolve_inside(root, str(args.get("path", "")))
        if path not in files and not any(f in path.parents for f in folders):
            raise ToolError(f"This job may only write: {', '.join(allowed)}")
        if path.suffix.lower() not in TEXT_TYPES:
            raise ToolError("Only .md and .txt files can be written.")
        return path

    def save(path: Path, text: str) -> None:
        if len(text) > MAX_WRITE_CHARS:
            raise ToolError("That is too long to save.")
        if path.exists():
            backups.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            shutil.copy2(path, backups / f"{stamp}-{path.name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)

    def create_file(args: dict[str, Any]) -> str:
        path = target(args)
        if path.exists():
            raise ToolError("That file exists. Change it with replace_in_file.")
        save(path, str(args.get("content", "")))
        return f"Created {args['path']}."

    def replace_in_file(args: dict[str, Any]) -> str:
        path = target(args)
        if not path.is_file():
            raise ToolError(f"Not a file: {args.get('path')}")
        old, new = str(args.get("old", "")), str(args.get("new", ""))
        text = path.read_text(encoding="utf-8")
        count = text.count(old) if old else 0
        if count != 1:
            raise ToolError(
                f"`old` must appear exactly once in the file; it appears {count} times. "
                "Read the file again and copy the text exactly."
            )
        save(path, text.replace(old, new))
        return f"Updated {args['path']}."

    def schema(**properties: str) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                k: {"type": "string", "description": v} for k, v in properties.items()
            },
            "required": list(properties),
            "additionalProperties": False,
        }

    where = f"Writable here: {', '.join(allowed)}."
    return [
        Tool(
            ToolSpec(
                "create_file",
                f"Create a new text file. {where}",
                schema(path="Path relative to workspace", content="The whole file"),
            ),
            create_file,
        ),
        Tool(
            ToolSpec(
                "replace_in_file",
                f"Replace one passage of a text file; everything else stays as it is. {where}",
                schema(
                    path="Path relative to workspace",
                    old="Exact text to replace; must appear once",
                    new="Text to put there; repeat `old` in it to add beside it",
                ),
            ),
            replace_in_file,
        ),
    ]
