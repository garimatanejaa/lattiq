from __future__ import annotations

MAX_RESULTS = 200


def pick_sources(graph, source: str | None) -> dict[str, str]:
    """Name -> active snapshot, for one source or all."""
    active = {name: info["snapshot"] for name, info in graph.sources().items()}
    if source is None:
        return active
    if source not in active:
        known = ", ".join(sorted(active)) or "none yet"
        raise ValueError(f"source {source!r} is not indexed; indexed: {known}")
    return {source: active[source]}


def find_code(graph, vectors, embedder, query: str, source: str | None = None, limit: int = 8,
              kind: str | None = None) -> list[dict]:
    if not query.strip():
        raise ValueError("query is empty")
    if kind not in (None, "code", "doc", "package", "schema"):
        raise ValueError('kind must be "code", "doc", "package" or "schema"')
    active = pick_sources(graph, source)
    hits = vectors.search(embedder.embed_query(query), active, max(1, min(limit, 50)), kind)
    return [
        {**{key: hit[key] for key in ("source", "path", "start", "end", "score", "text")},
         "kind": hit.get("kind", "code"), "title": hit.get("title", "")}
        for hit in hits
    ]
