"""Walk the call graph. Ambiguous names return candidates instead of a guess."""
from __future__ import annotations

from starchart.query.search import MAX_RESULTS, pick_sources

MAX_DEPTH = 6


def _view(source: str, symbol: dict) -> dict:
    return {"source": source, "symbol": symbol["qualname"], "id": symbol["id"],
            "path": symbol["path"], "line": symbol["start"]}


def _locate(graph, symbol: str, source: str | None):
    matches = [
        (name, snapshot, found)
        for name, snapshot in pick_sources(graph, source).items()
        for found in graph.find_symbols(name, snapshot, symbol)
    ]
    if len(matches) == 1:
        return matches[0], None
    if not matches:
        return None, {"error": f"no symbol named {symbol!r}"}
    return None, {
        "ambiguous": True,
        "hint": "call again with one of these ids as `symbol`",
        "candidates": [_view(name, found) for name, _, found in matches[:20]],
    }


def _walk(graph, source: str, snapshot: str, start: dict, direction: str, depth: int):
    """Breadth first, so each symbol is reported at its shortest distance."""
    seen = {start["id"]}
    frontier = [start["id"]]
    found: list[dict] = []
    truncated = False
    for step in range(1, max(1, min(depth, MAX_DEPTH)) + 1):
        if not frontier or truncated:
            break
        by_id = {start["id"]: start["qualname"], **{f["id"]: f["symbol"] for f in found}}
        next_frontier = []
        for row in graph.neighbors(source, snapshot, frontier, direction):
            symbol = row["symbol"]
            if symbol["id"] in seen:
                continue
            if len(found) >= MAX_RESULTS:
                truncated = True
                break
            seen.add(symbol["id"])
            next_frontier.append(symbol["id"])
            found.append({
                **_view(source, symbol),
                "depth": step,
                "via": by_id[row["origin"]],
                "call_line": row["line"],
                "certainty": row["certainty"],
            })
        frontier = next_frontier
    return found, truncated, seen


def who_calls(graph, symbol: str, source: str | None = None, depth: int = 3) -> dict:
    match, problem = _locate(graph, symbol, source)
    if problem:
        return problem
    name, snapshot, target = match
    callers, truncated, seen = _walk(graph, name, snapshot, target, "in", depth)
    return {
        "target": _view(name, target),
        "callers": callers,
        "endpoints": graph.endpoints(name, snapshot, sorted(seen)),
        "truncated": truncated,
    }


def calls_from(graph, symbol: str, source: str | None = None, depth: int = 3) -> dict:
    match, problem = _locate(graph, symbol, source)
    if problem:
        return problem
    name, snapshot, origin = match
    callees, truncated, _ = _walk(graph, name, snapshot, origin, "out", depth)
    return {
        "source_symbol": _view(name, origin),
        "callees": callees,
        "unresolved": origin.get("unresolved", []),
        "truncated": truncated,
    }


def list_endpoints(graph, source: str | None = None) -> dict:
    items = [
        {"source": name, **endpoint}
        for name, snapshot in pick_sources(graph, source).items()
        for endpoint in graph.endpoints(name, snapshot)
    ]
    return {"endpoints": items[:MAX_RESULTS], "truncated": len(items) > MAX_RESULTS}
