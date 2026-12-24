import pytest

from conftest import write


def test_copy_follows_the_active_snapshot(repo, stack):
    pipeline, graph, _, _ = stack
    write(repo, {"a.py": "x = 1\n"})
    pipeline.run("app")
    old = graph.sources()["app"]["snapshot"]
    write(repo, {"a.py": "x = 2\n"})
    pipeline.run("app")
    new = graph.sources()["app"]["snapshot"]
    assert pipeline.saved.read("app", new, "a.py", 1, 1) == "x = 2" and not pipeline.saved.has("app", old)
    pipeline.remove("app")
    assert not pipeline.saved.has("app", new)


def test_failed_run_leaves_no_copy(repo, stack, monkeypatch):
    pipeline, graph, vectors, _ = stack
    write(repo, {"a.py": "def f():\n    pass\n"})
    monkeypatch.setattr(vectors, "count", lambda *a: -1)
    with pytest.raises(Exception, match="vector check"):
        pipeline.run("app")
    assert list(pipeline.saved.root.rglob("*.sqlite")) == [] and graph.sources() == {}


def test_secrets_in_manifests_stay_redacted(repo, stack):
    pipeline, graph, _, _ = stack
    write(repo, {"requirements.txt": "--index-url https://user:hunter2@pypi.example/simple\n"})
    pipeline.run("app")
    assert "hunter2" not in pipeline.saved.read("app", graph.sources()["app"]["snapshot"], "requirements.txt", 1, 9)
