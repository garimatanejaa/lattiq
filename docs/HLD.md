# Starchart: High-Level Design

Status: proposed, awaiting approval.

## 1. What it is

A server that indexes your code and lets AI agents ask questions about it over MCP: "where is this handled?", "who calls this?", "what breaks if I change it?". Any person or organisation can run it on their own repositories.

**Goals**

- Running on a laptop with one `docker compose up`
- Nothing organisation-specific in code; all from one config file
- Safe by default: login required on the network, tokens never sent to other hosts
- Readers never see a half-built index

**Not goals:** running the indexed code, a web UI, hosting many organisations in one install.

## 2. Context

```mermaid
flowchart LR
    user["Developer / AI agent<br/>Claude Code, Cursor"]
    sc["Starchart"]
    local["Local folders"]
    gh["GitHub org"]
    idp["Login provider<br/>any OIDC"]

    user -- "MCP" --> sc
    sc -- "read" --> local
    sc -- "clone, fetch" --> gh
    sc -- "verify login" --> idp
```

GitHub and the login provider are optional. Phase 1 needs only a folder.

## 3. Containers

```mermaid
flowchart TB
    client["MCP client"]
    cli["starchart CLI"]

    subgraph app["Starchart image"]
        server["server<br/>MCP tools, health"]
        worker["worker<br/>sync and index jobs"]
    end

    neo[("Neo4j<br/>code graph")]
    qd[("Qdrant<br/>vectors")]
    state[("State volume<br/>checkouts, job queue")]
    src["Folders / GitHub"]

    client --> server
    cli --> worker
    server --> neo
    server --> qd
    server --> state
    worker --> neo
    worker --> qd
    worker --> state
    worker --> src
```

| Part | Job |
|---|---|
| server | Answers questions. Read-only on the index |
| worker | Pulls sources and builds the index, one job at a time |
| CLI | `init`, `index`, `search`, `serve`, `doctor` |

## 4. Main flows

**Indexing**

```mermaid
flowchart LR
    a["source"] --> b["find files"] --> c["parse"] --> d["link calls"] --> e["write new snapshot"] --> f["check counts"] --> g["switch to it"] --> h["delete old"]
```

**Asking**

```mermaid
sequenceDiagram
    participant A as Agent
    participant S as Server
    participant G as Neo4j
    participant V as Qdrant

    A->>S: who_calls("create_order")
    S->>G: current snapshot, walk callers
    G-->>S: callers with file and line
    S-->>A: answer with evidence
    A->>S: find_code("refund logic")
    S->>V: nearest chunks in current snapshot
    V-->>S: matches
    S-->>A: snippets
```

## 5. Choices

| Concern | Choice | Why |
|---|---|---|
| Language | Python 3.11+ | Best MCP and parsing support |
| Parsing | tree-sitter for every language | One method; adding a language is one file |
| Graph | Neo4j | Caller and path questions are simple |
| Vectors | Qdrant | Small, easy to run |
| Embeddings | `fastembed`, model baked into image | No PyTorch, no download at runtime. Fails loudly if missing |
| Jobs | SQLite queue on state volume | No message broker |
| Login | None on localhost only; OIDC or token otherwise | Server refuses to start open on the network |

## 6. Phases

| Phase | Adds |
|---|---|
| 1. Core | Local folders, Python and JS/TS, HTTP endpoints (FastAPI, Express), search, callers, Docker |
| 2. Understand and review | Docs, comments and package files; path and explain; hotspots, cycles, summary; diff impact, risk score, cross-source dependencies; changed files and re-index on request; 4 prompts; status pages; quality benchmarks |
| 3. Languages | Java, Go, Dart, with Spring and Gin endpoints |
| 4. Database | Tables from SQL migrations, code that reads or writes them |
| 5. Team | GitHub org sync, login, scheduled re-index |
| 6. Extras | Screenshot to screen, team notes, security scan |
