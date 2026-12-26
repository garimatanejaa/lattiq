# Lattiq

Index your code and let AI agents query it over MCP: search by meaning, find callers,
see which HTTP endpoints a change reaches.

Languages: Python, JavaScript, TypeScript, Java, Go, Dart. Endpoints: FastAPI, Express,
Spring, Gin. Package files: package.json, pyproject.toml, requirements, pom.xml, Gradle,
go.mod, pubspec.yaml.
Tables: `.sql` migrations; access from SQL strings, JPA / Spring Data and SQLAlchemy.

**New here? Read the [user guide](docs/user-guide.md):** setup, what to ask, and how tools connect with a read-only token.

## Why "Lattiq"

The name comes from *lattice*: a web of points joined by links. That is what the tool builds from
your code. Functions, files, endpoints and tables are the points; calls and dependencies are the
links. Follow the links and you can answer what uses what, and what breaks if you change it.

It is also short, easy to type as a command, and no PyPI or npm package had the name when it was
picked (December 2026). That is not a trademark check.

## Run

You need Docker with Compose, git, and Python 3.11 or newer (`python3 --version`; the Python that
ships with macOS is older). The first build downloads about 1 GB and takes a few minutes.

```bash
git clone https://github.com/garimatanejaa/lattiq.git && cd lattiq
PYTHONPATH=src python3 -m lattiq.cli init   # writes lattiq.toml and .env
```

Then edit two files:

- `.env`: set `LATTIQ_CODE_DIR` to the folder that holds your code, as a full path.
- `lattiq.toml`: one `[[sources]]` block per project. `path` is where the server sees it, under
  `/code`: the folder itself is `/code`, a subfolder `api` is `/code/api`.

```bash
docker compose up -d --build
docker compose run --rm server index
curl http://127.0.0.1:8080/readyz          # {"ready": true ...} when it can answer
```

## Connect your agent

Claude Code:

```bash
claude mcp add --transport http lattiq http://127.0.0.1:8080/mcp \
  --header "Authorization: Bearer <LATTIQ_TOKEN from .env>"
```

Codex (set `LATTIQ_TOKEN` in the shell that starts it):

```bash
codex mcp add lattiq --url http://127.0.0.1:8080/mcp --bearer-token-env-var LATTIQ_TOKEN
```

Any other MCP client works with the same address and bearer token. More in the [user guide](docs/user-guide.md#connect-your-agent).

## Tools

`list_sources`, `find_code`, `read_code`, `who_calls`, `calls_from`, `find_path`, `explain_symbol`, `list_endpoints`, `hotspots`, `cycles`, `summarize`, `change_impact`, `risk_score`, `changed_files`, `reindex`, `job_status`, `dependencies`, `list_tables`, `describe_table`, `find_screen`,
`security_scan`, `add_note`, `list_notes`, `delete_note`.
`reindex` needs the `worker` service (started by `docker compose up`).

`read_code` takes `indexed=true` to read a file as it was when indexed, so line numbers match.

A client that sends `LATTIQ_READ_TOKEN` instead of `LATTIQ_TOKEN` cannot use `reindex`, `add_note`
or `delete_note`. An `.env` made before this existed needs the line added by hand.

Prompts: `review_change`, `trace_endpoint`, `map_dependencies`, `summarize_source`.

Status: `/healthz` (process up), `/readyz` (databases reachable), `/status` (per source; needs the token).

Quality check: set `LATTIQ_CODE_DIR` to `bench/fixture`, name the source `fixture`, index it, then
`docker compose run --rm -v ./bench:/bench:ro server bench /bench/questions.toml`.

## Tests

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```

Set `LATTIQ_TEST_NEO4J_URI` and `LATTIQ_TEST_NEO4J_PASSWORD` to also run the
graph store tests against a real, throwaway Neo4j.

Design: `docs/HLD.md`, `docs/LLD.md`.

## Limits

- Call linking is static. `likely` means matched by name only.
- Indexing is CPU-bound and re-embeds the whole project when anything changed. Django (about
  3,000 Python files, 45,000 functions and classes) took 35 minutes on 10 cores; queries on it took
  under 5 seconds.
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

## Screens, scan and notes

- `find_screen`: give your agent a screenshot and ask which file draws it.
- `security_scan`: pattern checks; confirm each finding. It is not a full scanner.
- Notes are stored in the state volume, so `docker compose down -v` deletes them. With the shared
  token everyone counts as the same author; use login to tell people apart.

## GitHub, schedule and login (optional)

```toml
[[sources]]
name = "api"
type = "github"
repo = "acme/api"          # branch = "main" to pin one

[[github_orgs]]
owner = "acme"             # an organisation or a user
include = ["*"]
exclude = ["old-*"]        # forks = true / archived = true to include those

[schedule]
every_minutes = 60         # list repositories again and re-index; 0 = only when asked

[auth]                     # any OpenID Connect provider
issuer = "https://login.example.com"
audience = "lattiq"
allowed_domains = ["acme.com"]

[server]
public_url = "https://code.example.com"
```

- Private repositories need `GITHUB_TOKEN` in `.env`. Use a fine-grained token with read-only
  access to contents and metadata. Only the worker receives it, and only github.com is sent it.
- With GitHub sources, index from the worker: `docker compose run --rm worker index`.
- A repository that disappears from an owner is removed from the index.
- Without `allowed_emails` or `allowed_domains`, anyone your provider signs in for this
  audience gets in.
- The port is published on localhost only. For a team, put an HTTPS proxy in front; never
  serve tokens over plain HTTP.

## License

MIT, see `LICENSE`.
