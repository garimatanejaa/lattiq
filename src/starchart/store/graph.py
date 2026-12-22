"""Neo4j graph store. Every node carries its source and snapshot."""
from __future__ import annotations

import json
import time
from dataclasses import asdict

from starchart.index.linker import Linked
from starchart.model import SourceFile

BATCH = 500


def batches(items: list):
    for offset in range(0, len(items), BATCH):
        yield items[offset : offset + BATCH]


class Neo4jGraphStore:
    def __init__(self, uri: str, user: str, password: str):
        from neo4j import GraphDatabase

        self.driver = GraphDatabase.driver(
            uri, auth=(user, password),
            # a new database has no labels yet; those warnings are noise
            notifications_disabled_classifications=["UNRECOGNIZED"],
        )

    def close(self) -> None:
        self.driver.close()

    def _run(self, query: str, **params) -> list[dict]:
        with self.driver.session() as session:
            return [record.data() for record in session.run(query, **params)]

    def ensure_schema(self) -> None:
        self._run("CREATE CONSTRAINT source_name IF NOT EXISTS FOR (s:Source) REQUIRE s.name IS UNIQUE")
        self._run("CREATE INDEX symbol_id IF NOT EXISTS FOR (n:Symbol) ON (n.source, n.snapshot, n.id)")
        self._run("CREATE INDEX symbol_name IF NOT EXISTS FOR (n:Symbol) ON (n.name)")
        self._run("CREATE INDEX symbol_qualname IF NOT EXISTS FOR (n:Symbol) ON (n.qualname)")
        self._run("CREATE INDEX file_key IF NOT EXISTS FOR (n:File) ON (n.source, n.snapshot, n.path)")

    def write(self, source: str, snapshot: str, files: list[SourceFile], linked: Linked) -> None:
        key = {"source": source, "snapshot": snapshot}
        self._run("MERGE (s:Source {name: $source})", source=source)
        rows = [{"path": f.path, "language": f.language, "hash": f.hash} for f in files]
        for batch in batches(rows):
            self._run("UNWIND $rows AS row CREATE (n:File) SET n = row, n.source = $source, n.snapshot = $snapshot",
                      rows=batch, **key)
        for batch in batches([asdict(s) for s in linked.symbols]):
            self._run("""
                UNWIND $rows AS row
                CREATE (n:Symbol) SET n = row, n.source = $source, n.snapshot = $snapshot
                WITH n, row
                MATCH (f:File {source: $source, snapshot: $snapshot, path: row.path})
                CREATE (f)-[:DEFINES]->(n)
            """, rows=batch, **key)
        for batch in batches([asdict(c) for c in linked.calls]):
            self._run("""
                UNWIND $rows AS row
                MATCH (a:Symbol {source: $source, snapshot: $snapshot, id: row.caller_id})
                MATCH (b:Symbol {source: $source, snapshot: $snapshot, id: row.callee_id})
                CREATE (a)-[:CALLS {line: row.line, certainty: row.certainty}]->(b)
            """, rows=batch, **key)
        for batch in batches([asdict(e) for e in linked.endpoints]):
            self._run("""
                UNWIND $rows AS row
                CREATE (e:Endpoint) SET e = row, e.source = $source, e.snapshot = $snapshot
                WITH e, row
                MATCH (h:Symbol {source: $source, snapshot: $snapshot, id: row.handler_id})
                CREATE (e)-[:HANDLED_BY]->(h)
            """, rows=batch, **key)

    def count(self, source: str, snapshot: str) -> dict[str, int]:
        key = {"source": source, "snapshot": snapshot}
        result = {}
        for name, label in (("files", "File"), ("symbols", "Symbol"), ("endpoints", "Endpoint")):
            result[name] = self._run(
                f"MATCH (n:{label} {{source: $source, snapshot: $snapshot}}) RETURN count(n) AS c", **key)[0]["c"]
        result["calls"] = self._run(
            "MATCH (:Symbol {source: $source, snapshot: $snapshot})-[r:CALLS]->() RETURN count(r) AS c", **key)[0]["c"]
        return result

    def activate(self, source: str, snapshot: str, info: dict) -> None:
        self._run("""
            MERGE (s:Source {name: $source})
            SET s.snapshot = $snapshot, s.info = $info, s.indexed_at = $now
        """, source=source, snapshot=snapshot, info=json.dumps(info), now=int(time.time()))

    def deactivate(self, source: str) -> None:
        self._run("MATCH (s:Source {name: $source}) DETACH DELETE s", source=source)

    def sources(self) -> dict[str, dict]:
        """Indexed sources only: name -> {snapshot, indexed_at, ...info}."""
        rows = self._run("MATCH (s:Source) WHERE s.snapshot IS NOT NULL "
                         "RETURN s.name AS name, s.snapshot AS snapshot, s.info AS info, s.indexed_at AS indexed_at")
        return {r["name"]: {**json.loads(r["info"]), "snapshot": r["snapshot"], "indexed_at": r["indexed_at"]}
                for r in rows}

    def snapshots(self, source: str) -> set[str]:
        rows = self._run("MATCH (n) WHERE (n:File OR n:Symbol OR n:Endpoint) AND n.source = $source "
                         "RETURN DISTINCT n.snapshot AS snapshot", source=source)
        return {r["snapshot"] for r in rows}

    def delete(self, source: str, snapshot: str) -> None:
        while True:
            deleted = self._run("""
                MATCH (n) WHERE (n:File OR n:Symbol OR n:Endpoint)
                  AND n.source = $source AND n.snapshot = $snapshot
                WITH n LIMIT $limit DETACH DELETE n RETURN count(*) AS c
            """, source=source, snapshot=snapshot, limit=BATCH)
            if not deleted or deleted[0]["c"] == 0:
                return

    def find_symbols(self, source: str, snapshot: str, name: str) -> list[dict]:
        rows = self._run("""
            MATCH (n:Symbol {source: $source, snapshot: $snapshot})
            WHERE n.id = $name OR n.qualname = $name OR n.name = $name
            RETURN n {.*} AS symbol ORDER BY n.path, n.start LIMIT 20
        """, source=source, snapshot=snapshot, name=name)
        return [r["symbol"] for r in rows]

    def file_hashes(self, source: str, snapshot: str) -> dict[str, str]:
        rows = self._run("MATCH (f:File {source: $source, snapshot: $snapshot}) RETURN f.path AS path, f.hash AS hash",
                         source=source, snapshot=snapshot)
        return {r["path"]: r["hash"] for r in rows}

    def all_symbols(self, source: str, snapshot: str) -> list[dict]:
        rows = self._run("MATCH (n:Symbol {source: $source, snapshot: $snapshot}) "
                         "RETURN n {.id, .qualname, .kind, .path, .start, .end, .doc_start} AS symbol", source=source, snapshot=snapshot)
        return [r["symbol"] for r in rows]

    def all_calls(self, source: str, snapshot: str) -> list[dict]:
        return self._run("""
            MATCH (a:Symbol {source: $source, snapshot: $snapshot})-[r:CALLS]->(b:Symbol)
            RETURN a.id AS caller_id, b.id AS callee_id, r.certainty AS certainty
        """, source=source, snapshot=snapshot)

    def neighbors(self, source: str, snapshot: str, ids: list[str], direction: str) -> list[dict]:
        """One step: callers ("in") or callees ("out") of the given symbols."""
        pattern = "(n)<-[r:CALLS]-(m)" if direction == "in" else "(n)-[r:CALLS]->(m)"
        rows = self._run(f"""
            MATCH (n:Symbol {{source: $source, snapshot: $snapshot}}) WHERE n.id IN $ids
            MATCH {pattern}
            RETURN n.id AS origin, m {{.*}} AS symbol, r.line AS line, r.certainty AS certainty
            ORDER BY m.path, r.line
        """, source=source, snapshot=snapshot, ids=ids)
        return rows

    def endpoints(self, source: str, snapshot: str, handler_ids: list[str] | None = None) -> list[dict]:
        rows = self._run("""
            MATCH (e:Endpoint {source: $source, snapshot: $snapshot})
            WHERE $ids IS NULL OR e.handler_id IN $ids
            OPTIONAL MATCH (e)-[:HANDLED_BY]->(h)
            RETURN e {.method, .path, .file, .line, .handler_id} AS endpoint, h.qualname AS handler
            ORDER BY e.path, e.method
        """, source=source, snapshot=snapshot, ids=handler_ids)
        return [{**r["endpoint"], "handler": r["handler"]} for r in rows]
