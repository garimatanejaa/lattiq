from conftest import write
from starchart import parsers
from starchart.model import SourceFile
from starchart.query import search

GUIDE = """---
name: guide
---
# Setup

Install it.

## Database

```bash
# not a heading
```

## Empty

# Usage
Run it.
"""


def sections(text, path="g.md"):
    return parsers.parse(SourceFile("app", path, "markdown", text, "h")).sections


def test_split_by_heading_with_breadcrumbs():
    found = sections(GUIDE)
    assert [s.title for s in found] == ["g.md", "Setup", "Setup > Database", "Usage"]
    database = found[2]
    assert "# not a heading" in database.text
    assert GUIDE.split("\n")[database.start - 1] == "## Database"


def test_docs_searchable_and_kept_out_of_call_graph(repo, stack):
    pipeline, graph, vectors, embedder = stack
    write(repo, {"a.py": "def Usage():\n    pass\n", "docs/g.md": GUIDE})
    report = pipeline.run("app")
    assert (report.files, report.symbols) == (2, 1)

    def find(**kwargs):
        return search.find_code(graph, vectors, embedder, "run", limit=20, **kwargs)

    assert {h["kind"] for h in find()} == {"code", "doc"}
    assert [h["kind"] for h in find(kind="code")] == ["code"]
    assert {h["title"] for h in find(kind="doc")} == {"docs/g.md", "Setup", "Setup > Database", "Usage"}


def test_bad_kind(stack):
    import pytest

    pipeline, graph, vectors, embedder = stack
    with pytest.raises(ValueError):
        search.find_code(graph, vectors, embedder, "x", kind="docs")
