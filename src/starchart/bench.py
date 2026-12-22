"""Ask known questions of an indexed source and check the answers."""
from __future__ import annotations

import json
import time
import tomllib
from pathlib import Path

from starchart.query import graph as graph_query
from starchart.query import search

MIN_FOUND = 0.9
MAX_SECONDS = 2.0
TOP = 3  # a search answer only counts if it is this near the top


def _find_code(runtime, q):
    hits = search.find_code(runtime.graph, runtime.vectors, runtime.embedder, q["query"], q["source"], TOP)
    return hits, {h["path"] for h in hits}


def _who_calls(runtime, q):
    answer = graph_query.who_calls(runtime.graph, q["query"], q["source"])
    return answer, {c["symbol"] for c in answer.get("callers", [])}


def _calls_from(runtime, q):
    answer = graph_query.calls_from(runtime.graph, q["query"], q["source"])
    return answer, {c["symbol"] for c in answer.get("callees", [])}


TOOLS = {"find_code": _find_code, "who_calls": _who_calls, "calls_from": _calls_from}


def run(runtime, path: Path) -> dict:
    questions = tomllib.loads(Path(path).read_text()).get("questions", [])
    if not questions:
        raise ValueError(f"no [[questions]] in {path}")
    for q in questions:
        if q.get("tool") not in TOOLS or not q.get("query") or not q.get("source") or not q.get("expect"):
            raise ValueError(f"each question needs source, query, expect and a tool from {sorted(TOOLS)}: {q}")
    runtime.embedder.embed_query("warm up")  # model loading is not response time

    results = []
    for q in questions:
        start = time.perf_counter()
        answer, seen = TOOLS[q["tool"]](runtime, q)
        results.append({
            "tool": q["tool"], "query": q["query"], "missing": [e for e in q["expect"] if e not in seen],
            "seconds": round(time.perf_counter() - start, 3), "bytes": len(json.dumps(answer)), "answer": answer,
        })
    found = sum(not r["missing"] for r in results)
    slowest = max(r["seconds"] for r in results)
    return {"found": found, "total": len(results), "slowest_seconds": slowest,
            "passed": found / len(results) >= MIN_FOUND and slowest <= MAX_SECONDS, "results": results}
