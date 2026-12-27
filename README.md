# Lattiq

Index your code and let AI agents ask about it over MCP: where something is handled, who calls it, and what a change reaches.

[![CI](https://github.com/garimatanejaa/lattiq/actions/workflows/ci.yml/badge.svg)](https://github.com/garimatanejaa/lattiq/actions/workflows/ci.yml)

**[Watch the tutorial](https://youtu.be/-LdkQ5naVUQ)** • **[User guide](docs/user-guide.md)** • [About](#overview) • [Features](#key-features) • [Tech Stack](#tech-stack) • [Architecture](#architecture) • [Getting Started](#getting-started) • [LLD](#low-level-design)

## Overview

Point Lattiq at your projects, in local folders or on GitHub. It parses the code into a graph of functions, files, endpoints and tables, and embeds it for search by meaning. Your agent (Claude Code, Codex or any MCP client) then asks questions instead of reading file after file:

```text
Where is the refund logic?
Who calls create_order, and which HTTP endpoints reach it?
What breaks if I merge this diff?
Which code writes to the bookings table?
Which file draws this screen?           (with a screenshot)
```

Lattiq never runs your code. It links calls by reading them, and says how sure it is: `exact`, `likely` or `unknown`.

### Why "Lattiq"

The name comes from *lattice*: a web of points joined by links. That is what the tool builds from
your code. Functions, files, endpoints and tables are the points; calls and dependencies are the
links. Follow the links and you can answer what uses what, and what breaks if you change it.

It is also short, easy to type as a command, and no PyPI or npm package had the name when it was
picked (December 2026). That is not a trademark check.

## Key Features

### Ask

- **Search by meaning:** functions, comments, Markdown and package files.
- **Follow calls:** callers, callees and the path between two functions, with file and line.
- **HTTP endpoints:** which routes reach a function, across your projects.
- **Tables:** read from `.sql` migrations, with the code that reads or writes each one.
- **Screenshot to file:** your agent reads the words on a screen, and `find_screen` finds what draws it.

### Review

- **Change impact:** give it a diff and see the affected callers and endpoints.
- **Risk score:** 0 to 100 for a function, with reasons.
- **Architecture:** most depended-on code, circular calls, and a summary of each project.
- **Security scan:** pattern checks. Confirm each finding; it is not a full scanner.
- **Team notes:** pin what you learned to the code.

### Run for a team

- **GitHub organisations:** list repositories and index them again on a schedule.
- **Login:** any OpenID Connect provider.
- **Read-only token:** for tools that should ask but never change anything.
- **No half-built index:** a new one is built beside the old, checked, then switched in.

### Supported code

| | |
| --- | --- |
| Languages | Python, JavaScript, TypeScript, Java, Go, Dart |
| Endpoints | FastAPI, Express, Spring, Gin |
| Package files | `package.json`, `pyproject.toml`, `requirements*.txt`, `pom.xml`, Gradle, `go.mod`, `pubspec.yaml` |
| Tables | `.sql` migrations; access from SQL strings, JPA / Spring Data and SQLAlchemy |

## Tech Stack

- **Language:** Python 3.11+
- **Parsing:** tree-sitter
- **Graph:** Neo4j
- **Vectors:** Qdrant
- **Embeddings:** `fastembed` with `BAAI/bge-small-en-v1.5`, inside the image. No code is sent to an AI service to build the index.
- **Server:** MCP over HTTP
- **Tooling:** pytest, Docker Compose, GitHub Actions

## Architecture

```mermaid
flowchart LR
    A[AI agent] <-->|MCP| S[server]
    S --> N[("Neo4j<br/>code graph")]
    S --> Q[("Qdrant<br/>vectors")]
    S -->|"queue a re-index"| J[("job queue")]
    J --> W[worker]
    W -->|read| R["Folders / GitHub"]
    W --> N
    W --> Q
```

The server only reads the index. The worker builds it, one run at a time.

### Indexing one project

```mermaid
flowchart LR
    A[Find files] --> B[Parse] --> C[Link calls] --> D[Write a new snapshot] --> E{"Counts match?"}
    E -->|yes| F[Switch to it] --> G[Delete the old one]
    E -->|no| H[Drop it, keep the old one]
```

### How a call is linked

The first match wins.

```mermaid
flowchart TD
    A[A call] --> B{"Defined in the same file?"}
    B -->|yes| X[exact]
    B -->|no| C{"Resolved through an import?"}
    C -->|yes| X
    C -->|no| D{"Only one function with that name?"}
    D -->|yes| Y[likely]
    D -->|no| Z["unknown, name kept"]
```

## Project Structure

```text
src/lattiq/
├── cli.py, config.py, model.py   # commands, lattiq.toml, the data types
├── sources/      # local folders and GitHub
├── parsers/      # one per language, plus comments, manifests, SQL and URLs
├── schema/       # tables from migrations, and the code that uses them
├── index/        # the indexing run, call linking, embeddings
├── store/        # Neo4j, Qdrant and saved files
├── query/        # search, graph, impact, tables, screens, dependencies
├── scan/         # security patterns
├── server/       # MCP tools, login, prompts, status pages
├── jobs.py, worker.py            # the re-index queue
└── notes.py, bench.py            # team notes, quality check
bench/            # a small project and the questions it must answer
docs/             # user guide and design
tests/
```

## Getting Started

New here? **[Watch the video tutorial](https://youtu.be/-LdkQ5naVUQ)** (3.5 minutes), or start with the **[user guide](docs/user-guide.md)**: setup, what to ask, and how tools connect with a read-only token.

### Prerequisites

- Docker with Compose, and git
- Python 3.11 or newer (`python3 --version`; the Python that ships with macOS is older)

The first build downloads about 1 GB and takes a few minutes.

### Run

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

### Connect your agent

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

### Test

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```

Set `LATTIQ_TEST_NEO4J_URI` and `LATTIQ_TEST_NEO4J_PASSWORD` to also run the graph store tests against a real, throwaway Neo4j. CI does, on Python 3.11 and 3.13.

Quality check: set `LATTIQ_CODE_DIR` to `bench/fixture`, name the source `fixture`, index it, then
`docker compose run --rm -v ./bench:/bench:ro server bench /bench/questions.toml`.

## Low Level Design

| Idea | Where |
| --- | --- |
| Snapshot, then switch | `index/pipeline.py` writes a new snapshot, checks its counts and only then points readers at it |
| One run at a time | a lock file in `index/pipeline.py`; a SQLite queue in `jobs.py`, so no message broker |
| Honest links | `index/linker.py` marks each call `exact`, `likely` or `unknown` |
| Allowlist | with the read token, only tools marked read-only are listed or run; an unmarked tool is refused (`server/mcp.py`) |
| Never writes while answering | the server queues a job for `reindex`; the worker does the work |
| No silent fallback | an embedding model that cannot load is an error (`index/embed.py`) |
| One parser per language | every parser returns the same types (`model.py`) |

More in [docs/HLD.md](docs/HLD.md) and [docs/LLD.md](docs/LLD.md).

### Tools

| Group | Tools |
| --- | --- |
| Find and read | `list_sources`, `find_code`, `read_code`, `explain_symbol`, `find_screen` |
| Follow | `who_calls`, `calls_from`, `find_path`, `list_endpoints`, `dependencies` |
| Tables | `list_tables`, `describe_table` |
| Review | `change_impact`, `risk_score`, `hotspots`, `cycles`, `summarize`, `security_scan` |
| Keep current | `changed_files`, `reindex`, `job_status` |
| Notes | `add_note`, `list_notes`, `delete_note` |

`read_code` takes `indexed=true` to read a file as it was when indexed, so line numbers match. `reindex` needs the `worker` service (started by `docker compose up`).

A client that sends `LATTIQ_READ_TOKEN` instead of `LATTIQ_TOKEN` cannot use `reindex`, `add_note`
or `delete_note`. An `.env` made before this existed needs the line added by hand.

Prompts: `review_change`, `trace_endpoint`, `map_dependencies`, `summarize_source`.

Status: `/healthz` (process up), `/readyz` (databases reachable), `/status` (per source; needs the token).

### GitHub, schedule and login (optional)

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
- Notes are stored in the state volume, so `docker compose down -v` deletes them. With the shared
  token everyone counts as the same author; use login to tell people apart.

## License

MIT, see `LICENSE`.
