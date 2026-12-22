"""Links between sources: HTTP calls that match an endpoint, and packages one takes from another.

Worked out when asked, from what each source's index recorded, so no index depends on another."""
from __future__ import annotations

import re

from starchart.query.architecture import TEST_PATH
from starchart.query.search import pick_sources

MAX_LISTED = 200
PARAMETER = re.compile(r"^(\{.*\}|:.+|<.+>)$")


def _parts(path: str) -> list[str]:
    return ["{}" if PARAMETER.match(p) else p for p in path.strip("/").split("/")]


def match(call: dict, endpoints: list[dict]) -> dict | None:
    """The endpoint a client call most likely reaches: the one agreeing on the most literal parts."""
    wanted, best, best_score = _parts(call["path"]), None, -1
    for endpoint in endpoints:
        if endpoint["method"] not in (call["method"], "ALL"):
            continue
        parts = _parts(endpoint["path"])
        if len(parts) != len(wanted) or any(e != "{}" and e != c for e, c in zip(parts, wanted)):
            continue
        score = sum(e != "{}" for e in parts)
        if score > best_score:
            best, best_score = endpoint, score
    return best


def _world(graph) -> tuple[dict, dict]:
    infos = graph.sources()
    endpoints = {name: graph.endpoints(name, info["snapshot"]) for name, info in infos.items()}
    return infos, endpoints


def _calls(info: dict) -> list[dict]:
    return [c for c in info.get("http_calls", []) if not TEST_PATH.search(c["file"])]


def _links(infos: dict, endpoints: dict, caller: str) -> tuple[dict, list[dict]]:
    """(target source -> what `caller` uses from it, HTTP calls that matched nothing)."""
    links: dict[str, dict] = {}
    unmatched = []

    def link(target):
        return links.setdefault(target, {"source": target, "http": [], "packages": []})

    for call in _calls(infos[caller]):
        if match(call, endpoints[caller]):
            continue  # it calls itself
        found = False
        for target in sorted(infos):
            endpoint = None if target == caller else match(call, endpoints[target])
            if endpoint:
                found = True
                link(target)["http"].append({**call, "handler": endpoint["handler"], "endpoint": endpoint["path"]})
        if not found:
            unmatched.append(call)

    used = set(infos[caller].get("uses", []))
    for target in sorted(infos):
        shared = sorted(used & set(infos[target].get("provides", [])))
        if target != caller and shared:
            link(target)["packages"] = [name.split(":", 1)[1] for name in shared]
    return links, unmatched


def dependencies(graph, source: str) -> dict:
    pick_sources(graph, source)  # says which are indexed if this one is not
    infos, endpoints = _world(graph)
    links, unmatched = _links(infos, endpoints, source)
    called_by = []
    for other in sorted(infos):
        if other != source and (found := _links(infos, endpoints, other)[0].get(source)):
            called_by.append({**found, "source": other})
    for item in (*links.values(), *called_by):
        item["http"] = item["http"][:MAX_LISTED]
    return {"source": source, "calls": list(links.values()), "called_by": called_by,
            "unmatched_http": unmatched[:MAX_LISTED],
            "note": "HTTP links are matched on method and path only; check the address before relying on them"}


def callers_of(graph, source: str, affected: list[dict]) -> list[dict]:
    """HTTP calls in other sources that reach the given endpoints of `source`."""
    if not affected:
        return []
    infos, endpoints = _world(graph)
    keys = {(e["method"], e["path"]) for e in affected}
    result = []
    for other in sorted(infos):
        if other == source:
            continue
        for call in _calls(infos[other]):
            endpoint = None if match(call, endpoints[other]) else match(call, endpoints[source])
            if endpoint and (endpoint["method"], endpoint["path"]) in keys:
                result.append({"source": other, "symbol": call["caller"], "path": call["file"],
                               "line": call["line"], "calls": f"{call['method']} {call['url']}"})
    return result[:MAX_LISTED]
