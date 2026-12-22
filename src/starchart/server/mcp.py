"""MCP server. Read-only on the index."""
from __future__ import annotations

import hmac
import ipaddress
from functools import partial

import anyio
from mcp.server.fastmcp import FastMCP

from starchart.config import ConfigError
from starchart.query import architecture
from starchart.query import graph as graph_query
from starchart.query import search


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
        `kind` narrows to "code", "doc" or "package" (dependency lists)."""
        return await run(lambda: search.find_code(
            runtime.graph, runtime.vectors, runtime.embedder, query, source, limit, kind))

    @mcp.tool()
    async def read_code(source: str, path: str, start: int = 1, end: int = 200) -> str:
        """Lines from a source file (as it is on disk now)."""
        runtime.config.source(source)
        return await run(runtime.sources[source].read, path, start, min(end, start + 499))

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
    async def list_endpoints(source: str | None = None) -> dict:
        """HTTP endpoints found in the code, with their handlers."""
        return await run(graph_query.list_endpoints, runtime.graph, source)

    return mcp


class TokenAuth:
    def __init__(self, app, token: str):
        self.app = app
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path") != "/healthz":
            given = dict(scope.get("headers", [])).get(b"authorization", b"")
            if not hmac.compare_digest(given, self.expected):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"text/plain"), (b"www-authenticate", b"Bearer")]})
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
        await self.app(scope, receive, send)


def build_app(runtime):
    config = runtime.config
    if not is_loopback(config.host) and len(config.token) < 16:
        raise ConfigError(
            f"refusing to listen on {config.host} without STARCHART_TOKEN (16+ characters)")
    mcp = build_mcp(runtime)

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(_request):
        from starlette.responses import PlainTextResponse

        return PlainTextResponse("ok")

    app = mcp.streamable_http_app()
    return TokenAuth(app, config.token) if config.token else app
