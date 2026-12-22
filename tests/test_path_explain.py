import pytest

from conftest import write
from starchart.query import graph as graph_query

APP = """from fastapi import FastAPI
app = FastAPI()
# Writes the order.
def save():
    log()
def log():
    pass
def create():
    save()
    print()
@app.post('/orders')
def post_order():
    create()
    log_slow()
def log_slow():
    save()
def alone():
    pass
"""


@pytest.fixture
def graph(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, {"a.py": APP, "b.py": "def dup():\n    pass\n", "c.py": "def dup():\n    pass\n"})
    pipeline.run("app")
    return graph


def test_shortest_path(graph):
    result = graph_query.find_path(graph, "post_order", "log")
    assert [s["symbol"] for s in result["path"]] == ["post_order", "create", "save", "log"]
    assert result["path"][0].get("call_line") is None
    assert (result["path"][1]["call_line"], result["path"][1]["certainty"]) == (13, "exact")


def test_path_to_itself_none_and_reverse(graph):
    assert len(graph_query.find_path(graph, "save", "save")["path"]) == 1
    assert graph_query.find_path(graph, "save", "alone") == {
        "path": [], "note": "no call path within 8 steps"}
    assert "the other way" in graph_query.find_path(graph, "log", "create")["note"]


def test_path_reports_which_end_is_unclear(graph):
    result = graph_query.find_path(graph, "save", "dup")
    assert result["argument"] == "to_symbol" and len(result["candidates"]) == 2
    assert graph_query.find_path(graph, "nope", "save")["argument"] == "from_symbol"


def test_explain(graph):
    result = graph_query.explain_symbol(graph, "save")
    assert result["signature"] == "def save():" and result["comment"] == "Writes the order."
    assert sorted(c["symbol"] for c in result["called_by"]) == ["create", "log_slow"]
    assert [c["symbol"] for c in result["calls"]] == ["log"]
    assert [e["path"] for e in result["endpoints"]] == ["/orders"]
    assert graph_query.explain_symbol(graph, "create")["unresolved"] == ["print"]
    assert graph_query.explain_symbol(graph, "dup")["ambiguous"]
