"""Reduce a URL written in code to a path that can be matched with an endpoint."""
from __future__ import annotations

import re

CLIENT_NAMES = re.compile(r"(requests|httpx|axios|client|session|http|api)$", re.IGNORECASE)


def client_path(url: str) -> str | None:
    """`url` has `{}` wherever a value is filled in. None if there is nothing to match on."""
    path = re.sub(r"^[a-z][a-z0-9+.-]*://[^/]*", "", url, flags=re.IGNORECASE)
    path = path.removeprefix("{}")  # a base URL held in a variable
    path = path.split("?")[0].split("#")[0].rstrip("/")
    if not path.startswith("/"):
        return None
    parts = ["{}" if "{}" in part else part for part in path[1:].split("/")]
    return "/" + "/".join(parts) if any(p and p != "{}" for p in parts) else None
