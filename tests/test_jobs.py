import pytest

from conftest import write
from starchart.jobs import JobQueue
from starchart.query import changes
from starchart.worker import run_next, worker_lock, worker_running


@pytest.fixture
def queue(tmp_path):
    return JobQueue(tmp_path / "state")


def test_changed_files(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, {"a.py": "x = 1\n", "b.py": "y = 1\n"})
    assert changes.changed_files(graph, pipeline.sources, "app")["indexed"] is False
    pipeline.run("app")
    assert changes.changed_files(graph, pipeline.sources, "app")["stale"] is False
    write(repo, {"a.py": "x = 2\n", "c.py": "z = 1\n"})
    (repo / "b.py").unlink()
    result = changes.changed_files(graph, pipeline.sources, "app")
    assert (result["added"], result["modified"], result["removed"], result["stale"]) == (
        ["c.py"], ["a.py"], ["b.py"], True)
    with pytest.raises(ValueError):
        changes.changed_files(graph, pipeline.sources, "nope")


def test_queued_job_is_reused_but_a_running_one_is_not(queue):
    first = queue.add("app")
    assert queue.add("app")["id"] == first["id"]
    assert queue.claim()["id"] == first["id"]
    second = queue.add("app")
    assert second["id"] != first["id"] and second["status"] == "queued"


def test_worker_runs_job_and_stores_result(repo, stack, queue):
    pipeline, *_ = stack
    write(repo, {"a.py": "def f():\n    pass\n"})
    job = queue.add("app")
    assert run_next(queue, pipeline) is True
    done = queue.get(job["id"])
    assert done["status"] == "done" and done["result"]["symbols"] == 1
    assert run_next(queue, pipeline) is False


def test_failure_is_recorded(stack, queue, repo):
    pipeline, *_ = stack
    repo.rmdir()
    job = queue.add("app")
    run_next(queue, pipeline)
    failed = queue.get(job["id"])
    assert failed["status"] == "failed" and "folder not found" in failed["error"]


def test_job_waits_while_another_index_runs(repo, stack, queue):
    from starchart.index.pipeline import index_lock

    pipeline, *_ = stack
    write(repo, {"a.py": "x = 1\n"})
    job = queue.add("app")
    with index_lock(pipeline.state_dir):
        assert run_next(queue, pipeline) is False
    assert queue.get(job["id"])["status"] == "queued"


def test_interrupted_jobs_are_marked_failed(queue):
    job = queue.add("app")
    queue.claim()
    queue.fail_interrupted()
    assert queue.get(job["id"])["status"] == "failed"


def test_unknown_job_and_pruning(queue):
    assert queue.get("nope") is None
    for _ in range(120):
        queue.add("app")
        queue.finish(queue.claim()["id"], result={})
    assert queue.count() <= 101


def test_worker_presence(tmp_path):
    assert worker_running(tmp_path) is False
    with worker_lock(tmp_path):
        assert worker_running(tmp_path) is True
    assert worker_running(tmp_path) is False
