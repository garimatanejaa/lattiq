# Starchart

Index your code and let AI agents query it over MCP: search by meaning, find callers,
see which HTTP endpoints a change reaches. Python, JavaScript and TypeScript.

## Run

```bash
PYTHONPATH=src python3 -m starchart.cli init   # writes starchart.toml and .env
# edit .env (STARCHART_CODE_DIR) and starchart.toml (sources, under /code)
docker compose up -d --build
docker compose run --rm server index
```

## Connect Claude Code

```bash
claude mcp add --transport http starchart http://127.0.0.1:8080/mcp \
  --header "Authorization: Bearer <STARCHART_TOKEN from .env>"
```

## Tools

`list_sources`, `find_code`, `read_code`, `who_calls`, `calls_from`, `find_path`, `explain_symbol`, `list_endpoints`, `hotspots`, `cycles`, `summarize`

## Tests

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```

Set `STARCHART_TEST_NEO4J_URI` and `STARCHART_TEST_NEO4J_PASSWORD` to also run the
graph store tests against a real, throwaway Neo4j.

Design: `docs/HLD.md`, `docs/LLD.md`.

## Limits

- Call linking is static. `likely` means matched by name only.
- Routes built from variables are not recorded.
- Calls outside any named function are reported as coming from `<module>` of that file.
- Markdown is split by `#` headings and searchable (`find_code` with `kind="doc"`).
- Comments above a function are searched with it. `package.json`, `pyproject.toml` and
  `requirements*.txt` are searchable with `kind="package"`. Other files are not indexed.
- One snapshot per source; no calls across sources yet.
