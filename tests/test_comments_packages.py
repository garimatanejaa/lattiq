from conftest import write
from starchart import parsers
from starchart.index.linker import link
from starchart.index.pipeline import make_chunks
from starchart.model import SourceFile
from starchart.query import search


def parse(path, language, text):
    return parsers.parse(SourceFile("app", path, language, text, "h"))


def symbols(path, language, text):
    return {s.name: s for s in parse(path, language, text).symbols}


def test_python_comment_above_decorator_and_docstring():
    text = 'x = 1\n# retry because the bank is flaky\n@deco\ndef pay():\n    """Charge once."""\n'
    pay = symbols("a.py", "python", text)["pay"]
    assert pay.doc == "retry because the bank is flaky\nCharge once."
    assert (pay.start, pay.doc_start) == (4, 2)
    chunk = make_chunks([SourceFile("app", "a.py", "python", text, "h")], link([parse("a.py", "python", text)]))[0]
    assert chunk.start == 2 and "bank is flaky" in chunk.text


def test_js_block_and_line_comments():
    found = symbols("a.ts", "typescript",
                    "/**\n * Opens the PR.\n */\nexport function openPr() {}\n\n// gone\n\nfunction other() {}\n"
                    "const n = 1 // trailing\nfunction last() {}\n")
    assert found["openPr"].doc == "Opens the PR."
    assert found["other"].doc == "" and found["last"].doc == ""


def test_manifests():
    package = parse("package.json", "manifest",
                    '{"name":"k","dependencies":{"commander":"^12"},"devDependencies":{"typescript":"^5"}}')
    assert "commander ^12" in package.sections[0].text and "typescript ^5" in package.sections[0].text
    project = parse("pyproject.toml", "manifest",
                    '[project]\nname="s"\ndependencies=["mcp>=1"]\n[project.optional-dependencies]\ndev=["pytest"]\n')
    assert "mcp>=1" in project.sections[0].text and "pytest" in project.sections[0].text
    reqs = parse("requirements.txt", "manifest", "# c\n-r base.txt\nflask==3.0  # web\n")
    assert "flask==3.0" in reqs.sections[0].text and "base.txt" not in reqs.sections[0].text
    assert parse("package.json", "manifest", "{oops").error


def test_packages_searchable_and_url_passwords_masked(repo, stack):
    pipeline, graph, vectors, embedder = stack
    write(repo, {"requirements.txt": "--index-url https://bob:hunter2@pypi.local/simple\nflask==3.0\n",
                 "package.json": '{"dependencies":{"x":"git+https://ghp_secret@github.com/a/b.git"}}',
                 "package-lock.json": "{}", "data.json": "{}"})
    assert pipeline.run("app").files == 2
    hits = search.find_code(graph, vectors, embedder, "flask", kind="package", limit=10)
    assert {h["path"] for h in hits} == {"requirements.txt", "package.json"}
    source = pipeline.sources["app"]
    everything = "".join(h["text"] for h in hits) + source.read("requirements.txt", 1, 9) + source.read("package.json", 1, 9)
    assert "hunter2" not in everything and "ghp_secret" not in everything
