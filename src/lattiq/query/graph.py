"""Walk the call graph. Ambiguous names return candidates instead of a guess."""
from __future__ import annotations

from lattiq.query.search import MAX_RESULTS, pick_sources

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
        "hint": "call again with one of these ids in place of the name",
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


MAX_PATH_STEPS = 8
MAX_VISITED = 5000


def _shortest(graph, source: str, snapshot: str, start: dict, goal: dict):
    """(steps from start to goal or None, whether the search was cut short)."""
    came_from: dict[str, tuple | None] = {start["id"]: None}
    symbols = {start["id"]: start}
    frontier = [start["id"]]
    for _ in range(MAX_PATH_STEPS):
        if goal["id"] in came_from or not frontier:
            break
        if len(came_from) > MAX_VISITED:
            return None, True
        next_frontier = []
        for row in graph.neighbors(source, snapshot, frontier, "out"):
            found = row["symbol"]["id"]
            if found not in came_from:
                came_from[found] = (row["origin"], row["line"], row["certainty"])
                symbols[found] = row["symbol"]
                next_frontier.append(found)
        frontier = next_frontier
    if goal["id"] not in came_from:
        return None, False

    steps, current = [], goal["id"]
    while current is not None:
        step = _view(source, symbols[current])
        link = came_from[current]
        if link:
            step["call_line"], step["certainty"] = link[1], link[2]  # line is in the previous step
        steps.append(step)
        current = link[0] if link else None
    return steps[::-1], False


def find_path(graph, from_symbol: str, to_symbol: str, source: str | None = None) -> dict:
    ends = []
    for argument, value in (("from_symbol", from_symbol), ("to_symbol", to_symbol)):
        match, problem = _locate(graph, value, source)
        if problem:
            return {"argument": argument, **problem}
        ends.append(match)
    (name, snapshot, start), (other, other_snapshot, goal) = ends
    if name != other:
        return {"path": [], "note": "find_path stays within one source; use dependencies for links between sources"}
    steps, truncated = _shortest(graph, name, snapshot, start, goal)
    if steps:
        return {"path": steps}
    note = f"no call path within {MAX_PATH_STEPS} steps"
    if truncated:
        note = "search stopped: too many symbols to follow"
    elif _shortest(graph, name, snapshot, goal, start)[0]:
        note += f"; there is one the other way, from {goal['qualname']} to {start['qualname']}"
    return {"path": [], "note": note}


def explain_symbol(graph, symbol: str, source: str | None = None) -> dict:
    match, problem = _locate(graph, symbol, source)
    if problem:
        return problem
    name, snapshot, found = match
    callers, callers_cut, seen = _walk(graph, name, snapshot, found, "in", MAX_DEPTH)
    callees, callees_cut, _ = _walk(graph, name, snapshot, found, "out", 1)
    return {
        **_view(name, found),
        "kind": found["kind"],
        "end_line": found["end"],
        "signature": found["signature"],
        "comment": found.get("doc", ""),
        "called_by": [c for c in callers if c["depth"] == 1],
        "calls": callees,
        "unresolved": found.get("unresolved", []),
        "tables": [{"table": t, "mode": m} for t, m in sorted(
            {(a["table"], a["mode"]) for a in graph.sources()[name].get("table_access", [])
             if a["symbol_id"] == found["id"]})],
        "endpoints": graph.endpoints(name, snapshot, sorted(seen)),
        "truncated": callers_cut or callees_cut,
    }
