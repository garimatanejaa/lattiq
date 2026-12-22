"""Runs queued index jobs, one at a time."""
from __future__ import annotations

import fcntl
import logging
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from starchart.index.pipeline import IndexBusy
from starchart.jobs import JobQueue

log = logging.getLogger("starchart.worker")


@contextmanager
def worker_lock(state_dir: Path):
    """Held for the worker's whole life. A second worker waits here as a standby."""
    state_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / "worker.lock").open("a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def worker_running(state_dir: Path) -> bool:
    state_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / "worker.lock").open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(handle, fcntl.LOCK_UN)
        return False


def run_next(queue: JobQueue, pipeline) -> bool:
    """Run the oldest job. False if there was nothing that could run now."""
    job = queue.claim()
    if job is None:
        return False
    try:
        report = pipeline.run(job["source"])
    except IndexBusy:  # someone is running `starchart index` by hand
        queue.release(job["id"])
        return False
    except Exception as exc:
        log.exception("job %s for %s failed", job["id"], job["source"])
        queue.finish(job["id"], error=str(exc) or type(exc).__name__)
    else:
        queue.finish(job["id"], result=asdict(report))
        log.info("job %s for %s: %s", job["id"], job["source"], report.status)
    return True


def tick(queue: JobQueue, pipeline, sources) -> None:
    """One scheduled round: look for new and departed repositories, then re-index everything."""
    try:
        gone = sources.refresh_discovered()
    except Exception:
        log.exception("could not list GitHub repositories; keeping what we have")
        gone = []
    for name in gone:
        try:
            pipeline.remove(name)
            log.info("removed %s: no longer in GitHub", name)
        except Exception:
            log.exception("could not remove %s", name)
    for name in sources:
        queue.add(name)


def serve(state_dir: Path, make_pipeline, sources=None, every_minutes: int = 0, poll_seconds: float = 2) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("neo4j.notifications").setLevel(logging.WARNING)  # "already exists" on every run
    queue = JobQueue(state_dir)
    with worker_lock(state_dir):
        queue.fail_interrupted()
        pipeline = make_pipeline()
        log.info("worker ready")
        next_round = time.monotonic()
        while True:
            if every_minutes and time.monotonic() >= next_round:
                tick(queue, pipeline, sources)
                next_round = time.monotonic() + every_minutes * 60
            if not run_next(queue, pipeline):
                time.sleep(poll_seconds)
