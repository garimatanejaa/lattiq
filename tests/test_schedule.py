from conftest import write
from starchart.jobs import JobQueue
from starchart.worker import tick


class Sources(dict):
    def __init__(self, sources, found):
        super().__init__(sources)
        self.found, self.discovered = found, ["web", "old"]

    def refresh_discovered(self):
        if isinstance(self.found, Exception):
            raise self.found
        before, self.discovered = self.discovered, self.found
        return sorted(set(before) - set(self.found)) if self.found else []


def test_tick_queues_every_source_and_drops_repos_that_left(repo, stack, tmp_path):
    pipeline, graph, vectors, _ = stack
    write(repo, {"a.py": "def f():\n    pass\n"})
    pipeline.sources["old"] = pipeline.sources["app"]
    pipeline.run("old")
    queue = JobQueue(tmp_path / "q")
    sources = Sources({"app": None}, ["web"])
    tick(queue, pipeline, sources)
    assert queue.claim()["source"] == "app"
    assert "old" not in graph.sources() and not graph.snapshots("old")


def test_tick_keeps_indexes_when_github_fails(repo, stack, tmp_path):
    pipeline, graph, *_ = stack
    write(repo, {"a.py": "x = 1\n"})
    pipeline.run("app")
    queue = JobQueue(tmp_path / "q")
    tick(queue, pipeline, Sources({"app": None}, RuntimeError("api down")))
    assert "app" in graph.sources() and queue.claim()["source"] == "app"
