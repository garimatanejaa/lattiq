"""Wire the real stores together from config."""
from __future__ import annotations

from functools import cached_property

from starchart.config import Config, ConfigError
from starchart.sources.registry import SourceMap


class Runtime:
    def __init__(self, config: Config):
        self.config = config
        self.sources = SourceMap(config)

    def source(self, name: str):
        if name not in self.sources:
            known = ", ".join(self.sources) or "none"
            raise ConfigError(f"unknown source {name!r}; configured: {known}")
        return self.sources[name]

    @cached_property
    def graph(self):
        from starchart.store.graph import Neo4jGraphStore

        if not self.config.neo4j_password:
            raise ConfigError("NEO4J_PASSWORD is not set; run `starchart init`")
        return Neo4jGraphStore(self.config.neo4j_uri, self.config.neo4j_user, self.config.neo4j_password)

    @cached_property
    def embedder(self):
        from starchart.index.embed import FastEmbedder

        return FastEmbedder()

    @cached_property
    def vectors(self):
        from qdrant_client import QdrantClient

        from starchart.index.embed import DIMENSION
        from starchart.store.vectors import QdrantVectorStore

        return QdrantVectorStore(QdrantClient(url=self.config.qdrant_url), DIMENSION)

    @cached_property
    def jobs(self):
        from starchart.jobs import JobQueue

        return JobQueue(self.config.state_dir)

    @cached_property
    def notes(self):
        from starchart.notes import NoteStore

        return NoteStore(self.config.state_dir)

    def pipeline(self, grace_seconds: float = 60):
        from starchart.index.pipeline import Pipeline

        return Pipeline(self.sources, self.graph, self.vectors, self.embedder,
                        self.config.state_dir, grace_seconds)
