# Lattiq user guide

Lattiq indexes your code so that an AI agent, or a tool, can answer questions about it: where something is done, who calls it, what a change would affect.

## Set it up

You need Docker with Compose, git and Python 3.11 or newer.

```bash
git clone https://github.com/garimatanejaa/lattiq.git && cd lattiq
PYTHONPATH=src python3 -m lattiq.cli init   # writes lattiq.toml and .env
```

1. In `.env`, set `LATTIQ_CODE_DIR` to the folder that holds your code (full path).
2. In `lattiq.toml`, add one block per project:
   ```toml
   [[sources]]
   name = "api"
   path = "/code/api"      # the folder itself is /code
   ```
3. Start and index:
   ```bash
   docker compose up -d --build
   docker compose run --rm server index
   curl http://127.0.0.1:8080/readyz     # {"ready": true ...}
   ```
4. [Connect your agent](#connect-your-agent).

## Connect your agent

Lattiq is an MCP server over HTTP at `http://127.0.0.1:8080/mcp`, so any MCP client that can send a bearer token can use it. Take the token from `.env`.

**Claude Code**

```bash
claude mcp add --scope user --transport http lattiq http://127.0.0.1:8080/mcp \
  --header "Authorization: Bearer <LATTIQ_TOKEN from .env>"
claude mcp list          # lattiq should show as connected
```

`--scope user` makes it available in every project. Leave it out for the current project only.

**Codex**

Codex reads the token from an environment variable, so set it in the shell you start Codex from (add the line to `~/.zshrc` or `~/.bashrc` to keep it):

```bash
export LATTIQ_TOKEN=<LATTIQ_TOKEN from .env>
codex mcp add lattiq --url http://127.0.0.1:8080/mcp --bearer-token-env-var LATTIQ_TOKEN
codex mcp list
```

The same, written by hand in `~/.codex/config.toml`:

```toml
[mcp_servers.lattiq]
url = "http://127.0.0.1:8080/mcp"
bearer_token_env_var = "LATTIQ_TOKEN"
```

**Other clients:** give them the address above and the header `Authorization: Bearer <token>`.

To stop an agent from re-indexing or changing notes, give it `LATTIQ_READ_TOKEN` instead.

## Ask

Ask your agent in plain words. It picks the tool.

| You want to know | Ask | Tool used |
| --- | --- | --- |
| Where something is done | "Where do we calculate refunds?" | `find_code` |
| Who uses a function | "Who calls `chargeCustomer`?" | `who_calls` |
| What it calls | "What does `checkout` call?" | `calls_from` |
| What a change affects | "What breaks if I change `Order`?" | `change_impact` |
| Who touches a table | "What reads the `orders` table?" | `list_tables`, `describe_table` |
| Which endpoints exist | "List the HTTP endpoints in api" | `list_endpoints` |

## Keep it current

```bash
docker compose run --rm server index     # after your code changes
```

For GitHub repositories and a timed refresh, see [the README](../README.md#github-schedule-and-login-optional).

## Let a tool use it, read only

Give tools `LATTIQ_READ_TOKEN`, not `LATTIQ_TOKEN`. A read token cannot re-index or change notes. An `.env` made before this existed needs the line added by hand, then `docker compose up -d`.

Munim, a slow-query bot for PostgreSQL, uses Lattiq this way to name the code that sends a query. In its `munim.yaml`:

```yaml
code:
  urlEnv: LATTIQ_URL          # e.g. http://lattiq:8080/mcp
  tokenEnv: LATTIQ_READ_TOKEN
  sources: [api]              # source names from lattiq.toml
```

## When it does not work

| You see | Try |
| --- | --- |
| `/readyz` not ready | `docker compose logs server`; the databases may still be starting |
| Nothing found | Was the project indexed? Check `/status` and the `path` in `lattiq.toml` |
| Line numbers look off | Index again, or read with `indexed=true` |
| Unauthorised | The token must match `.env`. For Codex, is the variable set in the shell that started it? |
