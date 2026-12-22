"""Split a markdown file into one section per heading."""
from __future__ import annotations

import re

from starchart.model import ParseResult, Section, SourceFile

HEADING = re.compile(r"^(#{1,6})\s+(.+?)(?:\s+#+)?\s*$")
FENCE = re.compile(r"^\s*(```+|~~~+)")


def parse(file: SourceFile) -> ParseResult:
    result = ParseResult(file)
    lines = file.content.split("\n")
    trail: list[tuple[int, str]] = []  # open headings: (level, title)
    title, start, has_heading, fence = file.path, 0, False, None

    def close(end: int) -> None:
        body = lines[start:end]
        if any(line.strip() for line in body[1 if has_heading else 0:]):
            while not body[-1].strip():
                body.pop()
            result.sections.append(Section(title, start + 1, start + len(body), "\n".join(body)))

    for number, line in enumerate(lines):
        marker = FENCE.match(line)
        if marker:
            if fence is None:
                fence = marker[1]
            elif marker[1].startswith(fence):
                fence = None
            continue
        heading = None if fence else HEADING.match(line)
        if heading is None:
            continue
        close(number)
        level = len(heading[1])
        trail = [item for item in trail if item[0] < level] + [(level, heading[2])]
        title, start, has_heading = " > ".join(name for _, name in trail), number, True
    close(len(lines))
    return result
