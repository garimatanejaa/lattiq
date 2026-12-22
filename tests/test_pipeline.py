import pytest

from conftest import write
from starchart.index.pipeline import IndexError_

CODE = "def pay():\n    pass\n"


def test_index_then_unchanged_then_replace(repo, stack):
    pipeline, graph, vectors, _ = stack
    write(repo, {"a.py": CODE})
    assert pipeline.run("app").status == "indexed"
    first = graph.sources()["app"]["snapshot"]
    again = pipeline.run("app")
    assert (again.status, again.files, again.symbols) == ("unchanged", 1, 1)
    write(repo, {"a.py": CODE + "def refund():\n    pay()\n"})
    assert pipeline.run("app").symbols == 2
    assert graph.snapshots("app") == {graph.sources()["app"]["snapshot"]}
    assert vectors.count("app", first) == 0


def test_failed_run_keeps_old_index(repo, stack):
    pipeline, graph, vectors, embedder = stack
    write(repo, {"a.py": CODE})
    pipeline.run("app")
    before = graph.sources()["app"]["snapshot"]
    write(repo, {"a.py": CODE + "x = 1\n"})

    def boom(texts):
        raise RuntimeError("model died")

    embedder.embed = boom
    with pytest.raises(RuntimeError):
        pipeline.run("app")
    assert graph.sources()["app"]["snapshot"] == before
    assert graph.snapshots("app") == {before}
    assert vectors.count("app", before) == 1


def test_empty_folder_keeps_old_index(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, {"a.py": CODE})
    pipeline.run("app")
    (repo / "a.py").unlink()
    with pytest.raises(IndexError_):
        pipeline.run("app")
    assert graph.sources()["app"]["files"] == 1


def test_leftover_snapshot_removed(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, {"a.py": CODE})
    pipeline.run("app")
    graph.data[("app", "crashed")] = {"files": [], "symbols": {}, "calls": [], "endpoints": []}
    pipeline.run("app")
    assert "crashed" not in graph.snapshots("app")
