"""Whether the databases answer, and what state each source is in."""
from __future__ import annotations

import logging

from starchart.worker import worker_running

log = logging.getLogger("starchart.status")


def readiness(runtime) -> dict:
    result = {}
    for name, check in (("neo4j", lambda: runtime.graph.sources()), ("qdrant", lambda: runtime.vectors.ping())):
        try:
            check()
            result[name] = True
        except Exception:  # details go to the log, never to the caller
            log.warning("%s is not reachable", name, exc_info=True)
            result[name] = False
    return {"ready": all(result.values()), **result}


def status(runtime) -> dict:
    indexed = runtime.graph.sources()
    sources = []
    for name in runtime.sources:
        entry = {"name": name, "indexed": name in indexed}
        if name in indexed:
            info = indexed[name]
            entry.update({k: info[k] for k in (
                "revision", "indexed_at", "files", "symbols", "calls", "endpoints", "failed_files")})
        entry["last_job"] = runtime.jobs.last(name)
        sources.append(entry)
    return {"worker_running": worker_running(runtime.config.state_dir), "sources": sources}
