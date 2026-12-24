import json
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from conftest import write
from lattiq.config import Config, ConfigError
from lattiq.server.mcp import build_app, build_mcp
from lattiq.store.files import FileStore

FULL, READ = "f" * 32, "r" * 32
WRITES = {"reindex", "add_note", "delete_note"}


class Notes:
    def __init__(self):
        self.added = []

    def add(self, *args):
        self.added.append(args)
        return {"id": "1"}


@pytest.fixture
def runtime(repo, stack, tmp_path):
    pipeline, graph, _, _ = stack
    write(repo, {"a.py": "def one():\n    pass\n"})
    pipeline.run("app")
    sources = pipeline.sources
    return SimpleNamespace(config=Config(sources=[], host="0.0.0.0", token=FULL, read_token=READ),
                           sources=sources, source=sources.__getitem__, graph=graph, notes=Notes(),
                           saved=FileStore(tmp_path / "state"))


def rpc(client, token, method, **params):
    response = client.post("/mcp", headers={"Authorization": f"Bearer {token}",
                                            "Accept": "application/json, text/event-stream"},
                           json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    assert response.status_code == 200
    return json.loads(response.text.split("data: ", 1)[1])["result"]


def test_read_token_lists_and_runs_read_tools_only(runtime):
    note = {"name": "add_note", "arguments": {"source": "app", "text": "hi"}}
    with TestClient(build_app(runtime)) as client:
        everything = {t["name"] for t in rpc(client, FULL, "tools/list")["tools"]}
        assert {t["name"] for t in rpc(client, READ, "tools/list")["tools"]} == everything - WRITES
        code = rpc(client, READ, "tools/call", name="read_code", arguments={"source": "app", "path": "a.py"})
        assert "def one" in code["content"][0]["text"]
        for name in WRITES:
            refused = rpc(client, READ, "tools/call", name=name, arguments=note["arguments"])
            assert refused["isError"] and "read token" in refused["content"][0]["text"]
        assert runtime.notes.added == []
        assert not rpc(client, FULL, "tools/call", **note).get("isError")  # not stuck from the last request
        assert runtime.notes.added[0][3] == "shared-token"


@pytest.mark.anyio
async def test_every_tool_is_marked_on_purpose(runtime):
    unmarked = {t.name for t in await build_mcp(runtime).list_tools() if not t.annotations}
    assert unmarked == WRITES


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.parametrize("tokens", [{"token": FULL, "read_token": "short"}, {"token": FULL, "read_token": FULL},
                                    {"read_token": READ}])
def test_bad_read_token_settings(tokens):
    with pytest.raises(ConfigError):
        build_app(SimpleNamespace(config=Config(sources=[], **tokens), sources={}))


def test_reads_the_indexed_version_after_the_file_changes(runtime, repo):
    write(repo, {"a.py": "# new line\ndef one():\n    pass\n"})
    call = lambda **extra: {"name": "read_code", "arguments": {"source": "app", "path": "a.py", "end": 1, **extra}}
    with TestClient(build_app(runtime)) as client:
        text = lambda **extra: rpc(client, READ, "tools/call", **call(**extra))["content"][0]["text"]
        assert text() == "# new line" and text(indexed=True) == "def one():"
        assert "not in the index" in text(indexed=True, path="../../etc/passwd")
