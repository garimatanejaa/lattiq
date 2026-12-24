"""Index one source into a new snapshot, check it, then switch to it."""
from __future__ import annotations

import fcntl
import hashlib
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from lattiq import parsers
from lattiq.index.linker import Linked, link
from lattiq.model import Chunk, ParseResult, SourceFile
from lattiq.schema.access import find_access
from lattiq.schema.replay import replay
from lattiq.store.files import FileStore
from lattiq.store.graph import batches

FORMAT_VERSION = 11  # bump when parsing or linking changes, to force a re-index
CHUNK_LINES = 80
MAX_HTTP_CALLS = 2000
MAX_TABLE_ACCESS = 5000


class IndexError_(Exception):
    pass


class IndexBusy(IndexError_):
    """Another run holds the index lock."""


@dataclass
class RunReport:
    source: str
    status: str  # indexed | unchanged
    files: int = 0
    symbols: int = 0
    calls: int = 0
    endpoints: int = 0
    failed_files: dict[str, str] = field(default_factory=dict)


def make_chunks(files: list[SourceFile], linked: Linked) -> list[Chunk]:
    lines = {f.path: f.content.split("\n") for f in files}
    chunks = []
    for symbol in linked.symbols:
        if symbol.kind == "module":
            continue  # would repeat the whole file
        first = symbol.doc_start or symbol.start
        body = lines[symbol.path][first - 1 : symbol.end]
        for offset in range(0, len(body), CHUNK_LINES):
            part = body[offset : offset + CHUNK_LINES]
            chunks.append(Chunk(
                id=f"{symbol.id}:{offset}",
                symbol_id=symbol.id,
                path=symbol.path,
                start=first + offset,
                end=first + offset + len(part) - 1,
                text="\n".join(part),
            ))
    return chunks


def make_doc_chunks(results: list[ParseResult]) -> list[Chunk]:
    chunks = []
    for result in results:
        for number, section in enumerate(result.sections):
            body = section.text.split("\n")
            # a package list is generated, so its lines do not map to the file
            mapped = section.kind != "package"
            for offset in range(0, len(body), CHUNK_LINES):
                part = body[offset : offset + CHUNK_LINES]
                chunks.append(Chunk(
                    id=f"{result.file.path}#{number}:{offset}",
                    symbol_id="",
                    path=result.file.path,
                    start=section.start + offset if mapped else section.start,
                    end=section.start + offset + len(part) - 1 if mapped else section.end,
                    text="\n".join(part),
                    kind=section.kind,
                    title=section.title,
                ))
    return chunks


def http_calls(results: list[ParseResult]) -> list[dict]:
    found = []
    for result in results:
        names = {s.id: s.qualname for s in result.symbols}
        found += [{"method": c.method, "path": c.path, "url": c.url, "file": result.file.path,
                   "line": c.line, "caller": names.get(c.caller_id, "<module>")} for c in result.http]
    return found[:MAX_HTTP_CALLS]


@contextmanager
def index_lock(state_dir: Path):
    state_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / "index.lock").open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise IndexBusy("another indexing run is in progress") from None
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


class Pipeline:
    def __init__(self, sources: dict, graph, vectors, embedder, state_dir: Path, grace_seconds: float = 60):
        self.sources = sources
        self.graph = graph
        self.vectors = vectors
        self.embedder = embedder
        self.state_dir = state_dir
        self.grace_seconds = grace_seconds
        self.saved = FileStore(state_dir)

    def _drop(self, source: str, snapshot: str) -> None:
        self.vectors.delete(source, snapshot)
        self.saved.delete(source, snapshot)
        self.graph.delete(source, snapshot)  # last: it is how a stale snapshot is found again

    def remove(self, name: str) -> None:
        """Forget a source: nothing of it can be searched afterwards."""
        with index_lock(self.state_dir):
            self.graph.deactivate(name)
            for snapshot in self.graph.snapshots(name):
                self._drop(name, snapshot)

    def run(self, name: str, force: bool = False) -> RunReport:
        with index_lock(self.state_dir):
            return self._run(name, force)

    def _run(self, name: str, force: bool) -> RunReport:
        source = self.sources[name]
        source.sync()
        files = list(source.files())  # raises if the folder is missing
        self.graph.ensure_schema()
        current = self.graph.sources().get(name)

        # Snapshots left behind by a crashed run.
        for stale in self.graph.snapshots(name) - {current["snapshot"] if current else None}:
            self._drop(name, stale)

        if not files and current:
            raise IndexError_(f"{name}: no supported files found; keeping the existing index")

        digest = hashlib.sha256(f"{FORMAT_VERSION}:{self.embedder.name}".encode())
        for file in files:
            digest.update(f"\0{file.path}\0{file.hash}".encode())
        fingerprint = digest.hexdigest()
        if current and current["fingerprint"] == fingerprint and not force:
            # Same content, maybe a new commit; and indexes made before copies were saved lack one.
            if not self.saved.has(name, current["snapshot"]):
                self.saved.write(name, current["snapshot"], files)
            if (revision := source.revision()) != current["revision"]:
                info = {k: v for k, v in current.items() if k not in ("snapshot", "indexed_at")}
                self.graph.activate(name, current["snapshot"], {**info, "revision": revision})
            return RunReport(name, "unchanged", failed_files=current["failed_files"],
                             **{k: current[k] for k in ("files", "symbols", "calls", "endpoints")})

        results = [parsers.parse(f) for f in files]
        failed = {r.file.path: r.error for r in results if r.error}
        linked = link(results)
        tables = replay({f.path: f.content for f in files if f.language == "sql"})
        chunks = make_chunks(files, linked) + make_doc_chunks(results)
        counts = {
            "files": len(files),
            "symbols": len(linked.symbols),
            "calls": len(linked.calls),
            "endpoints": len(linked.endpoints),
        }

        snapshot = uuid.uuid4().hex
        try:
            self.graph.write(name, snapshot, files, linked)
            self.saved.write(name, snapshot, files)
            for batch in batches(chunks):
                texts = ["\n".join(filter(None, (c.path, c.title, c.text))) for c in batch]
                self.vectors.write(name, snapshot, batch, self.embedder.embed(texts))
            stored = self.graph.count(name, snapshot)
            if stored != counts:
                raise IndexError_(f"{name}: graph check failed, expected {counts}, found {stored}")
            if (found := self.vectors.count(name, snapshot)) != len(chunks):
                raise IndexError_(f"{name}: vector check failed, expected {len(chunks)}, found {found}")
            self.graph.activate(name, snapshot, {
                "fingerprint": fingerprint,
                "revision": source.revision(),
                "failed_files": failed,
                "languages": dict(Counter(f.language for f in files)),
                "packages": {
                    r.file.path: section.text
                    for r in results for section in r.sections if section.kind == "package"
                },
                "http_calls": http_calls(results),
                "tables": tables,
                "table_access": find_access(results, tables)[:MAX_TABLE_ACCESS],
                "provides": sorted({p for r in results for p in r.provides}),
                "uses": sorted({u for r in results for u in r.uses}),
                **counts,
            })
        except BaseException:
            try:
                self._drop(name, snapshot)
            except Exception:
                pass  # removed as a stale snapshot next run; keep the real error
            raise

        if current:
            time.sleep(self.grace_seconds)  # let running queries finish on the old snapshot
            self._drop(name, current["snapshot"])
        return RunReport(name, "indexed", failed_files=failed, **counts)
