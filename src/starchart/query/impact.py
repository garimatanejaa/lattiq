"""What a change can break, and how risky one symbol is to change."""
from __future__ import annotations

from starchart.query import diff as unified
from starchart.query.architecture import TEST_PATH
from starchart.query.dependencies import callers_of
from starchart.query.graph import MAX_DEPTH, _locate, _view, _walk
from starchart.query.search import MAX_RESULTS, pick_sources
from starchart.query.tables import users_of
from starchart.schema.replay import statements, touched

MAX_DIFF_CHARS = 2_000_000


def _match_path(path: str, known: set[str]) -> str | None:
    """Diff paths start at the repository; the source may be a folder inside it."""
    if path in known:
        return path
    inside = [k for k in known if path.endswith("/" + k)]
    return max(inside, key=len) if inside else None


def _owner(symbols: list[dict], line: int, inserted: str | None) -> dict | None:
    """Innermost symbol holding `line`. For an insertion, `line` is the one before it."""
    holding = []
    for s in symbols:
        first = s.get("doc_start") or s["start"]
        if inserted is None:
            inside = first <= line <= s["end"]
        else:  # between line and line+1; after the last line only if indented into the body
            inside = first <= line < s["end"] or (line == s["end"] and inserted[:1] in (" ", "\t"))
        if inside:
            holding.append(s)
    return min(holding, key=lambda s: s["end"] - s["start"]) if holding else None


def _changed_symbols(files: list, symbols: list[dict], after: bool):
    by_path: dict[str, list[dict]] = {}
    for symbol in symbols:
        if symbol["kind"] != "module":
            by_path.setdefault(symbol["path"], []).append(symbol)
    known = {s["path"] for s in symbols}
    changed: dict[str, dict] = {}
    outside: dict[str, set[int]] = {}
    missing: list[str] = []
    for item in files:
        name = item.new if after else item.old
        path = _match_path(name, known) if name else None
        if path is None:
            missing.append(item.new or item.old)
            continue
        removed_sign = "+" if after else "-"  # the lines that exist in the indexed side
        previous = 0
        replacing = False
        for sign, old_no, new_no, text in item.lines:
            number = new_no if after else old_no
            if sign == " ":
                previous, replacing = number, False
                continue
            if sign == removed_sign:
                previous, replacing = number, True
                if not text.strip():
                    continue
                line, inserted = number, None
            else:
                if replacing or not text.strip():
                    continue  # already counted by the lines it replaces, or blank
                line, inserted = previous or number - 1, text
            owner = _owner(by_path.get(path, []), line, inserted)
            if owner:
                changed[owner["id"]] = owner
            else:
                outside.setdefault(path, set()).add(max(line, 1))
    return changed, {p: sorted(n) for p, n in outside.items()}, missing


def _schema_changes(files: list, info: dict, after: bool) -> set[str]:
    """Tables a diff's .sql files create, change or drop."""
    names: set[str] = set()
    tables = info.get("tables", {})
    for item in files:
        for sign, side in (("+", 2), ("-", 1)):
            text = "\n".join(line[3] for line in item.lines if line[0] == sign)
            names |= {n for statement, *_ in statements(text) for n in touched(statement)}
        # an edit inside an existing statement: find it by line
        path = item.new if after else item.old
        changed = {line[2] if after else line[1] for line in item.lines if line[0] != " "}
        for name, table in tables.items():
            for change in table["changes"]:
                if path and (path == change["file"] or path.endswith("/" + change["file"])):
                    if any(change["line"] <= n <= change["end"] for n in changed):
                        names.add(name)
    return names


