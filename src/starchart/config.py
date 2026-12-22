"""Load starchart.toml. Secrets come from the environment only."""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(Exception):
    pass


@dataclass
class SourceConfig:
    name: str
    path: Path
    type: str = "local"
    exclude: list[str] = field(default_factory=list)


@dataclass
class Config:
    sources: list[SourceConfig]
    host: str = "127.0.0.1"
    port: int = 8080
    state_dir: Path = Path(".state")
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = ""
    qdrant_url: str = "http://localhost:6333"
    token: str = ""

    def source(self, name: str) -> SourceConfig:
        for item in self.sources:
            if item.name == name:
                return item
        known = ", ".join(s.name for s in self.sources) or "none"
        raise ConfigError(f"unknown source {name!r}; configured: {known}")


def load_config(path: str | Path) -> Config:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"config file not found: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from None

    sources: list[SourceConfig] = []
    for item in data.get("sources", []):
        name = str(item.get("name", ""))
        if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
            raise ConfigError(f"source name must use letters, digits, . _ - only: {name!r}")
        if any(s.name == name for s in sources):
            raise ConfigError(f"duplicate source name: {name}")
        if item.get("type", "local") != "local":
            raise ConfigError(f"source {name}: only type = \"local\" is supported")
        if not item.get("path"):
            raise ConfigError(f"source {name}: path is required")
        root = Path(item["path"]).expanduser()
        if not root.is_absolute():
            root = (path.parent / root).resolve()
        sources.append(SourceConfig(name=name, path=root, exclude=list(item.get("exclude", []))))

    server = data.get("server", {})
    env = os.environ
    return Config(
        sources=sources,
        host=env.get("STARCHART_HOST") or server.get("host", "127.0.0.1"),
        port=int(env.get("STARCHART_PORT") or server.get("port", 8080)),
        state_dir=Path(env.get("STARCHART_STATE_DIR") or path.parent / ".state"),
        neo4j_uri=env.get("NEO4J_URI", "bolt://localhost:7687"),
        neo4j_user=env.get("NEO4J_USER", "neo4j"),
        neo4j_password=env.get("NEO4J_PASSWORD", ""),
        qdrant_url=env.get("QDRANT_URL", "http://localhost:6333"),
        token=env.get("STARCHART_TOKEN", "").strip(),
    )
