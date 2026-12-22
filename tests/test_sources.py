import pytest

from conftest import write
from starchart.config import ConfigError, SourceConfig, load_config
from starchart.sources.local import LocalSource


def make(root, **kwargs):
    return LocalSource(SourceConfig(name="app", path=root, **kwargs))


def test_only_supported_files(repo):
    write(repo, {"a.py": "x=1", "node_modules/d/i.js": "", "notes.txt": "", ".env.js": "",
                 "gen/out.py": "", "lib.min.js": ""})
    assert [f.path for f in make(repo, exclude=["gen/**"]).files()] == ["a.py"]


@pytest.mark.parametrize("path", ["../secret.py", "/etc/passwd", ".env", "link.py", "sub/../a.py"])
def test_read_refuses(repo, path):
    write(repo, {"a.py": "x=1", ".env": "KEY=1", "sub/b.py": ""})
    write(repo.parent, {"secret.py": "s=1"})
    (repo / "link.py").symlink_to(repo.parent / "secret.py")
    with pytest.raises(ValueError):
        make(repo).read(path, 1, 5)


def test_read_lines(repo):
    write(repo, {"a.py": "1\n2\n3\n"})
    assert make(repo).read("a.py", 2, 3) == "2\n3"


def test_missing_folder(repo):
    with pytest.raises(ConfigError):
        list(make(repo / "nope").files())


def test_config(tmp_path, monkeypatch):
    monkeypatch.delenv("STARCHART_HOST", raising=False)
    path = tmp_path / "c.toml"
    path.write_text('[[sources]]\nname="a"\npath="code"\n')
    config = load_config(path)
    assert config.host == "127.0.0.1" and config.sources[0].path == (tmp_path / "code").resolve()
    path.write_text('[[sources]]\nname="a/b"\npath="."\n')
    with pytest.raises(ConfigError):
        load_config(path)
