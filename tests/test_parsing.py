import hashlib

import pytest

from lattiq import parsers
from lattiq.index.linker import link
from lattiq.model import SourceFile

SUFFIX = {"py": "python", "js": "javascript", "ts": "typescript", "tsx": "tsx"}


def build(files):
    results = [
        parsers.parse(SourceFile("app", path, SUFFIX[path.rsplit(".", 1)[1]], text,
                                 hashlib.sha1(text.encode()).hexdigest()))
        for path, text in files.items()
    ]
    linked = link(results)
    names = {s.id: f"{s.path}:{s.qualname}" for s in linked.symbols}
    calls = {(names[c.caller_id], names[c.callee_id], c.certainty) for c in linked.calls}
    endpoints = {(e.method, e.path, names.get(e.handler_id)) for e in linked.endpoints}
    return linked, calls, endpoints


def test_python_same_file_import_and_self():
    _, calls, _ = build({
        "pkg/a.py": "from .b import helper\nimport pkg.c as c\n"
                    "class S:\n    def run(self):\n        self.step()\n        helper()\n        c.go()\n"
                    "    def step(self):\n        pass\n",
        "pkg/b.py": "def helper():\n    pass\n",
        "pkg/c.py": "def go():\n    pass\n",
    })
    assert calls == {
        ("pkg/a.py:S.run", "pkg/a.py:S.step", "exact"),
        ("pkg/a.py:S.run", "pkg/b.py:helper", "exact"),
        ("pkg/a.py:S.run", "pkg/c.py:go", "exact"),
    }


def test_unique_name_is_likely_and_duplicate_is_unknown():
    linked, calls, _ = build({
        "a.py": "def run(x):\n    x.only()\n    x.twice()\n",
        "b.py": "def only():\n    pass\ndef twice():\n    pass\n",
        "c.py": "def twice():\n    pass\n",
    })
    assert calls == {("a.py:run", "b.py:only", "likely")}
    assert next(s for s in linked.symbols if s.name == "run").unresolved == ["x.twice"]


def test_fastapi_nested_prefixes():
    _, _, endpoints = build({
        "api/users.py": "from fastapi import APIRouter\nrouter = APIRouter(prefix='/users')\n"
                        "@router.get('/{id}')\ndef get_user(id):\n    pass\n",
        "main.py": "from fastapi import FastAPI\nfrom api import users\napp = FastAPI()\n"
                   "app.include_router(users.router, prefix='/v1')\n",
    })
    assert endpoints == {("GET", "/v1/users/{id}", "api/users.py:get_user")}


def test_express_mount_and_handlers():
    _, _, endpoints = build({
        "src/orders.ts": "import express from 'express'\nimport { create } from './service'\n"
                         "const router = express.Router()\nrouter.post('/', create)\n"
                         "router.get('/:id', async (req, res) => {})\nexport default router\n",
        "src/service.ts": "export function create() {}\n",
        "src/app.ts": "import express from 'express'\nimport orders from './orders'\n"
                      "const app = express()\napp.use('/api/orders', orders)\n",
    })
    assert endpoints == {
        ("POST", "/api/orders", "src/service.ts:create"),
        ("GET", "/api/orders/:id", "src/orders.ts:GET /:id"),
    }


def test_client_calls_are_not_endpoints():
    _, _, endpoints = build({"c.js": "import axios from 'axios'\nfunction f(){ axios.get('/x', {}) }\n"})
    assert endpoints == set()


def test_arrow_require_and_jsx():
    _, calls, _ = build({
        "a.tsx": "const { load } = require('./b')\nimport Card from './card'\n"
                 "export const Screen = () => { load(); return <Card /> }\n",
        "b.js": "function load() {}\nmodule.exports = { load }\n",
        "card.tsx": "export default function Card() { return null }\n",
    })
    assert calls == {("a.tsx:Screen", "b.js:load", "exact"), ("a.tsx:Screen", "card.tsx:Card", "exact")}


