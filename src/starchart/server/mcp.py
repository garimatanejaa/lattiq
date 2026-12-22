"""MCP server. It never writes the index; `reindex` only queues a job for the worker."""
from __future__ import annotations

import hmac
import ipaddress
from functools import partial

import anyio
from mcp.server.fastmcp import FastMCP

from starchart.config import ConfigError
from starchart.query import architecture, changes, impact, tables
from starchart.query import graph as graph_query
from starchart.query import search
from starchart.query.dependencies import dependencies as source_dependencies
from starchart.server import prompts, status
from starchart.server.auth import OidcVerifier
from starchart.worker import worker_running


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def build_mcp(runtime) -> FastMCP:
    mcp = FastMCP("starchart", host=runtime.config.host, port=runtime.config.port, stateless_http=True)

    async def run(fn, *args):
        return await anyio.to_thread.run_sync(partial(fn, *args))

    @mcp.tool()
    async def list_sources() -> list[dict]:
        """Configured code sources and what is indexed for each."""
        def collect():
            indexed = runtime.graph.sources()
            keys = ("revision", "indexed_at", "files", "symbols", "calls", "endpoints", "failed_files")
            return [
                {"name": name, "indexed": name in indexed,
                 **{k: indexed[name][k] for k in keys if name in indexed}}
                for name in runtime.sources
            ]
        return await run(collect)

    @mcp.tool()
    async def find_code(query: str, source: str | None = None, limit: int = 8,
                        kind: str | None = None) -> list[dict]:
        """Search code and markdown docs by meaning, e.g. "where are refunds handled".
        `kind` narrows to "code", "doc", "package" (dependency lists) or "schema" (table definitions)."""
        return await run(lambda: search.find_code(
            runtime.graph, runtime.vectors, runtime.embedder, query, source, limit, kind))

    @mcp.tool()
    async def read_code(source: str, path: str, start: int = 1, end: int = 200) -> str:
        """Lines from a source file (as it is on disk now)."""
        return await run(runtime.source(source).read, path, start, min(end, start + 499))

    @mcp.tool()
    async def who_calls(symbol: str, source: str | None = None, depth: int = 3) -> dict:
        """Callers of a function or method, and the HTTP endpoints that reach it."""
        return await run(lambda: graph_query.who_calls(runtime.graph, symbol, source, depth))

    @mcp.tool()
    async def calls_from(symbol: str, source: str | None = None, depth: int = 3) -> dict:
        """What a function or method calls."""
        return await run(lambda: graph_query.calls_from(runtime.graph, symbol, source, depth))

    @mcp.tool()
    async def find_path(from_symbol: str, to_symbol: str, source: str | None = None) -> dict:
        """Shortest chain of calls from one function or method to another."""
        return await run(lambda: graph_query.find_path(runtime.graph, from_symbol, to_symbol, source))

    @mcp.tool()
    async def explain_symbol(symbol: str, source: str | None = None) -> dict:
        """One symbol at a glance: signature, comment, direct callers and callees, endpoints."""
        return await run(lambda: graph_query.explain_symbol(runtime.graph, symbol, source))

    @mcp.tool()
    async def hotspots(source: str, limit: int = 20, include_tests: bool = False) -> dict:
        """Functions and methods with the most distinct callers: changing them affects the most."""
        return await run(architecture.hotspots, runtime.graph, source, limit, include_tests)

    @mcp.tool()
    async def cycles(source: str, include_tests: bool = False) -> dict:
        """Groups of functions that call each other in a circle, each with an example loop."""
        return await run(architecture.cycles, runtime.graph, source, include_tests)

    @mcp.tool()
    async def summarize(source: str) -> dict:
        """Overview of one source: languages, endpoints, libraries, hotspots, cycle count."""
        return await run(architecture.summarize, runtime.graph, source)

    @mcp.tool()
    async def list_tables(source: str) -> dict:
        """Database tables from the source's SQL files, with how often code reads and writes each."""
        return await run(tables.list_tables, runtime.graph, source)

    @mcp.tool()
    async def describe_table(source: str, table: str) -> dict:
        """One table: columns, migrations that shaped it, code that reads or writes it, endpoints."""
        return await run(tables.describe_table, runtime.graph, source, table)

    @mcp.tool()
    async def dependencies(source: str) -> dict:
        """Other sources this one calls (HTTP, packages) and the ones that call it."""
        return await run(source_dependencies, runtime.graph, source)

    @mcp.tool()
    async def change_impact(diff: str, source: str | None = None, depth: int = 3,
                            indexed: str = "before") -> dict:
        """What a change can break. `diff` is `git diff` output. `indexed` says whether the
        index holds the code "before" the change (default) or "after" it."""
        return await run(lambda: impact.change_impact(runtime.graph, diff, source, depth, indexed))

    @mcp.tool()
    async def risk_score(symbol: str, source: str | None = None) -> dict:
        """How risky a function or method is to change, 0-100, with reasons."""
        return await run(lambda: impact.risk_score(runtime.graph, symbol, source))

    @mcp.tool()
    async def changed_files(source: str) -> dict:
        """Files added, modified or removed since the source was last indexed."""
        return await run(changes.changed_files, runtime.graph, runtime.sources, source)

    @mcp.tool()
    async def reindex(source: str) -> dict:
        """Queue a fresh index of a configured source. Check progress with job_status."""
        def queue():
            runtime.source(source)
            return _with_note(runtime.jobs.add(source))
        return await run(queue)

    @mcp.tool()
    async def job_status(job_id: str) -> dict:
        """State of a reindex job: queued, running, done or failed."""
        def look():
            job = runtime.jobs.get(job_id)
            if job is None:
                raise ValueError(f"unknown job: {job_id}")
            return _with_note(job)
        return await run(look)

    def _with_note(job: dict) -> dict:
        if job["status"] == "queued" and not worker_running(runtime.config.state_dir):
            return {**job, "note": "no worker is running, so this will wait; start `starchart worker`"}
        return job

    @mcp.tool()
    async def list_endpoints(source: str | None = None) -> dict:
        """HTTP endpoints found in the code, with their handlers."""
        return await run(graph_query.list_endpoints, runtime.graph, source)

    prompts.register(mcp)
    return mcp


