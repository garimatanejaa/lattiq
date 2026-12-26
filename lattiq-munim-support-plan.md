# Lattiq: three small changes for Munim

Give this file and `lattiq-munim-support.patch` to Claude Code, opened in the `lattiq` folder.

## Task for Claude Code

1. Check that the working tree is clean and `HEAD` is `7b178cf` or later. Create a branch, `munim-support`.
2. Run `git apply --3way lattiq-munim-support.patch`. If it conflicts, make the changes below by hand.
3. Read the whole diff against this plan. Say so if anything looks wrong; don't just accept it.
4. Run `.venv/bin/pytest`. Then run it again with `LATTIQ_TEST_NEO4J_URI` and `LATTIQ_TEST_NEO4J_PASSWORD` set to a throwaway Neo4j, because the patch has not been tested against a real one.
5. Do the manual check at the end.
6. Make three commits, one per change. Do not add a `Co-Authored-By` line. Do not push until asked.

## Change 1: a read-only token

**Why:** the one shared token also allows `reindex`, `add_note` and `delete_note`. Munim should only read.

- `config.py`: `read_token`, from `LATTIQ_READ_TOKEN`.
- `server/mcp.py`: `Auth` recognises it and marks the request read-only. A small `Server(FastMCP)` class then lists and runs only tools marked `readOnlyHint=True`.
- A tool nobody marked is refused, so a new write tool is safe by default. `test_every_tool_is_marked_on_purpose` fails if someone adds one without deciding.
- The server won't start if the read token is under 16 characters, equals the full token, or is set with no other login.
- `cli.py` (`init`), `docker-compose.yml` and `README.md` include the new setting.

## Change 2: read code as it was indexed

**Why:** `read_code` reads the disk as it is now, but line numbers from other tools match the index. After an edit they disagree.

- `store/files.py` (new): saves the text of indexed files, one SQLite file per snapshot, under `<state dir>/files/`.
- `index/pipeline.py`: writes the copy with each snapshot and deletes it with that snapshot.
- `read_code(..., indexed=true)` reads the copy. The default stays the same.
- It saves the text rather than using `git show`, so it also works for uncommitted code, folders without git, and shallow clones.
- The saved text is what Lattiq already loads, so passwords in package and SQL files stay hidden as they are today.
- Existing indexes don't need a full re-index. The next normal `index` run adds the missing copy, if the code hasn't changed.

## Change 3: keep the commit up to date

**Why:** if a commit changes no indexed file, the run ends as "unchanged" and `list_sources` keeps showing the old commit. Munim compares that commit with the deployed one.

- `index/pipeline.py`: an unchanged run now saves the new commit. `indexed_at` then means "last confirmed", not "last rebuilt".

## Not included

- **Uncommitted edits.** A local folder reports its last commit even when files have been edited since. Munim should trust the commit only for `type = "github"` sources, which are reset to the branch on each run.
- **Older versions.** Lattiq still keeps one version per source.

## Already checked

On a copy of commit `7b178cf`, Python 3.13:

- The full test suite passes, with 10 new tests. One Neo4j test was skipped, as no Neo4j was running.
- The TypeScript MCP client Munim will use (`@modelcontextprotocol/client` 2.6.0) connected to Lattiq with the read token. It saw 21 tools and no write tools, `describe_table` and `read_code` worked, and `reindex` was refused. That run used the in-memory test stores.

## Manual check

1. Add a `LATTIQ_READ_TOKEN` line to the existing `.env`. `init` never overwrites that file.
2. `docker compose up -d --build`, then `docker compose run --rm server index`.
3. Connect a second MCP client with the read token. `reindex` should be missing from its tools.
4. Edit an indexed file without re-indexing. `read_code` should show the edit, and `read_code` with `indexed=true` should not.
