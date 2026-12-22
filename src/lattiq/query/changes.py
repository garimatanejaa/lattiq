"""What differs between a source on disk and its index."""
from __future__ import annotations

MAX_LISTED = 500


def changed_files(graph, sources: dict, source: str) -> dict:
    if source not in sources:
        raise ValueError(f"unknown source: {source}")
    current = graph.sources().get(source)
    if current is None:
        return {"source": source, "indexed": False, "note": "not indexed yet; use reindex"}
    before = graph.file_hashes(source, current["snapshot"])
    now = {f.path: f.hash for f in sources[source].files()}
    lists = {
        "added": sorted(set(now) - set(before)),
        "modified": sorted(p for p in set(now) & set(before) if now[p] != before[p]),
        "removed": sorted(set(before) - set(now)),
    }
    total = sum(map(len, lists.values()))
    return {"source": source, "indexed": True, "indexed_at": current["indexed_at"], "stale": total > 0,
            "changed_total": total, **{k: v[:MAX_LISTED] for k, v in lists.items()}}
