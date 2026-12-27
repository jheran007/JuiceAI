from pathlib import Path

import httpx
import pytest

from juice.tools import builtin
from juice.tools.builtin import ToolError, default_tools, http_get, make_search_tool


def _fake_http(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    real = httpx.Client
    monkeypatch.setattr(builtin.httpx, "Client", lambda **kw: real(transport=transport, **kw))
    monkeypatch.setattr(
        builtin.httpx, "get", lambda url, **kw: real(transport=transport).get(url, **kw)
    )
    monkeypatch.setattr(builtin, "check_url", lambda url: None)


def test_http_get_returns_readable_text(monkeypatch):
    page = (
        "<html><head><title>Hi &amp; bye</title><style>p{}</style></head><body>"
        "<script>if (a < b) alert('</p>')</script><h1>Top</h1><p>One <b>two</b></p></body></html>"
    )
    _fake_http(monkeypatch, lambda _: httpx.Response(200, html=page))
    assert http_get({"url": "https://x.test/"}) == "HTTP 200\n\nHi & bye\nTop\nOne two"


def test_http_get_leaves_other_types_alone(monkeypatch):
    _fake_http(monkeypatch, lambda _: httpx.Response(200, json={"a": "<p>"}))
    assert "<p>" in http_get({"url": "https://x.test/"})


def test_http_get_caps_long_pages(monkeypatch):
    _fake_http(monkeypatch, lambda _: httpx.Response(200, html="<p>" + "word " * 50_000))
    out = http_get({"url": "https://x.test/"})
    assert out.endswith("[page cut here]") and len(out) < builtin.MAX_PAGE_CHARS + 100


def test_web_search(monkeypatch):
    asked = []

    def handler(request):
        asked.append(request.url)
        hits = [{"title": f"T{i}", "url": f"https://e/{i}", "content": "a\n b"} for i in range(20)]
        return httpx.Response(200, json={"results": hits})

    _fake_http(monkeypatch, handler)
    out = make_search_tool("http://search.lan/").run({"query": "x & y"})
    assert asked[0].host == "search.lan" and asked[0].params["q"] == "x & y"
    assert out.startswith("1. T0\nhttps://e/0\na b")
    assert out.count("https://") == builtin.MAX_SEARCH_RESULTS


def test_web_search_failure_is_a_tool_error(monkeypatch):
    _fake_http(monkeypatch, lambda _: httpx.Response(403))
    with pytest.raises(ToolError, match="Web search failed"):
        make_search_tool("http://search.lan").run({"query": "x"})


def test_web_search_only_when_configured(tmp_path: Path, monkeypatch):
    def names(workspace):
        return [t.spec.name for t in default_tools(workspace)]

    assert names(tmp_path) == ["read_file", "list_dir", "http_get"]
    monkeypatch.setenv("JUICE_SEARXNG_URL", "http://search.lan")
    assert names(None) == ["web_search", "http_get"]
