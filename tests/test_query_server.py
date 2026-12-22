from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from conftest import write
from starchart.config import Config, ConfigError
from starchart.query import graph as graph_query
from starchart.query import search
from starchart.server.mcp import build_app

APP = """from fastapi import FastAPI
app = FastAPI()
def save():
    pass
def create():
    save()
@app.post('/orders')
def post_order():
    create()
"""


@pytest.fixture
def indexed(repo, stack):
    pipeline, graph, vectors, embedder = stack
    write(repo, {"a.py": APP, "b.py": "def dup():\n    pass\n", "c.py": "def dup():\n    pass\n"})
    pipeline.run("app")
    return graph, vectors, embedder


def test_who_calls_reaches_endpoint(indexed):
    result = graph_query.who_calls(indexed[0], "save")
    assert [(c["symbol"], c["depth"]) for c in result["callers"]] == [("create", 1), ("post_order", 2)]
    assert [e["path"] for e in result["endpoints"]] == ["/orders"]


def test_depth_and_calls_from(indexed):
    assert len(graph_query.who_calls(indexed[0], "save", depth=1)["callers"]) == 1
    assert [c["symbol"] for c in graph_query.calls_from(indexed[0], "post_order")["callees"]] == ["create", "save"]


def test_ambiguous_returns_candidates_then_id_works(indexed):
    result = graph_query.who_calls(indexed[0], "dup")
    assert result["ambiguous"] and len(result["candidates"]) == 2
    assert graph_query.who_calls(indexed[0], result["candidates"][0]["id"])["callers"] == []


def test_unknown_symbol_and_source(indexed):
    assert "error" in graph_query.who_calls(indexed[0], "nope")
    with pytest.raises(ValueError):
        search.pick_sources(indexed[0], "nope")


def test_find_code(indexed):
    hits = search.find_code(*indexed, "orders", limit=2)
    assert len(hits) == 2 and hits[0]["source"] == "app"


def runtime(**kwargs):
    return SimpleNamespace(config=Config(sources=[], **kwargs), sources={})


@pytest.mark.parametrize("token", ["", "short"])
def test_open_bind_refused(token):
    with pytest.raises(ConfigError):
        build_app(runtime(host="0.0.0.0", token=token))


def test_token_required():
    with TestClient(build_app(runtime(host="0.0.0.0", token="t" * 32))) as client:
        assert client.get("/healthz").status_code == 200
        assert client.post("/mcp", json={}).status_code == 401
        response = client.post(
            "/mcp",
            headers={"Authorization": "Bearer " + "t" * 32, "Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert response.status_code == 200 and "who_calls" in response.text
