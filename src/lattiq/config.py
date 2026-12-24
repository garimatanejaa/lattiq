"""Load lattiq.toml. Secrets come from the environment only."""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(Exception):
    pass


NAME = re.compile(r"(?!\.+$)[A-Za-z0-9._-]+")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/(?!\.+$)[A-Za-z0-9._-]+")
BRANCH = re.compile(r"(?!-)(?!.*\.\.)[A-Za-z0-9._/-]+")


@dataclass
class SourceConfig:
    name: str
    path: Path
    type: str = "local"
    exclude: list[str] = field(default_factory=list)
    repo: str = ""  # "owner/name", for type "github"
    branch: str = ""


@dataclass
class OrgConfig:
    """Every repository of a GitHub organisation or user that matches."""
    owner: str
    include: list[str] = field(default_factory=lambda: ["*"])
    exclude: list[str] = field(default_factory=list)
    forks: bool = False
    archived: bool = False


@dataclass
class AuthConfig:
    """Login through an OpenID Connect provider."""
    issuer: str
    audience: str
    allowed_emails: list[str] = field(default_factory=list)
    allowed_domains: list[str] = field(default_factory=list)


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
    read_token: str = ""  # may call read tools only
    orgs: list[OrgConfig] = field(default_factory=list)
    schedule_minutes: int = 0  # 0: only when asked
    auth: AuthConfig | None = None
    public_url: str = ""
    github_token: str = ""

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

    env = os.environ
    state_dir = Path(env.get("LATTIQ_STATE_DIR") or path.parent / ".state").resolve()
    sources: list[SourceConfig] = []
    for item in data.get("sources", []):
        name = str(item.get("name", ""))
        if not NAME.fullmatch(name):
            raise ConfigError(f"source name must use letters, digits, . _ - only: {name!r}")
        if any(s.name == name for s in sources):
            raise ConfigError(f"duplicate source name: {name}")
        kind, exclude = item.get("type", "local"), list(item.get("exclude", []))
        if kind == "github":
            repo, branch = str(item.get("repo", "")), str(item.get("branch", ""))
            if not REPO.fullmatch(repo):
                raise ConfigError(f"source {name}: repo must look like \"owner/name\", not {repo!r}")
            if branch and not BRANCH.fullmatch(branch):
                raise ConfigError(f"source {name}: bad branch name: {branch!r}")
            sources.append(SourceConfig(name, state_dir / "checkouts" / name, "github", exclude, repo, branch))
            continue
        if kind != "local":
            raise ConfigError(f"source {name}: type must be \"local\" or \"github\"")
        if not item.get("path"):
            raise ConfigError(f"source {name}: path is required")
        root = Path(item["path"]).expanduser()
        if not root.is_absolute():
            root = (path.parent / root).resolve()
        sources.append(SourceConfig(name=name, path=root, exclude=exclude))

    orgs = []
    for item in data.get("github_orgs", []):
        owner = str(item.get("owner", ""))
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", owner):
            raise ConfigError(f"github_orgs: bad owner: {owner!r}")
        orgs.append(OrgConfig(owner, list(item.get("include", ["*"])), list(item.get("exclude", [])),
                              bool(item.get("forks", False)), bool(item.get("archived", False))))

    minutes = int(data.get("schedule", {}).get("every_minutes", 0))
    if minutes and minutes < 5:
        raise ConfigError("schedule.every_minutes must be 0 (off) or at least 5")

    auth = None
    if login := data.get("auth"):
        issuer, audience = str(login.get("issuer", "")), str(login.get("audience", ""))
        if not issuer.startswith("https://") or not audience:
            raise ConfigError("auth needs an https:// issuer and an audience")
        auth = AuthConfig(issuer, audience, [e.lower() for e in login.get("allowed_emails", [])],
                          [d.lower() for d in login.get("allowed_domains", [])])

    server = data.get("server", {})
    return Config(
        sources=sources,
        host=env.get("LATTIQ_HOST") or server.get("host", "127.0.0.1"),
        port=int(env.get("LATTIQ_PORT") or server.get("port", 8080)),
        state_dir=state_dir,
        neo4j_uri=env.get("NEO4J_URI", "bolt://localhost:7687"),
        neo4j_user=env.get("NEO4J_USER", "neo4j"),
        neo4j_password=env.get("NEO4J_PASSWORD", ""),
        qdrant_url=env.get("QDRANT_URL", "http://localhost:6333"),
        token=env.get("LATTIQ_TOKEN", "").strip(),
        read_token=env.get("LATTIQ_READ_TOKEN", "").strip(),
        orgs=orgs,
        schedule_minutes=minutes,
        auth=auth,
        public_url=str(server.get("public_url", "")).rstrip("/"),
        github_token=env.get("GITHUB_TOKEN", "").strip(),
    )
