# Starchart: Low-Level Design

Status: proposed. Detail is for phase 1; later phases are outlined.

## 1. Layout

```text
starchart/
├── src/starchart/
│   ├── cli.py              commands
│   ├── config.py           load and validate starchart.toml
│   ├── model.py            File, Symbol, Call, Endpoint, Chunk
│   ├── sources/            base.py, local.py, (github.py phase 5)
│   ├── parsers/            base.py, python.py, javascript.py, routes.py
│   ├── index/              pipeline.py, linker.py, embed.py
│   ├── store/              graph.py, vectors.py
│   ├── query/              search.py, graph.py
│   └── server/             mcp.py, (auth.py phase 5)
├── tests/
├── Dockerfile
├── docker-compose.yml
└── starchart.example.toml
```

## 2. Config

```toml
[[sources]]
name = "my-app"
type = "local"
path = "/code/my-app"
exclude = ["node_modules/**", "dist/**"]

[server]
host = "127.0.0.1"
port = 8080
```

Secrets come from environment variables only, never this file. Sources are set only in config; no API adds them.

## 3. Modules

```mermaid
flowchart TB
    cli --> config
    cli --> pipeline
    cli --> mcp
    pipeline --> sources
    pipeline --> parsers
    pipeline --> linker
    pipeline --> embed
    pipeline --> graph_store
    pipeline --> vector_store
    mcp --> search
    mcp --> graph_query
    search --> embed
    search --> vector_store
    search --> graph_store
    graph_query --> graph_store
```

## 4. Interfaces

```mermaid
classDiagram
    class Source {
        +name
        +files() Iterator
        +revision() str
    }
    class Parser {
        +extensions
        +parse(file) ParseResult
    }
    class Linker {
        +link(results) list
    }
    class Embedder {
        +embed(texts) list
    }
    class GraphStore {
        +write(snapshot, data)
        +count(snapshot) dict
        +activate(source, snapshot)
        +callers(symbol, depth)
        +delete(snapshot)
    }
    class VectorStore {
        +write(snapshot, chunks)
        +count(snapshot) int
        +search(vector, snapshots, limit)
        +delete(snapshot)
    }
    class Pipeline {
        +run(source_name)
    }

    Source <|-- LocalSource
    Parser <|-- PythonParser
    Parser <|-- JavaScriptParser
    Pipeline --> Source
    Pipeline --> Parser
    Pipeline --> Linker
    Pipeline --> Embedder
    Pipeline --> GraphStore
    Pipeline --> VectorStore
```

## 5. Data model

```mermaid
erDiagram
    Source ||--o{ File : HAS
    File ||--o{ Symbol : DEFINES
    Symbol }o--o{ Symbol : CALLS
    File }o--o{ Module : IMPORTS
    Endpoint }o--|| Symbol : HANDLED_BY
```

| Node | Fields |
|---|---|
| `Source` | `name`, `active_snapshot`, `revision`, `indexed_at` |
| `File` | `path`, `language`, `hash`, `snapshot` |
| `Symbol` | `id`, `name`, `qualname`, `kind`, `path`, `start`, `end`, `snapshot` |
| `Endpoint` | `method`, `path`, `file`, `line`, `snapshot` |
| `CALLS` | `line`, `certainty`: `exact`, `likely` or `unknown` |

`Symbol.id` = hash of source, path, qualname and position among same-named definitions.

Qdrant has one collection, `chunks`, one point per symbol (long ones split). Payload: `source`, `snapshot`, `symbol_id`, `path`, `start`, `end`, `text`.

## 6. Indexing

```mermaid
stateDiagram-v2
    [*] --> Building: new snapshot id
    Building --> Checking: graph and vectors written
    Checking --> Active: counts match, pointer switched
    Building --> Dropped: error
    Checking --> Dropped: mismatch
    Active --> Old: newer snapshot active
    Old --> [*]: deleted after 60 s
    Dropped --> [*]: deleted
```

- One snapshot per source. Unchanged file hashes mean the run is skipped.
- Writes go in batches of 500.
- A file that fails to parse is reported and skipped; the run continues.
- A lock file allows one indexing run at a time. Leftover snapshots from a crash are deleted at the next start.

