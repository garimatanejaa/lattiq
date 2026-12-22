"""The comment block directly above a definition."""
from __future__ import annotations


def above(lines: list[str], index: int, python: bool) -> tuple[str, int]:
    """(comment text, index of its first line). `index` is the definition's line, 0-based."""
    start = index
    while not python and start > 0 and lines[start - 1].strip().startswith("@"):
        start -= 1  # annotations sit between a comment and its definition
    end = start
    while start > 0:
        line = lines[start - 1].strip()
        if python:
            if not line.startswith("#"):
                break
            start -= 1
        elif line.startswith("//"):
            start -= 1
        elif line.endswith("*/"):
            opening = start - 1
            while opening > 0 and "/*" not in lines[opening]:
                opening -= 1
            if not lines[opening].strip().startswith("/*"):
                break  # a comment trailing some code
            start = opening
        else:
            break
    cleaned = (line.strip().removeprefix("#" if python else "//").strip() for line in lines[start:end])
    if not python:
        cleaned = (line.lstrip("/") if line.startswith("/ ") else line for line in cleaned)
        cleaned = (line.removeprefix("/**").removeprefix("/*").removesuffix("*/").removeprefix("*").strip()
                   for line in cleaned)
    return "\n".join(line for line in cleaned if line), start
