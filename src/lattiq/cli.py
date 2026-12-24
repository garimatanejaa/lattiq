"""Command line. Heavy imports stay inside commands so `init` needs only Python."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from dataclasses import asdict
from pathlib import Path

from lattiq.config import ConfigError, load_config

EXAMPLE_CONFIG = """[[sources]]
name = "my-app"
path = "/code/my-app"          # inside Docker, your code folder is mounted at /code
exclude = []

[server]
host = "127.0.0.1"
port = 8080
"""


def init(folder: Path) -> list[str]:
    """Write config and secrets. Never overwrites."""
    made = []
    config = folder / "lattiq.toml"
    if not config.exists():
        config.write_text(EXAMPLE_CONFIG)
        made.append(str(config))
    env = folder / ".env"
    if not env.exists():
        handle = os.open(env, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w") as out:
            out.write(f"NEO4J_PASSWORD={secrets.token_urlsafe(24)}\n"
                      f"LATTIQ_TOKEN={secrets.token_urlsafe(32)}\n"
                      "# for tools that should only read\n"
                      f"LATTIQ_READ_TOKEN={secrets.token_urlsafe(32)}\n"
                      "LATTIQ_CODE_DIR=/absolute/path/to/your/code\n"
                      "# read-only token, only for private GitHub repositories\n"
                      "GITHUB_TOKEN=\n")
        made.append(str(env))
    return made


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lattiq")
    parser.add_argument("--config", default=os.environ.get("LATTIQ_CONFIG", "lattiq.toml"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="create lattiq.toml and .env")
    index = commands.add_parser("index", help="index sources")
    index.add_argument("source", nargs="?", help="default: all")
    index.add_argument("--force", action="store_true")
    query = commands.add_parser("search", help="search indexed code")
    query.add_argument("query")
    query.add_argument("--source")
    commands.add_parser("serve", help="start the MCP server")
    commands.add_parser("worker", help="run queued index jobs")
    measure = commands.add_parser("bench", help="check answers against a questions file")
    measure.add_argument("questions", type=Path)
    commands.add_parser("doctor", help="check config, folders and databases")
    args = parser.parse_args(argv)

    if args.command == "init":
        made = init(Path.cwd())
        print("\n".join(f"created {path}" for path in made) or "nothing to create")
        return 0

    try:
        from lattiq.runtime import Runtime

        runtime = Runtime(load_config(args.config))
        if args.command == "serve":
            import uvicorn

            from lattiq.server.mcp import build_app

            uvicorn.run(build_app(runtime), host=runtime.config.host, port=runtime.config.port)
        elif args.command == "worker":
            from lattiq.worker import serve

            serve(runtime.config.state_dir, runtime.pipeline, runtime.sources, runtime.config.schedule_minutes)
        elif args.command == "index":
            if runtime.config.orgs:
                runtime.sources.refresh_discovered()
            names = [args.source] if args.source else list(runtime.sources)
            for name in names:
                runtime.source(name)
            pipeline = runtime.pipeline()
            failed = False
            for name in names:
                try:
                    print(json.dumps(asdict(pipeline.run(name, args.force))))
                except Exception as exc:  # carry on with the other sources
                    failed = True
                    print(f"{name}: {exc}", file=sys.stderr)
            return 1 if failed else 0
        elif args.command == "search":
            from lattiq.query.search import find_code

            hits = find_code(runtime.graph, runtime.vectors, runtime.embedder, args.query, args.source)
            for hit in hits:
                print(f"{hit['source']}/{hit['path']}:{hit['start']}  ({hit['score']})")
        elif args.command == "bench":
            from lattiq import bench

            report = bench.run(runtime, args.questions)
            for r in report["results"]:
                print(f"{'ok  ' if not r['missing'] else 'MISS'} {r['tool']} {r['query']!r} "
                      f"{r['seconds']}s {r['bytes']}B" + (f"  missing: {r['missing']}" if r["missing"] else ""))
            print(f"found {report['found']}/{report['total']}, slowest {report['slowest_seconds']}s: "
                  + ("PASS" if report["passed"] else "FAIL"))
            return 0 if report["passed"] else 1
        elif args.command == "doctor":
            return doctor(runtime)
    except (ConfigError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


def doctor(runtime) -> int:
    checks = [(f"source {name}", lambda s=source: bool(s.repo) or s.root.is_dir() or f"folder not found: {s.root}")
              for name, source in runtime.sources.items()]
    checks += [
        ("neo4j", lambda: runtime.graph.sources() is not None),
        ("qdrant", lambda: runtime.vectors.client.get_collections() is not None),
        ("embedding model", lambda: bool(runtime.embedder.embed(["ok"]))),
    ]
    bad = 0
    for name, check in checks:
        try:
            result = check()
        except Exception as exc:
            result = str(exc)
        bad += result is not True
        print(f"{'ok  ' if result is True else 'FAIL'} {name}" + ("" if result is True else f": {result}"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
