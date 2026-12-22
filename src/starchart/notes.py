"""Short notes the team leaves on a function, a file or a whole source."""
from __future__ import annotations

import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

MAX_TEXT = 2000
MAX_PER_SOURCE = 2000
MAX_LISTED = 100


class NoteStore:
    def __init__(self, state_dir: Path):
        state_dir.mkdir(parents=True, exist_ok=True)
        self.path = state_dir / "notes.db"
        with self._open() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS notes (
                id TEXT PRIMARY KEY, source TEXT, target TEXT, text TEXT, author TEXT, created INTEGER)""")

    @contextmanager
    def _open(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def add(self, source: str, target: str, text: str, author: str) -> dict:
        text, target = text.strip(), target.strip()
        if not text or len(text) > MAX_TEXT or len(target) > 300:
            raise ValueError(f"a note needs 1 to {MAX_TEXT} characters (target up to 300)")
        note = {"id": uuid.uuid4().hex[:12], "source": source, "target": target, "text": text,
                "author": author, "created": int(time.time())}
        with self._open() as db:
            if db.execute("SELECT count(*) FROM notes WHERE source = ?", (source,)).fetchone()[0] >= MAX_PER_SOURCE:
                raise ValueError("too many notes for this source; delete some first")
            db.execute("INSERT INTO notes VALUES (:id, :source, :target, :text, :author, :created)", note)
        return note

    def find(self, source: str | None = None, target: str | None = None, query: str = "") -> list[dict]:
        where, args = ["instr(lower(text), lower(?)) > 0 OR ? = ''"], [query, query]
        where = [f"({where[0]})"]
        if source is not None:
            where.append("source = ?")
            args.append(source)
        if target is not None:
            where.append("target = ?")
            args.append(target)
        with self._open() as db:
            rows = db.execute(f"SELECT * FROM notes WHERE {' AND '.join(where)} ORDER BY created DESC LIMIT ?",
                              (*args, MAX_LISTED))
            return [dict(row) for row in rows]

    def delete(self, note_id: str, author: str) -> None:
        with self._open() as db:
            if not db.execute("DELETE FROM notes WHERE id = ? AND author = ?", (note_id, author)).rowcount:
                raise ValueError("no note of yours with that id")