def change_impact(graph, diff: str, source: str | None = None, depth: int = 3, indexed: str = "before") -> dict:
    if indexed not in ("before", "after"):
        raise ValueError('indexed must be "before" or "after"')
    if len(diff) > MAX_DIFF_CHARS:
        raise ValueError("diff is too large; send it in parts")
    parsed = unified.parse(diff)
    schema = [f for f in parsed if (f.new or f.old or "").endswith(".sql")]
    files = [f for f in parsed if f not in schema]
    if not parsed:
        raise ValueError("no file changes found; pass the output of `git diff`")
    active = pick_sources(graph, source)
    if len(active) != 1:
        raise ValueError(f"say which source the diff belongs to: {', '.join(sorted(active)) or 'none indexed'}")
    (name, snapshot), = active.items()

    changed, outside, missing = _changed_symbols(files, graph.all_symbols(name, snapshot), indexed == "after")
    depth = max(1, min(depth, MAX_DEPTH))
    info = graph.sources()[name]
    access = info.get("table_access", [])
    used = {a["table"] for a in access if a["symbol_id"] in changed}
    used |= _schema_changes(schema, info, indexed == "after")
    affected: dict[str, dict] = {}
    tests: dict[str, dict] = {}
    reached = set(changed)
    truncated = False
    for symbol in changed.values():
        callers, cut, seen = _walk(graph, name, snapshot, symbol, "in", MAX_DEPTH)
        truncated |= cut
        reached |= seen
        for caller in callers:
            if caller["id"] in changed:
                continue
            if TEST_PATH.search(caller["path"]):
                bucket = tests  # tests are listed at any distance
            elif caller["depth"] <= depth:
                bucket = affected
            else:
                continue
            if caller["id"] not in bucket or caller["depth"] < bucket[caller["id"]]["depth"]:
                bucket[caller["id"]] = caller

    order = lambda c: (c["depth"], c["path"], c["line"])
    endpoints = graph.endpoints(name, snapshot, sorted(reached)) if reached else []
    return {
        "source": name,
        "changed": [_view(name, s) for s in sorted(changed.values(), key=lambda s: (s["path"], s["start"]))],
        "affected": sorted(affected.values(), key=order)[:MAX_RESULTS],
        "endpoints": endpoints,
        "external_callers": callers_of(graph, name, endpoints),
        "tables": [users_of(access, table) for table in sorted(used)],
        "tests": sorted(tests.values(), key=order)[:MAX_RESULTS],
        "outside_functions": outside,
        "not_indexed": missing,
        "truncated": truncated or len(affected) > MAX_RESULTS,
    }


def risk_score(graph, symbol: str, source: str | None = None) -> dict:
    """Callers 35, reach 25, endpoints 25, not reached by any test 15."""
    match, problem = _locate(graph, symbol, source)
    if problem:
        return problem
    name, snapshot, found = match
    callers, truncated, seen = _walk(graph, name, snapshot, found, "in", MAX_DEPTH)
    code = [c for c in callers if not TEST_PATH.search(c["path"])]
    direct = [c for c in code if c["depth"] == 1]
    endpoints = graph.endpoints(name, snapshot, sorted(seen))
    tested = TEST_PATH.search(found["path"]) or len(code) < len(callers)

    score = min(len(direct) / 10, 1) * 35 + min(len(code) / 25, 1) * 25
    score += min(10 + 5 * len(endpoints), 25) if endpoints else 0
    score += 0 if tested else 15

    reasons = [f"{len(direct)} direct callers, {len(code)} in total (tests not counted)"]
    if endpoints:
        shown = ", ".join(f"{e['method']} {e['path']}" for e in endpoints[:5])
        reasons.append(f"reached from {len(endpoints)} endpoint(s): {shown}")
    if not tested:
        reasons.append("no test was found calling it, directly or indirectly")
    by_name = sum(1 for c in direct if c["certainty"] == "likely")
    if by_name:
        reasons.append(f"{by_name} direct caller(s) matched by name only")
    if truncated:
        reasons.append("too many callers to follow; the real reach is larger")
    total = round(score)
    return {**_view(name, found), "score": total,
            "level": "high" if total >= 60 else "medium" if total >= 30 else "low", "reasons": reasons}