**Call linking, first match wins**

```mermaid
flowchart TB
    a["call"] --> b{"defined in same file?"}
    b -- yes --> x["exact"]
    b -- no --> c{"resolved through an import?"}
    c -- yes --> x
    c -- no --> d{"only one symbol with that name?"}
    d -- yes --> y["likely"]
    d -- no --> z["unknown, keep the name only"]
```

Links between sources are worked out at query time, so no index depends on another: an HTTP call
whose method and path match another source's endpoint, or a manifest naming another source's package.

## 7. MCP tools

**Phase 1**

| Tool | Input | Output |
|---|---|---|
| `list_sources` | none | name, revision, counts |
| `find_code` | `query`, `source?`, `limit=8`, `kind?` | ranked code, doc and package snippets |
| `read_code` | `source`, `path`, `start`, `end` | lines |
| `who_calls` | `symbol`, `depth=3` | callers with file, line, certainty |
| `calls_from` | `symbol`, `depth=3` | callees |
| `list_endpoints` | `source?` | method, path, handler |

`who_calls` also lists the endpoints that reach the symbol.

**Phase 2**

| Tool | Input | Output |
|---|---|---|
| `find_path` | `from_symbol`, `to_symbol` | shortest call path, max 8 steps |
| `explain_symbol` | `symbol` | signature, comments, callers, callees, endpoints |
| `hotspots` | `source` | most depended-on symbols |
| `cycles` | `source` | circular calls |
| `summarize` | `source` | languages, endpoints, dependencies, hotspots |
| `change_impact` | `diff`, `source?`, `indexed=before` | affected callers and endpoints |
| `risk_score` | `symbol` | 0-100 with reasons |
| `dependencies` | `source` | sources it calls and is called by |
| `changed_files` | `source` | files changed since last index |
| `reindex` | `source` | job id; only configured sources |
| `job_status` | `job_id` | queued, running, done or failed, with result or error |

**Prompts:** `review_change`, `trace_endpoint`, `map_dependencies`, `summarize_source`.

**Status pages:** `/healthz` (process up), `/readyz` (databases reachable), `/status` (last index, counts, errors per source; needs login off localhost).

**Quality benchmarks:** a file of questions with expected answers per fixture repo. `starchart bench` reports the share found, response time and size, and fails under 90% found or over 2 s.

Depth is capped at 6 and results at 200. An ambiguous `symbol` returns the candidates to choose from. `read_code` rejects any path outside the source root.

## 8. Security

| Risk | Rule |
|---|---|
| Open server | Refuses to start on a non-local address without login configured |
| Token leak (phase 5) | Token sent only to the configured Git host, scoped by URL |
| Arbitrary file access | Sources from config only; symlinks skipped; paths checked |
| Secrets indexed | `.env`, keys and certificates excluded by default |
| Default passwords | None. `init` generates the Neo4j password |

## 9. Testing

- Unit: parsers and linker against small fixture repos
- Store: real Neo4j and Qdrant from compose
- End to end: index a fixture, call each tool, check answers
- Safety: failed run keeps old index; path escape rejected; open start refused

**Phase 1 is done when** a fresh machine can run `docker compose up`, index a folder, and get correct `who_calls` answers in Claude Code.

## 10. Later phases

| Phase | New modules |
|---|---|
| 2 | `parsers/docs.py` (docs, comments, package files), `query/impact.py`, `query/risk.py`, `query/architecture.py`, `server/prompts.py`, `server/status.py`, `jobs.py` (SQLite queue), `worker.py`, `bench/` |
| 3 | `parsers/java.py`, `go.py`, `dart.py` |
| 4 | `schema/` for migration replay and table access; tools `list_tables`, `describe_table` |
| 5 | `sources/github.py`, `server/auth.py`, scheduled re-index |
| 6 | `query/screen.py` (the agent reads the image and passes the words), `notes.py`, `scan/` |

Phase 2 is large and will be planned as two parts: understand (docs, path, architecture) and review (impact, jobs, prompts, status, benchmarks).
