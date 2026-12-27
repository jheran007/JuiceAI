from pathlib import Path

import pytest

from juice.tools.builtin import ToolError, check_url, make_file_tools


def _tools(tmp_path: Path):
    return {t.spec.name: t for t in make_file_tools(tmp_path)}


def test_read_file_inside_workspace(tmp_path: Path):
    (tmp_path / "hello.txt").write_text("hi there")
    assert _tools(tmp_path)["read_file"].run({"path": "hello.txt"}) == "hi there"


def test_read_file_blocks_traversal(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (tmp_path / "secret.txt").write_text("nope")
    with pytest.raises(ToolError):
        _tools(ws)["read_file"].run({"path": "../secret.txt"})


def test_read_file_blocks_absolute_path(tmp_path: Path):
    outside = tmp_path.parent / "outside.txt"
    with pytest.raises(ToolError):
        _tools(tmp_path)["read_file"].run({"path": str(outside)})


def test_list_dir(tmp_path: Path):
    (tmp_path / "a.txt").write_text("")
    (tmp_path / "sub").mkdir()
    assert _tools(tmp_path)["list_dir"].run({"path": "."}).splitlines() == ["sub/", "a.txt"]


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com",
        "http://127.0.0.1/",
        "http://localhost:8080/",
        "http://169.254.169.254/latest",
        "http://100.100.1.2/",
    ],
)
def test_check_url_blocks_unsafe(url, monkeypatch):
    monkeypatch.delenv("JUICE_ALLOW_PRIVATE_HTTP", raising=False)
    with pytest.raises(ToolError):
        check_url(url)
