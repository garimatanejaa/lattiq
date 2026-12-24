"""Wire the real stores together from config."""
from __future__ import annotations

from functools import cached_property

from lattiq.config import Config, ConfigError
from lattiq.sources.registry import SourceMap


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
        from lattiq.store.graph import Neo4jGraphStore

        if not self.config.neo4j_password:
            raise ConfigError("NEO4J_PASSWORD is not set; run `lattiq init`")
        return Neo4jGraphStore(self.config.neo4j_uri, self.config.neo4j_user, self.config.neo4j_password)

    @cached_property
    def embedder(self):
        from lattiq.index.embed import FastEmbedder

        return FastEmbedder()

    @cached_property
    def vectors(self):
        from qdrant_client import QdrantClient

        from lattiq.index.embed import DIMENSION
        from lattiq.store.vectors import QdrantVectorStore

        return QdrantVectorStore(QdrantClient(url=self.config.qdrant_url), DIMENSION)

    @cached_property
    def jobs(self):
        from lattiq.jobs import JobQueue

        return JobQueue(self.config.state_dir)

    @cached_property
    def saved(self):
        from lattiq.store.files import FileStore

        return FileStore(self.config.state_dir)

    @cached_property
    def notes(self):
        from lattiq.notes import NoteStore

        return NoteStore(self.config.state_dir)

    def pipeline(self, grace_seconds: float = 60):
        from lattiq.index.pipeline import Pipeline

        return Pipeline(self.sources, self.graph, self.vectors, self.embedder,
                        self.config.state_dir, grace_seconds)
