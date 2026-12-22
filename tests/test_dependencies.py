import pytest
from qdrant_client import QdrantClient

from conftest import write
from fakes import FakeEmbedder, MemoryGraphStore
from starchart import parsers
from starchart.config import SourceConfig
from starchart.index.pipeline import Pipeline
from starchart.model import SourceFile
from starchart.query import impact
from starchart.query.dependencies import dependencies
from starchart.sources.local import LocalSource
from starchart.store.vectors import QdrantVectorStore


def http(path, language, code):
    return [(c.method, c.path) for c in parsers.parse(SourceFile("s", path, language, code, "h")).http]


def test_python_http_calls():
    code = '''import requests
def f(self, oid, data):
    requests.get("http://orders:8000/orders/" )
    self.client.post(f"{BASE}/orders/{oid}/pay?x=1", json=data)
    data.get("/not/http")
    requests.get(url)
    requests.get("/")
'''
    assert http("a.py", "python", code) == [("GET", "/orders"), ("POST", "/orders/{}/pay")]


def test_js_http_calls_but_not_routes():
    code = '''import express from 'express'
const app = express()
app.get('/own', handler)
api.get('/also-a-route', (req, res) => {})
export function f(id) {
  fetch('/orders')
  fetch(`${BASE}/orders/${id}`, { method: 'DELETE' })
  axios.post('https://pay.internal/charges', body)
  cache.get('/not/http')
}
'''
    assert http("a.ts", "typescript", code) == [("GET", "/orders"), ("DELETE", "/orders/{}"), ("POST", "/charges")]


@pytest.fixture
def world(tmp_path):
    api, web, lib = (tmp_path / n for n in ("api", "web", "lib"))
    write(api, {
        "app.py": "from fastapi import FastAPI\napp = FastAPI()\ndef save():\n    pass\n"
                  "@app.get('/orders/{order_id}')\ndef read(order_id):\n    save()\n"
                  "@app.get('/orders/latest')\ndef latest():\n    pass\n",
        "requirements.txt": "Shared_Lib>=1.0\nflask\n",
    })
    write(web, {
        "a.ts": "export function show(id) { fetch(`/orders/${id}`); fetch('/orders/latest'); fetch('/nowhere/at-all') }\n",
        "tests/a.test.ts": "fetch('/orders/1')\n",
    })
    write(lib, {"pyproject.toml": '[project]\nname = "shared-lib"\n'})
    sources = {n: LocalSource(SourceConfig(name=n, path=p)) for n, p in (("api", api), ("web", web), ("lib", lib))}
    graph, embedder = MemoryGraphStore(), FakeEmbedder()
    pipeline = Pipeline(sources, graph, QdrantVectorStore(QdrantClient(":memory:"), embedder.dimension),
                        embedder, tmp_path / "state", grace_seconds=0)
    for name in sources:
        pipeline.run(name)
    return graph


def test_who_calls_whom(world):
    web = dependencies(world, "web")
    (link,) = web["calls"]
    assert link["source"] == "api" and link["packages"] == []
    assert sorted((h["path"], h["handler"]) for h in link["http"]) == [
        ("/orders/latest", "latest"), ("/orders/{}", "read")]  # literal route beats {id}
    assert [h["path"] for h in web["unmatched_http"]] == ["/nowhere/at-all"]
    assert web["called_by"] == []

    api = dependencies(world, "api")
    assert [(x["source"], x["packages"], x["http"]) for x in api["calls"]] == [("lib", ["shared-lib"], [])]
    assert [x["source"] for x in api["called_by"]] == ["web"]
    assert [x["source"] for x in dependencies(world, "lib")["called_by"]] == ["api"]


def test_impact_names_callers_in_other_sources(world):
    diff = "--- a/app.py\n+++ b/app.py\n@@ -4 +4 @@\n-    pass\n+    return 1\n"
    result = impact.change_impact(world, diff, "api")
    assert [(c["source"], c["symbol"], c["path"]) for c in result["external_callers"]] == [("web", "show", "a.ts")]


def test_unknown_source(world):
    with pytest.raises(ValueError):
        dependencies(world, "nope")
