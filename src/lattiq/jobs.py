"""Index jobs in a SQLite file, shared by the server (adds) and the worker (runs)."""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

KEEP_FINISHED = 100


class JobQueue:
    def __init__(self, state_dir: Path):
        state_dir.mkdir(parents=True, exist_ok=True)
        self.path = state_dir / "jobs.db"
        with self._open() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, source TEXT, status TEXT,
                created REAL, started REAL, finished REAL, result TEXT, error TEXT)""")

    @contextmanager
    def _open(self):
        """One write transaction; a connection per call keeps threads apart."""
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        finally:
            db.close()  # rolls back if the block failed

    @staticmethod
    def _job(row) -> dict | None:
        if row is None:
            return None
        job = {k: row[k] for k in row.keys() if row[k] is not None}
        if "result" in job:
            job["result"] = json.loads(job["result"])
        return job

    def _one(self, db, where: str, *args) -> dict | None:
        return self._job(db.execute(f"SELECT * FROM jobs WHERE {where} LIMIT 1", args).fetchone())

    def add(self, source: str) -> dict:
        """A job still waiting will see the latest files, so it is reused."""
        with self._open() as db:
            waiting = self._one(db, "source = ? AND status = 'queued'", source)
            if waiting:
                return waiting
            job_id = uuid.uuid4().hex
            db.execute("INSERT INTO jobs (id, source, status, created) VALUES (?, ?, 'queued', ?)",
                       (job_id, source, time.time()))
            return self._one(db, "id = ?", job_id)

    def claim(self) -> dict | None:
        with self._open() as db:
            job = self._one(db, "status = 'queued' ORDER BY created")
            if job:
                db.execute("UPDATE jobs SET status = 'running', started = ? WHERE id = ?",
                           (time.time(), job["id"]))
            return job

    def release(self, job_id: str) -> None:
        with self._open() as db:
            db.execute("UPDATE jobs SET status = 'queued', started = NULL WHERE id = ?", (job_id,))

    def finish(self, job_id: str, result: dict | None = None, error: str | None = None) -> None:
        with self._open() as db:
            db.execute("UPDATE jobs SET status = ?, finished = ?, result = ?, error = ? WHERE id = ?",
                       ("failed" if error else "done", time.time(),
                        None if result is None else json.dumps(result), error, job_id))
            db.execute("""DELETE FROM jobs WHERE status IN ('done', 'failed') AND id NOT IN (
                SELECT id FROM jobs WHERE status IN ('done', 'failed')
                ORDER BY finished DESC LIMIT ?)""", (KEEP_FINISHED,))

    def fail_interrupted(self) -> None:
        with self._open() as db:
            db.execute("UPDATE jobs SET status = 'failed', finished = ?, error = ? WHERE status = 'running'",
                       (time.time(), "the worker stopped during this job; run it again"))

    def get(self, job_id: str) -> dict | None:
        with self._open() as db:
            return self._one(db, "id = ?", job_id)

    def last(self, source: str) -> dict | None:
        with self._open() as db:
            return self._one(db, "source = ? ORDER BY created DESC", source)

    def count(self) -> int:
        with self._open() as db:
            return db.execute("SELECT count(*) FROM jobs").fetchone()[0]
