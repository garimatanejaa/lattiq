"""GitHub repositories as sources.

The token is only ever sent to github.com and api.github.com. Repository addresses are built
from a checked "owner/name"; nothing from a request or a repository can change the host."""
from __future__ import annotations

import base64
import fnmatch
import os
import re
import shutil
import subprocess

import httpx

from starchart.config import NAME, REPO, OrgConfig, SourceConfig
from starchart.sources.local import LocalSource

API = "https://api.github.com"
MAX_REPOS = 200
TIMEOUT = 600


def git_env(token: str, protocols: str = "https") -> dict[str, str]:
    """A clean git setup: no user or system config, no prompts, header scoped to github.com."""
    settings = {
        "protocol.allow": "never",
        **{f"protocol.{p}.allow": "always" for p in protocols.split(",")},
        "http.followRedirects": "false",
        "core.symlinks": "false",
        "core.hooksPath": os.devnull,
        "credential.helper": "",
    }
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        settings["http.https://github.com/.extraheader"] = f"Authorization: Basic {basic}"
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "GITHUB_TOKEN"}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
               GIT_LFS_SKIP_SMUDGE="1", GIT_CONFIG_COUNT=str(len(settings)))
    for number, (key, value) in enumerate(settings.items()):
        env[f"GIT_CONFIG_KEY_{number}"], env[f"GIT_CONFIG_VALUE_{number}"] = key, value
    return env


class GitHubSource(LocalSource):
    def __init__(self, config: SourceConfig, token: str, url: str = "", protocols: str = "https"):
        super().__init__(config)
        self.repo, self.branch, self.token = config.repo, config.branch, token
        self.url = url or f"https://github.com/{config.repo}.git"  # `url` is for tests
        self.protocols = protocols

    def _git(self, *args: str, cwd=None) -> None:
        env = git_env(self.token, self.protocols)
        done = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=TIMEOUT)
        if done.returncode:
            message = done.stderr.strip()[-500:]
            if self.token:
                message = message.replace(self.token, "***")
            raise RuntimeError(f"git {args[0]} failed for {self.repo}: {message}")

    def sync(self) -> None:
        """Make the local copy match the branch."""
        if (self.root / ".git").is_dir():
            self._git("fetch", "--depth=1", "--no-tags", "--", self.url, self.branch or "HEAD", cwd=self.root)
            self._git("reset", "--hard", "--quiet", "FETCH_HEAD", cwd=self.root)
            self._git("clean", "-ffdxq", cwd=self.root)
            return
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.parent.mkdir(parents=True, exist_ok=True)
        branch = ["--branch", self.branch] if self.branch else []
        try:
            self._git("clone", "--depth=1", "--no-tags", "--single-branch", *branch,
                      "--", self.url, str(self.root))
        except BaseException:
            shutil.rmtree(self.root, ignore_errors=True)
            raise


def _pages(client: httpx.Client, path: str, headers: dict):
    """Repositories from a listing, or None when the path does not exist."""
    for page in range(1, MAX_REPOS // 100 + 2):
        response = client.get(f"{API}{path}", params={"per_page": 100, "page": page}, headers=headers)
        if response.status_code == 404 and page == 1:
            return None
        if response.status_code != 200:
            raise RuntimeError(f"GitHub answered {response.status_code} for {path}")
        items = response.json()
        yield from items
        if not items:
            return


def discover(orgs: list[OrgConfig], token: str, client: httpx.Client | None = None) -> list[dict]:
    """Repositories of the configured owners: [{name, repo, branch}]."""
    client = client or httpx.Client(timeout=30, follow_redirects=False)
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    found: dict[str, dict] = {}
    for org in orgs:
        path = f"/orgs/{org.owner}/repos"
        probe = client.get(f"{API}{path}", params={"per_page": 1, "page": 1}, headers=headers)
        if probe.status_code == 404:  # a person, not an organisation
            path = f"/users/{org.owner}/repos"
        for item in _pages(client, path, headers):
            name, repo = item["name"], item["full_name"]
            wanted = (
                (org.forks or not item["fork"]) and (org.archived or not item["archived"])
                and any(fnmatch.fnmatch(name, p) for p in org.include)
                and not any(fnmatch.fnmatch(name, p) for p in org.exclude)
                and NAME.fullmatch(name) and REPO.fullmatch(repo)
            )
            if wanted:
                found.setdefault(name, {"name": name, "repo": repo, "branch": item["default_branch"]})
    if len(found) > MAX_REPOS:
        raise RuntimeError(f"more than {MAX_REPOS} repositories match; narrow include/exclude")
    return list(found.values())
