"""The text of every indexed file, one SQLite file per snapshot, so code can be read as it was indexed."""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

from lattiq.model import SourceFile


class FileStore:
    def __init__(self, state_dir: Path):
        self.root = Path(state_dir) / "files"

    def _path(self, source: str, snapshot: str) -> Path:
        return self.root / source / f"{snapshot}.sqlite"

    def has(self, source: str, snapshot: str) -> bool:
        return self._path(source, snapshot).is_file()

    def write(self, source: str, snapshot: str, files: list[SourceFile]) -> None:
        """All or nothing: a half-written copy never gets the final name."""
        path = self._path(source, snapshot)
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".partial")
        partial.unlink(missing_ok=True)
        with closing(sqlite3.connect(partial)) as db, db:
            db.execute("CREATE TABLE files (path TEXT PRIMARY KEY, content TEXT NOT NULL)")
            db.executemany("INSERT INTO files VALUES (?, ?)", ((f.path, f.content) for f in files))
        os.replace(partial, path)

    def read(self, source: str, snapshot: str, rel: str, start: int, end: int) -> str:
        path = self._path(source, snapshot)
        if not path.is_file():
            raise ValueError(f"no saved copy of {source}; run reindex")
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            row = db.execute("SELECT content FROM files WHERE path = ?", (rel,)).fetchone()
        if row is None:
            raise ValueError(f"file is not in the index: {rel}")
        lines = row[0].split("\n")  # the parsers count lines this way
        return "\n".join(lines[max(start, 1) - 1 : max(end, 0)])

    def delete(self, source: str, snapshot: str) -> None:
        self._path(source, snapshot).unlink(missing_ok=True)
