"""In-memory stand-ins so tests run without Neo4j or a model download."""
from __future__ import annotations

import hashlib
import time
from dataclasses import asdict


class FakeEmbedder:
    name = "fake"
    dimension = 16

    def embed(self, texts):
        return [[b / 255 + 0.01 for b in hashlib.sha256(t.encode()).digest()[:16]] for t in texts]

    def embed_query(self, text):
        return self.embed([text])[0]


class MemoryGraphStore:
    def __init__(self):
        self.data: dict[tuple[str, str], dict] = {}
        self.active: dict[str, dict] = {}

    def ensure_schema(self):
        pass

    def write(self, source, snapshot, files, linked):
        self.data[(source, snapshot)] = {
            "files": [asdict(f) for f in files],
            "symbols": {s.id: asdict(s) for s in linked.symbols},
            "calls": [asdict(c) for c in linked.calls],
            "endpoints": [asdict(e) for e in linked.endpoints],
        }

    def count(self, source, snapshot):
        data = self.data[(source, snapshot)]
        return {k: len(data[k]) for k in ("files", "symbols", "calls", "endpoints")}

    def activate(self, source, snapshot, info):
        self.active[source] = {**info, "snapshot": snapshot, "indexed_at": int(time.time())}

    def deactivate(self, source):
        self.active.pop(source, None)

    def sources(self):
        return dict(self.active)

    def snapshots(self, source):
        return {snap for name, snap in self.data if name == source}

    def delete(self, source, snapshot):
        self.data.pop((source, snapshot), None)

    def find_symbols(self, source, snapshot, name):
        return [s for s in self.data[(source, snapshot)]["symbols"].values()
                if name in (s["id"], s["qualname"], s["name"])][:20]

    def file_hashes(self, source, snapshot):
        return {f["path"]: f["hash"] for f in self.data[(source, snapshot)]["files"]}

    def all_symbols(self, source, snapshot):
        return list(self.data[(source, snapshot)]["symbols"].values())

    def all_calls(self, source, snapshot):
        return list(self.data[(source, snapshot)]["calls"])

    def neighbors(self, source, snapshot, ids, direction):
        data = self.data[(source, snapshot)]
        here, there = ("callee_id", "caller_id") if direction == "in" else ("caller_id", "callee_id")
        return [{"origin": c[here], "symbol": data["symbols"][c[there]],
                 "line": c["line"], "certainty": c["certainty"]}
                for c in data["calls"] if c[here] in ids]

    def endpoints(self, source, snapshot, handler_ids=None):
        data = self.data[(source, snapshot)]
        return [{**e, "handler": data["symbols"].get(e["handler_id"], {}).get("qualname")}
                for e in data["endpoints"]
                if handler_ids is None or e["handler_id"] in handler_ids]