METADATA_PATH = "/.well-known/oauth-protected-resource"
OPEN_PATHS = ("/healthz", "/readyz", METADATA_PATH)  # yes/no answers and where to log in


class Auth:
    """Lets a request through with the static token or a valid login token."""

    def __init__(self, app, token: str = "", verifier=None, public_url: str = ""):
        self.app = app
        self.expected = f"Bearer {token}".encode() if token else None
        self.verifier = verifier
        challenge = "Bearer"
        if verifier and public_url:
            challenge += f' resource_metadata="{public_url}{METADATA_PATH}"'
        self.challenge = challenge.encode()

    async def _allowed(self, given: bytes) -> bool:
        if self.expected and hmac.compare_digest(given, self.expected):
            return True
        if not self.verifier or not given.startswith(b"Bearer "):
            return False
        token = given[7:].decode("latin-1")
        return await anyio.to_thread.run_sync(self.verifier.verify, token) is not None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path") not in OPEN_PATHS:
            if not await self._allowed(dict(scope.get("headers", [])).get(b"authorization", b"")):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"text/plain"), (b"www-authenticate", self.challenge)]})
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
        await self.app(scope, receive, send)


def build_app(runtime):
    config = runtime.config
    if config.token and len(config.token) < 16:
        raise ConfigError("STARCHART_TOKEN must be at least 16 characters")
    if not is_loopback(config.host) and not config.token and not config.auth:
        raise ConfigError(
            f"refusing to listen on {config.host} without STARCHART_TOKEN or an [auth] section")
    mcp = build_mcp(runtime)

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(_request):
        from starlette.responses import PlainTextResponse

        return PlainTextResponse("ok")

    @mcp.custom_route("/readyz", methods=["GET"])
    async def readyz(_request):
        from starlette.responses import JSONResponse

        result = await anyio.to_thread.run_sync(status.readiness, runtime)
        return JSONResponse(result, status_code=200 if result["ready"] else 503)

    @mcp.custom_route("/status", methods=["GET"])
    async def status_page(_request):
        from starlette.responses import JSONResponse

        return JSONResponse(await anyio.to_thread.run_sync(status.status, runtime))

    if config.auth and config.public_url:
        @mcp.custom_route(METADATA_PATH, methods=["GET"])
        async def metadata(_request):
            from starlette.responses import JSONResponse

            return JSONResponse({"resource": f"{config.public_url}/mcp",
                                 "authorization_servers": [config.auth.issuer]})

    app = mcp.streamable_http_app()
    verifier = None
    if config.auth:
        verifier = getattr(runtime, "verifier", None) or OidcVerifier(config.auth)
    if not config.token and not verifier:
        return app
    return Auth(app, config.token, verifier, config.public_url)