def test_syntax_error_is_reported_not_fatal():
    result = parsers.parse(SourceFile("app", "bad.py", "python", "def ok():\n    pass\ndef (:\n", "h"))
    assert result.error and any(s.name == "ok" for s in result.symbols)


def test_calls_outside_named_functions_belong_to_the_module():
    linked, calls, _ = build({
        "cli.ts": "import { openPr } from './p'\nprogram.command('pr').action(() => openPr())\n",
        "p.ts": "export function openPr() {}\n",
        "run.py": "def main():\n    pass\nif __name__ == '__main__':\n    main()\n",
    })
    assert calls == {("cli.ts:<module>", "p.ts:openPr", "exact"), ("run.py:<module>", "run.py:main", "exact")}
    assert [s.path for s in linked.symbols if s.kind == "module"] == ["cli.ts", "run.py"]


def test_likely_never_matches_what_cannot_be_called():
    _, calls, _ = build({
        "a.ts": "import { z } from 'zod'\nimport { readFileSync } from 'node:fs'\n"
                "export function load() { JSON.parse('1'); z.object(); readFileSync('x'); helper(); open() }\n",
        "b.ts": "export function newer() { const helper = () => 1; return helper() }\n"
                "export function parse() {}\nexport function object() {}\nexport function readFileSync() {}\n"
                "export class File { open() {} }\n",
    })
    assert {c for c in calls if c[0] == "a.ts:load"} == set()


def test_unresolved_internal_import_still_matches_by_name():
    _, calls, _ = build({
        "backend/app/pay.py": "def charge():\n    pass\n",
        "backend/main.py": "from app.pay import charge\ndef run():\n    charge()\n",
        "w/x.ts": "import { total } from '@/lib/sum'\nexport function f() { total() }\n",
        "w/lib/sum.ts": "export function total() {}\n",
    })
    assert {(c[0], c[1]) for c in calls} == {
        ("backend/main.py:run", "backend/app/pay.py:charge"), ("w/x.ts:f", "w/lib/sum.ts:total")}


def test_call_on_imported_object_is_not_an_unrelated_function():
    _, calls, _ = build({
        "log.ts": "export const log = { stage: (n) => n }\n",
        "p.ts": "export function stage() {}\n",
        "a.ts": "import { log } from './log'\nimport { repo } from './r'\n"
                "export function run() { log.stage('x'); repo.save() }\n",
        "r.ts": "export const repo = make()\n",
        "s.ts": "export class Store { save() {} }\n",
    })
    assert {(c[0], c[1], c[2]) for c in calls if c[0] == "a.ts:run"} == {("a.ts:run", "s.ts:Store.save", "likely")}


@pytest.mark.parametrize("call", ["items.append(1)", "name.lower()", "' x '.lower()", "name.strip().lower()",
                                  "build()[0].extend([2])", "{}.update(a=1)"])
def test_unknown_receivers_are_not_guessed_as_builtins_or_functions(call):
    _, calls, _ = build({
        "lib.py": "class Bag:\n    def append(self, x): pass\n    def extend(self, x): pass\n"
                  "    def update(self, **k): pass\n\ndef lower(s): pass\n",
        "app.py": f"def run(items, name, build):\n    {call}\n",
    })
    assert calls == set()


def test_builtin_method_names_still_link_when_the_receiver_is_known():
    _, calls, _ = build({
        "lib.py": "class Bag:\n    def append(self, x): pass\n    def fill(self):\n        self.append(1)\n"
                  "\ndef lower(s): pass\n",
        "app.py": "from lib import lower\nimport lib\n\ndef run():\n    lower('a')\n    lib.lower('b')\n",
    })
    assert calls == {("lib.py:Bag.fill", "lib.py:Bag.append", "exact"), ("app.py:run", "lib.py:lower", "exact")}
