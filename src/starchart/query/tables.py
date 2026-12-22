"""Tables of a source and the code that touches them."""
from __future__ import annotations

from starchart.query.graph import MAX_DEPTH, _walk
from starchart.query.search import pick_sources

MAX_LISTED = 200


def _load(graph, source: str) -> tuple[str, dict, list[dict]]:
    snapshot = pick_sources(graph, source)[source]
    info = graph.sources()[source]
    return snapshot, info.get("tables", {}), info.get("table_access", [])


def users_of(access: list[dict], table: str) -> dict:
    pick = lambda mode: [{"symbol": a["symbol"], "path": a["file"], "line": a["line"]}
                         for a in access if a["table"] == table and a["mode"] == mode][:MAX_LISTED]
    return {"table": table, "readers": pick("read"), "writers": pick("write")}


def list_tables(graph, source: str) -> dict:
    _, tables, access = _load(graph, source)
    def count(name, mode):
        return sum(a["table"] == name and a["mode"] == mode for a in access)

    return {"source": source, "tables": [
        {"table": name, "columns": len(tables[name]["columns"]),
         "readers": count(name, "read"), "writers": count(name, "write")}
        for name in sorted(tables)
    ]}


def describe_table(graph, source: str, table: str) -> dict:
    snapshot, tables, access = _load(graph, source)
    name = table.lower()
    if name not in tables:
        known = ", ".join(sorted(tables)[:40]) or "none found"
        raise ValueError(f"unknown table: {table}; tables: {known}")
    reached: set[str] = set()
    for item in access:
        if item["table"] == name and item["symbol_id"]:
            symbol = graph.find_symbols(source, snapshot, item["symbol_id"])
            if symbol:
                reached |= _walk(graph, source, snapshot, symbol[0], "in", MAX_DEPTH)[2]
    return {
        "source": source, "columns": tables[name]["columns"],
        "changes": [{k: c[k] for k in ("file", "line", "action")} for c in tables[name]["changes"]],
        **users_of(access, name),
        "endpoints": graph.endpoints(source, snapshot, sorted(reached)) if reached else [],
    }
