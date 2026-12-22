import pytest
from qdrant_client import QdrantClient

from fakes import FakeEmbedder, MemoryGraphStore
from starchart.config import SourceConfig
from starchart.index.pipeline import Pipeline
from starchart.sources.local import LocalSource
from starchart.store.vectors import QdrantVectorStore


def write(root, files):
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    return root


@pytest.fixture
def stack(tmp_path, repo):
    source = LocalSource(SourceConfig(name="app", path=repo))
    graph, embedder = MemoryGraphStore(), FakeEmbedder()
    vectors = QdrantVectorStore(QdrantClient(":memory:"), embedder.dimension)
    pipeline = Pipeline({"app": source}, graph, vectors, embedder, tmp_path / "state", grace_seconds=0)
    return pipeline, graph, vectors, embedder
