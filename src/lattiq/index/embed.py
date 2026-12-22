"""Embeddings. A model that cannot load is an error, never a silent fallback."""
from __future__ import annotations

import os

MODEL = "BAAI/bge-small-en-v1.5"
DIMENSION = 384


class FastEmbedder:
    name = MODEL
    dimension = DIMENSION

    def __init__(self):
        from fastembed import TextEmbedding

        self._model = TextEmbedding(MODEL, cache_dir=os.environ.get("FASTEMBED_CACHE"))

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._model.embed(texts, batch_size=64)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._model.query_embed(text))).tolist()
