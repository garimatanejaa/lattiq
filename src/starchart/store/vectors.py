"""Qdrant vector store: one collection, filtered by source and snapshot."""
from __future__ import annotations

import uuid
from dataclasses import asdict

from qdrant_client import QdrantClient, models

from starchart.model import Chunk
from starchart.store.graph import batches

COLLECTION = "chunks"


def _match(source: str, snapshot: str) -> models.Filter:
    return models.Filter(must=[
        models.FieldCondition(key="source", match=models.MatchValue(value=source)),
        models.FieldCondition(key="snapshot", match=models.MatchValue(value=snapshot)),
    ])


class QdrantVectorStore:
    def __init__(self, client: QdrantClient, dimension: int):
        self.client = client
        self.dimension = dimension

    def ensure_collection(self) -> None:
        if not self.client.collection_exists(COLLECTION):
            self.client.create_collection(
                COLLECTION,
                vectors_config=models.VectorParams(size=self.dimension, distance=models.Distance.COSINE),
            )

    def ping(self) -> None:
        self.client.get_collections()

    def write(self, source: str, snapshot: str, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        self.ensure_collection()
        points = [
            models.PointStruct(
                id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{source}:{snapshot}:{chunk.id}")),
                vector=vector,
                payload={**asdict(chunk), "source": source, "snapshot": snapshot},
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]
        for batch in batches(points):
            self.client.upsert(COLLECTION, points=batch)

    def count(self, source: str, snapshot: str) -> int:
        self.ensure_collection()
        return self.client.count(COLLECTION, count_filter=_match(source, snapshot), exact=True).count

    def delete(self, source: str, snapshot: str) -> None:
        self.ensure_collection()
        self.client.delete(COLLECTION, points_selector=models.FilterSelector(filter=_match(source, snapshot)))

    def search(self, vector: list[float], active: dict[str, str], limit: int,
               kind: str | None = None) -> list[dict]:
        if not active:
            return []
        self.ensure_collection()
        query_filter = models.Filter(
            should=[_match(s, snap) for s, snap in active.items()],
            must=[models.FieldCondition(key="kind", match=models.MatchValue(value=kind))] if kind else None,
        )
        points = self.client.query_points(
            COLLECTION, query=vector, query_filter=query_filter, limit=limit, with_payload=True,
        ).points
        return [{**(p.payload or {}), "score": round(p.score, 4)} for p in points]
