import pytest

from conftest import write
from starchart.query import architecture

APP = """from fastapi import FastAPI
app = FastAPI()
def shared():
    pass
def a():
    shared()
    b()
def b():
    shared()
    c()
def c():
    a()
def again(n):
    again(n - 1)
@app.get('/x')
def handler():
    shared()
"""
TEST = "def helper():\n    pass\ndef test_one():\n    helper()\ndef test_two():\n    helper()\n"


@pytest.fixture
def graph(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, {"app.py": APP, "tests/test_app.py": TEST, "requirements.txt": "flask==3.0\n", "README.md": "# Hi\nx\n"})
    pipeline.run("app")
    return graph


def test_hotspots_rank_by_distinct_callers_without_tests(graph):
    result = architecture.hotspots(graph, "app", limit=2)
    assert [(h["symbol"], h["callers"]) for h in result["hotspots"]] == [("shared", 3), ("a", 1)]
    names = [h["symbol"] for h in architecture.hotspots(graph, "app", include_tests=True)["hotspots"]]
    assert "helper" in names


def test_cycles_show_a_real_loop_and_skip_plain_recursion(graph):
    found = architecture.cycles(graph, "app")["cycles"]
    assert len(found) == 1
    assert found[0]["size"] == 3 and found[0]["certain"] is True
    loop = [step["symbol"] for step in found[0]["example"]]
    assert loop[0] == loop[-1] and set(loop) == {"a", "b", "c"}


def test_summary(graph):
    result = architecture.summarize(graph, "app")
    assert result["languages"] == {"markdown": 1, "manifest": 1, "python": 2}
    assert [e["path"] for e in result["endpoints"]] == ["/x"]
    assert "flask==3.0" in result["packages"]["requirements.txt"]
    assert result["hotspots"][0]["symbol"] == "shared" and result["cycle_count"] == 1


def test_unknown_source(graph):
    with pytest.raises(ValueError):
        architecture.hotspots(graph, "nope")


def test_long_chain_does_not_overflow(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, {"big.py": "".join(f"def f{i}():\n    f{(i + 1) % 3000}()\n" for i in range(3000))})
    pipeline.run("app")
    assert architecture.cycles(graph, "app")["cycles"][0]["size"] == 3000
