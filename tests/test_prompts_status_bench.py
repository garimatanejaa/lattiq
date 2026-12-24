import json
from types import SimpleNamespace

import anyio
import pytest
from starlette.testclient import TestClient

from conftest import write
from lattiq import bench
from lattiq.jobs import JobQueue
from lattiq.server.mcp import build_app, build_mcp

APP = "def save():\n    pass\ndef create():\n    save()\n"
TOKEN = "t" * 32


@pytest.fixture
def runtime(repo, stack, tmp_path):
    pipeline, graph, vectors, embedder = stack
    write(repo, {"a.py": APP})
    pipeline.run("app")
    config = SimpleNamespace(host="0.0.0.0", port=8080, token=TOKEN, state_dir=tmp_path / "state",
                             auth=None, public_url="", read_token="")
    return SimpleNamespace(config=config, graph=graph, vectors=vectors, embedder=embedder,
                           sources=pipeline.sources, jobs=JobQueue(config.state_dir))


def test_four_prompts_name_real_tools(runtime):
    async def collect():
        mcp = build_mcp(runtime)
        prompts = {p.name for p in await mcp.list_prompts()}
        tools = {t.name for t in await mcp.list_tools()}
        texts = {}
        for name, args in (("review_change", {}), ("trace_endpoint", {"endpoint": "POST /orders"}),
                           ("map_dependencies", {"symbol": "save"}), ("summarize_source", {"source": "app"})):
            texts[name] = (await mcp.get_prompt(name, args)).messages[0].content.text
        return prompts, tools, texts

    prompts, tools, texts = anyio.run(collect)
    assert prompts == set(texts)
    assert "change_impact" in texts["review_change"] and "POST /orders" in texts["trace_endpoint"]
    for text in texts.values():
        assert any(tool in text for tool in tools)


def test_readyz_open_and_status_needs_token(runtime):
    runtime.jobs.add("app")
    runtime.jobs.finish(runtime.jobs.claim()["id"], error="boom")
    with TestClient(build_app(runtime)) as client:
        assert client.get("/readyz").json() == {"ready": True, "neo4j": True, "qdrant": True}
        assert client.get("/status").status_code == 401
        body = client.get("/status", headers={"Authorization": f"Bearer {TOKEN}"}).json()
    app = body["sources"][0]
    assert app["indexed"] and app["symbols"] == 2 and app["last_job"]["error"] == "boom"
    assert body["worker_running"] is False


def test_readyz_503_without_leaking_the_error(runtime):
    def broken():
        raise RuntimeError("password=hunter2 at bolt://db")

    runtime.graph.sources = broken
    with TestClient(build_app(runtime)) as client:
        response = client.get("/readyz")
    assert response.status_code == 503 and response.json()["neo4j"] is False
    assert "hunter2" not in response.text


def questions(tmp_path, text):
    path = tmp_path / "q.toml"
    path.write_text(text)
    return path


def test_bench_scores_hits_and_misses(runtime, tmp_path):
    path = questions(tmp_path, '''
[[questions]]
source = "app"
tool = "who_calls"
query = "save"
expect = ["create"]

[[questions]]
source = "app"
tool = "calls_from"
query = "create"
expect = ["nothing_like_this"]
''')
    report = bench.run(runtime, path)
    assert (report["found"], report["total"], report["passed"]) == (1, 2, False)
    assert report["results"][1]["missing"] == ["nothing_like_this"]
    assert report["results"][0]["bytes"] == len(json.dumps(report["results"][0]["answer"]))


def test_bench_find_code_matches_path(runtime, tmp_path):
    path = questions(tmp_path, '[[questions]]\nsource="app"\ntool="find_code"\nquery="save"\nexpect=["a.py"]\n')
    assert bench.run(runtime, path)["passed"] is True


@pytest.mark.parametrize("text", [
    "", '[[questions]]\nsource="app"\ntool="reindex"\nquery="x"\nexpect=["a"]\n',
    '[[questions]]\nsource="app"\ntool="find_code"\nquery="x"\nexpect=[]\n'])
def test_bench_rejects_bad_files(runtime, tmp_path, text):
    with pytest.raises(ValueError):
        bench.run(runtime, questions(tmp_path, text))


def test_bench_find_code_only_counts_top_results(runtime, repo, tmp_path, stack):
    write(repo, {f"f{i}.py": f"def f{i}():\n    pass\n" for i in range(12)})
    stack[0].run("app")
    path = questions(tmp_path, '[[questions]]\nsource="app"\ntool="find_code"\nquery="x"\nexpect=["a.py"]\n')
    assert len(bench.run(runtime, path)["results"][0]["answer"]) == bench.TOP == 3
