import pytest

from conftest import write
from starchart.query import impact

APP = """from fastapi import FastAPI
app = FastAPI()
LIMIT = 5
def save():
    write()
    return 1
def write():
    pass
def create():
    save()
@app.post('/orders')
def post_order():
    create()
def lonely():
    pass
"""
TEST = "from app import create\ndef test_create():\n    create()\n"


@pytest.fixture
def graph(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, {"app.py": APP, "tests/test_app.py": TEST})
    pipeline.run("app")
    return graph


def diff(body, old="app.py", new="app.py"):
    return f"diff --git a/{old} b/{new}\n--- a/{old}\n+++ b/{new}\n{body}"


def names(items):
    return [i["symbol"] for i in items]


def test_changed_line_reaches_callers_endpoints_and_tests(graph):
    result = impact.change_impact(graph, diff("@@ -5,2 +5,2 @@\n     write()\n-    return 1\n+    return 2\n"))
    assert names(result["changed"]) == ["save"]
    assert names(result["affected"]) == ["create", "post_order"]
    assert [e["path"] for e in result["endpoints"]] == ["/orders"]
    assert names(result["tests"]) == ["test_create"]


def test_line_added_at_end_of_a_function_belongs_to_it(graph):
    result = impact.change_impact(graph, diff("@@ -8 +8,2 @@\n     pass\n+    log()\n"))
    assert names(result["changed"]) == ["write"]


def test_module_level_and_new_files_are_reported_not_guessed(graph):
    text = diff("@@ -3 +3 @@\n-LIMIT = 5\n+LIMIT = 6\n") + (
        "diff --git a/new.py b/new.py\n--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+x = 1\n")
    result = impact.change_impact(graph, text)
    assert result["changed"] == []
    assert result["outside_functions"] == {"app.py": [3]} and result["not_indexed"] == ["new.py"]


def test_indexed_after_uses_new_side_and_repo_prefix(graph):
    text = diff("@@ -90,2 +5,2 @@\n     write()\n-    return 0\n+    return 1\n", "svc/app.py", "svc/app.py")
    assert names(impact.change_impact(graph, text, indexed="after")["changed"]) == ["save"]


def test_removed_line_that_looks_like_a_header(graph):
    result = impact.change_impact(graph, diff("@@ -5,2 +5,1 @@\n     write()\n--- not a header\n"))
    assert names(result["changed"]) == ["save"]


@pytest.mark.parametrize("bad", ["", "just words", "x" * 2_000_001])
def test_bad_diff(graph, bad):
    with pytest.raises(ValueError):
        impact.change_impact(graph, bad)


def test_risk(graph):
    save, lonely = impact.risk_score(graph, "save"), impact.risk_score(graph, "lonely")
    assert save["score"] > lonely["score"]
    assert any("/orders" in r for r in save["reasons"])
    assert any("no test" in r for r in lonely["reasons"])
    assert not any("no test" in r for r in save["reasons"])


def test_blank_lines_are_not_changes(graph):
    added = diff("@@ -2,0 +3,1 @@\n+\n")
    removed = diff("@@ -3 +2,0 @@\n-\n")
    assert impact.change_impact(graph, added, indexed="after")["outside_functions"] == {}
    assert impact.change_impact(graph, removed)["outside_functions"] == {}
