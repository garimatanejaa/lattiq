import subprocess

import httpx
import pytest

from conftest import write
from lattiq.config import ConfigError, SourceConfig, load_config
from lattiq.sources.github import GitHubSource, discover, git_env
from lattiq.sources.registry import SourceMap

TOKEN = "ghp_" + "x" * 36


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True, capture_output=True)


def urlmatch(env, url):
    # outside any repository: a checkout's own config (CI puts a header there) must not count
    return subprocess.run(["git", "config", "--get-urlmatch", "http.extraheader", url],
                          env=env, cwd="/", capture_output=True, text=True).stdout.strip()


def test_token_header_reaches_github_only():
    env = git_env(TOKEN)
    assert urlmatch(env, "https://github.com/a/b.git").startswith("Authorization: Basic ")
    for other in ("https://evil.example/a.git", "https://github.com.evil.example/a", "http://github.com/a/b"):
        assert urlmatch(env, other) == ""
    assert TOKEN not in " ".join(v for k, v in env.items() if k != "GITHUB_TOKEN")
    assert "GITHUB_TOKEN" not in env and urlmatch(git_env(""), "https://github.com/a/b.git") == ""


def config(tmp_path, text):
    path = tmp_path / "lattiq.toml"
    path.write_text(text)
    return load_config(path)


def test_config(tmp_path):
    loaded = config(tmp_path, '[[sources]]\nname="api"\ntype="github"\nrepo="acme/api"\nbranch="main"\n'
                              '[[github_orgs]]\nowner="acme"\nexclude=["old-*"]\n[schedule]\nevery_minutes=30\n')
    (source,) = loaded.sources
    assert (source.repo, source.branch, source.path) == ("acme/api", "main", loaded.state_dir / "checkouts" / "api")
    assert loaded.orgs[0].owner == "acme" and loaded.schedule_minutes == 30


@pytest.mark.parametrize("repo,branch", [
    ("https://evil.example/x.git", ""), ("acme/api/../..", ""), ("../api", ""), ("acme/..", ""), ("-x/y", ""),
    ("acme/api", "--upload-pack=sh"), ("acme/api", "a..b")])
def test_config_rejects_anything_but_owner_and_repo(tmp_path, repo, branch):
    with pytest.raises(ConfigError):
        config(tmp_path, f'[[sources]]\nname="a"\ntype="github"\nrepo="{repo}"\nbranch="{branch}"\n')


@pytest.mark.parametrize("name", [".", "..", "..."])
def test_config_rejects_dot_names(tmp_path, name):
    with pytest.raises(ConfigError):
        config(tmp_path, f'[[sources]]\nname="{name}"\npath="x"\n')


def test_clone_then_update(tmp_path):
    origin = tmp_path / "origin"
    origin.mkdir()
    write(origin, {"a.py": "x = 1\n", "gone.py": "y = 1\n"})
    (origin / "link.py").symlink_to("/etc/hosts")
    git(origin, "init", "-q", "-b", "main")
    git(origin, "add", "-A")
    git(origin, "commit", "-qm", "1")
    source = GitHubSource(SourceConfig("app", tmp_path / "co", type="github", repo="a/b"), token="",
                          url=origin.as_uri(), protocols="file")
    source.sync()
    assert {f.path for f in source.files()} == {"a.py", "gone.py", "link.py"}
    assert "localhost" not in source.read("link.py", 1, 5)  # a plain file holding the target path
    first = source.revision()
    write(origin, {"a.py": "x = 2\n"})
    (origin / "gone.py").unlink()
    git(origin, "commit", "-qam", "2")
    (tmp_path / "co" / "stray.py").write_text("z")
    source.sync()
    assert source.read("a.py", 1, 1) == "x = 2" and source.revision() != first
    assert {f.path for f in source.files()} == {"a.py", "link.py"}


def test_failed_clone_hides_the_token_and_leaves_nothing(tmp_path):
    source = GitHubSource(SourceConfig("app", tmp_path / "co", type="github", repo="a/b"), token=TOKEN,
                          url=(tmp_path / TOKEN).as_uri(), protocols="file")
    with pytest.raises(RuntimeError) as error:
        source.sync()
    assert TOKEN not in str(error.value) and not (tmp_path / "co").exists()


def api(pages, seen):
    def handler(request):
        seen.append(request)
        if request.url.path.startswith("/orgs/solo"):
            return httpx.Response(404)
        page = int(request.url.params["page"])
        return httpx.Response(200, json=pages[page - 1] if page <= len(pages) else [])
    return httpx.Client(transport=httpx.MockTransport(handler))


def repo(name, **extra):
    return {"name": name, "full_name": f"acme/{name}", "default_branch": "main", "archived": False, "fork": False, **extra}


def test_discover_filters_and_uses_only_the_github_api(tmp_path):
    from lattiq.config import OrgConfig

    seen = []
    pages = [[repo("api"), repo("old-web"), repo("copy", fork=True), repo("dead", archived=True)], [repo("..")]]
    found = discover([OrgConfig("acme", exclude=["old-*"])], TOKEN, api(pages, seen))
    assert [(s["name"], s["repo"]) for s in found] == [("api", "acme/api")]
    assert {r.url.host for r in seen} == {"api.github.com"}
    assert discover([OrgConfig("solo")], "", api([[repo("x")]], []))[0]["name"] == "x"


def test_source_map_adds_discovered_repos_and_config_wins(tmp_path):
    loaded = config(tmp_path, '[[sources]]\nname="api"\npath="."\n[[github_orgs]]\nowner="acme"\n')
    sources = SourceMap(loaded)
    assert list(sources) == ["api"]
    sources.save_discovered([{"name": "api", "repo": "acme/api", "branch": "main"},
                             {"name": "web", "repo": "acme/web", "branch": "main"},
                             {"name": "../x", "repo": "acme/x", "branch": "main"}])
    assert list(sources) == ["api", "web"] and sources["api"].repo == ""
    assert list(SourceMap(loaded)) == ["api", "web"]
