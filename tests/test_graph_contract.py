"""Same behaviour from the fake and the real store. Neo4j part needs a throwaway database."""
import os
import uuid

import pytest

from fakes import MemoryGraphStore
from starchart.index.linker import Linked
from starchart.model import Call, Endpoint, SourceFile, Symbol
from starchart.store.graph import Neo4jGraphStore


@pytest.fixture(params=["memory", "neo4j"])
def store(request):
    if request.param == "memory":
        yield MemoryGraphStore()
        return
    uri = os.environ.get("STARCHART_TEST_NEO4J_URI")
    if not uri:
        pytest.skip("STARCHART_TEST_NEO4J_URI not set")
    neo = Neo4jGraphStore(uri, "neo4j", os.environ["STARCHART_TEST_NEO4J_PASSWORD"])
    yield neo
    neo.close()


def test_contract(store):
    source, snapshot = f"test-{uuid.uuid4().hex[:8]}", "s1"
    a, b = (Symbol(i, i, i, "function", "a.py", n, n, i) for n, i in enumerate(("a", "b"), 1))
    linked = Linked([a, b], [Call("a", "b", 1, "exact")],
                    [Endpoint("GET", "/x", "a.py", 1, "a"), Endpoint("GET", "/y", "a.py", 2, None)])
    store.ensure_schema()
    try:
        store.write(source, snapshot, [SourceFile(source, "a.py", "python", "", "h")], linked)
        assert store.count(source, snapshot) == {"files": 1, "symbols": 2, "calls": 1, "endpoints": 2}
        assert source not in store.sources()
        store.activate(source, snapshot, {"fingerprint": "f", "failed_files": {}})
        assert store.sources()[source]["snapshot"] == snapshot
        assert [s["id"] for s in store.find_symbols(source, snapshot, "a")] == ["a"]
        assert [r["symbol"]["id"] for r in store.neighbors(source, snapshot, ["b"], "in")] == ["a"]
        assert [r["symbol"]["id"] for r in store.neighbors(source, snapshot, ["a"], "out")] == ["b"]
        assert [e["handler"] for e in store.endpoints(source, snapshot, ["a"])] == ["a"]
        assert len(store.endpoints(source, snapshot)) == 2
        assert store.file_hashes(source, snapshot) and all(store.file_hashes(source, snapshot).values())
        assert sorted(s["id"] for s in store.all_symbols(source, snapshot)) == ["a", "b"]
        assert all({"end", "doc_start"} <= set(s) for s in store.all_symbols(source, snapshot))
        assert [(c["caller_id"], c["callee_id"], c["certainty"])
                for c in store.all_calls(source, snapshot)] == [("a", "b", "exact")]
        assert store.snapshots(source) == {snapshot}
    finally:
        store.delete(source, snapshot)
        if isinstance(store, Neo4jGraphStore):
            store._run("MATCH (s:Source {name: $name}) DELETE s", name=source)
    assert store.snapshots(source) == set()
    store.deactivate(source)
    assert source not in store.sources()
