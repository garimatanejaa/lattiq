"""Whole-source views: what is depended on, what is circular, what is in here."""
from __future__ import annotations

import re
from collections import Counter, deque

from starchart.query.graph import _view
from starchart.query.search import pick_sources

TEST_PATH = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*\.py$|\.(test|spec)\.[jt]sx?$")
MAX_CYCLES = 20
MAX_MEMBERS = 30


def _load(graph, source: str, include_tests: bool):
    snapshot = pick_sources(graph, source)[source]
    symbols = {
        s["id"]: s for s in graph.all_symbols(source, snapshot)
        if include_tests or not TEST_PATH.search(s["path"])
    }
    calls = [c for c in graph.all_calls(source, snapshot)
             if c["caller_id"] in symbols and c["callee_id"] in symbols]
    return snapshot, symbols, calls


def _rank(source: str, symbols: dict, calls: list[dict], limit: int) -> list[dict]:
    callers: dict[str, dict[str, str]] = {}  # callee -> caller -> best certainty
    for call in calls:
        if call["caller_id"] == call["callee_id"] or symbols[call["callee_id"]]["kind"] == "module":
            continue
        seen = callers.setdefault(call["callee_id"], {})
        if seen.get(call["caller_id"]) != "exact":
            seen[call["caller_id"]] = call["certainty"]
    ranked = sorted(callers, key=lambda i: (-len(callers[i]), symbols[i]["path"], symbols[i]["start"]))
    return [
        {**_view(source, symbols[i]), "callers": len(callers[i]),
         "by_name_only": sum(1 for c in callers[i].values() if c == "likely")}
        for i in ranked[: max(1, min(limit, 100))]
    ]


def hotspots(graph, source: str, limit: int = 20, include_tests: bool = False) -> dict:
    _, symbols, calls = _load(graph, source, include_tests)
    return {"hotspots": _rank(source, symbols, calls, limit)}


def _groups(edges: dict[str, list[str]]) -> list[list[str]]:
    """Strongly connected groups (Tarjan), without recursion so long chains are fine."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    groups = []
    for root in edges:
        if root in index:
            continue
        work = [(root, iter(edges[root]))]
        index[root] = low[root] = len(index)
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            child = next(children, None)
            if child is None:
                work.pop()
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[node])
                if low[node] == index[node]:
                    group = []
                    while not group or group[-1] != node:
                        group.append(stack.pop())
                        on_stack.discard(group[-1])
                    if len(group) > 1:
                        groups.append(group)
            elif child not in index:
                index[child] = low[child] = len(index)
                stack.append(child)
                on_stack.add(child)
                work.append((child, iter(edges.get(child, []))))
            elif child in on_stack:
                low[node] = min(low[node], index[child])
    return groups


def _loop(edges: dict[str, list[str]], members: set[str], start: str) -> list[str]:
    """Shortest way from `start` back to itself."""
    came_from: dict[str, str] = {}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        for child in edges.get(node, []):
            if child == start:
                path = [node]
                while path[-1] != start:
                    path.append(came_from[path[-1]])
                return [*path[::-1], start]
            if child in members and child not in came_from:
                came_from[child] = node
                queue.append(child)
    return [start]


def _cycles(source: str, symbols: dict, calls: list[dict]) -> list[dict]:
    edges: dict[str, list[str]] = {}
    certainty: dict[tuple[str, str], str] = {}
    for call in sorted(calls, key=lambda c: (c["caller_id"], c["callee_id"])):
        pair = (call["caller_id"], call["callee_id"])
        if pair[0] == pair[1]:
            continue
        if pair not in certainty:
            edges.setdefault(pair[0], []).append(pair[1])
        if certainty.get(pair) != "exact":
            certainty[pair] = call["certainty"]

    order = lambda i: (symbols[i]["path"], symbols[i]["start"])
    found = []
    for group in sorted(_groups(edges), key=lambda g: (len(g), min(map(order, g)))):
        members = sorted(group, key=order)
        loop = _loop(edges, set(members), members[0])
        found.append({
            "size": len(members),
            # false when the example loop depends on a name-only link
            "certain": all(certainty[pair] == "exact" for pair in zip(loop, loop[1:])),
            "example": [_view(source, symbols[i]) for i in loop[:MAX_MEMBERS]],
            "members": [symbols[i]["qualname"] for i in members[:MAX_MEMBERS]],
        })
    return found


def cycles(graph, source: str, include_tests: bool = False) -> dict:
    _, symbols, calls = _load(graph, source, include_tests)
    found = _cycles(source, symbols, calls)
    return {"cycles": found[:MAX_CYCLES], "total": len(found)}


def summarize(graph, source: str) -> dict:
    snapshot, symbols, calls = _load(graph, source, include_tests=False)
    info = graph.sources()[source]
    endpoints = graph.endpoints(source, snapshot)
    return {
        "source": source,
        "languages": info.get("languages", {}),
        "symbols_outside_tests": dict(Counter(s["kind"] for s in symbols.values() if s["kind"] != "module")),
        "endpoint_count": len(endpoints),
        "endpoints": [{k: e[k] for k in ("method", "path", "handler")} for e in endpoints[:50]],
        "packages": info.get("packages", {}),
        "hotspots": _rank(source, symbols, calls, 10),
        "cycle_count": len(_cycles(source, symbols, calls)),
    }
