# Starchart

Index your code and let AI agents query it over MCP: search by meaning, find callers,
see which HTTP endpoints a change reaches.

Languages: Python, JavaScript, TypeScript, Java, Go, Dart. Endpoints: FastAPI, Express,
Spring, Gin. Package files: package.json, pyproject.toml, requirements, pom.xml, Gradle,
go.mod, pubspec.yaml.
Tables: `.sql` migrations; access from SQL strings, JPA / Spring Data and SQLAlchemy.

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

`list_sources`, `find_code`, `read_code`, `who_calls`, `calls_from`, `find_path`, `explain_symbol`, `list_endpoints`, `hotspots`, `cycles`, `summarize`, `change_impact`, `risk_score`, `changed_files`, `reindex`, `job_status`, `dependencies`, `list_tables`, `describe_table`.
`reindex` needs the `worker` service (started by `docker compose up`).

Prompts: `review_change`, `trace_endpoint`, `map_dependencies`, `summarize_source`.

Status: `/healthz` (process up), `/readyz` (databases reachable), `/status` (per source; needs the token).

Quality check: set `STARCHART_CODE_DIR` to `bench/fixture`, name the source `fixture`, index it, then
`docker compose run --rm -v ./bench:/bench:ro server bench /bench/questions.toml`.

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
- Schema comes from `.sql` files only (not Alembic, Django or Prisma migrations). SQL built from
  pieces, and GORM or JavaScript ORM calls, are not traced.
- In Java, Go and Dart a call on a variable is linked through its declared type. Where the
  type is inferred (`var x = make()`), the link is a `likely` guess or missing.
- Links between sources (`dependencies`) come from HTTP calls with a literal path, matched on
  method and path, and from package names in manifests. `find_path` stays within one source.
