"""All sources: those in the config file plus those found in the configured GitHub owners."""
from __future__ import annotations

import json
from collections.abc import Mapping

from starchart.config import BRANCH, NAME, REPO, Config, SourceConfig
from starchart.sources.github import GitHubSource, discover
from starchart.sources.local import LocalSource


class SourceMap(Mapping):
    """Re-reads the discovered list when the worker rewrites it, so the server stays current."""

    def __init__(self, config: Config):
        self.config = config
        self.file = config.state_dir / "discovered.json"
        self._stamp = None
        self._cache: dict = {}

    def _build(self, item: SourceConfig):
        if item.type == "github":
            return GitHubSource(item, self.config.github_token)
        return LocalSource(item)

    def _discovered(self) -> list[dict]:
        if not self.config.orgs or not self.file.is_file():
            return []
        return [r for r in json.loads(self.file.read_text())
                if NAME.fullmatch(r["name"]) and REPO.fullmatch(r["repo"])
                and (not r["branch"] or BRANCH.fullmatch(r["branch"]))]

    def _all(self) -> dict:
        stamp = self.file.stat().st_mtime_ns if self.file.is_file() else 0
        if stamp != self._stamp:
            found = {s.name: self._build(s) for s in self.config.sources}
            for item in self._discovered():
                if item["name"] not in found:
                    path = self.config.state_dir / "checkouts" / item["name"]
                    found[item["name"]] = self._build(SourceConfig(
                        item["name"], path, type="github", repo=item["repo"], branch=item["branch"]))
            self._cache, self._stamp = found, stamp
        return self._cache

    def save_discovered(self, items: list[dict]) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.file.with_suffix(".tmp")
        temporary.write_text(json.dumps(items))
        temporary.replace(self.file)
        self._stamp = None

    def refresh_discovered(self) -> list[str]:
        """Ask GitHub again. Returns names that were there before and are now gone."""
        if not self.config.orgs:
            return []
        before = {r["name"] for r in self._discovered()}
        items = discover(self.config.orgs, self.config.github_token)
        if before and not items:
            raise RuntimeError("GitHub listed no repositories; keeping the previous list")
        self.save_discovered(items)
        return sorted(before - set(self))

    def __getitem__(self, name):
        return self._all()[name]

    def __iter__(self):
        return iter(self._all())

    def __len__(self):
        return len(self._all())
