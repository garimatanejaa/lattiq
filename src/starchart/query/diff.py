"""Read a unified diff into files and the lines they change."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class FileDiff:
    old: str | None = None  # None: the file did not exist
    new: str | None = None
    lines: list[tuple[str, int, int, str]] = field(default_factory=list)  # sign, old no, new no, text


def _path(header: str) -> str | None:
    value = header[4:].split("\t")[0].strip()
    return None if value == "/dev/null" else re.sub(r"^[ab]/", "", value)


def parse(text: str) -> list[FileDiff]:
    files: list[FileDiff] = []
    old_left = new_left = old_no = new_no = 0
    old_path = None
    for line in text.split("\n"):
        if old_left > 0 or new_left > 0:  # inside a hunk every line is content
            sign = line[:1] or " "
            if sign == "\\":
                continue
            files[-1].lines.append((sign, old_no, new_no, line[1:]))
            if sign != "+":
                old_no, old_left = old_no + 1, old_left - 1
            if sign != "-":
                new_no, new_left = new_no + 1, new_left - 1
        elif line.startswith("--- "):
            old_path = _path(line)
        elif line.startswith("+++ "):
            files.append(FileDiff(old_path, _path(line)))
        elif (match := HUNK.match(line)) and files:
            old_no, new_no = int(match[1]), int(match[3])
            old_left, new_left = int(match[2] or 1), int(match[4] or 1)
            # "-N,0" means "after line N"
            old_no += old_left == 0
            new_no += new_left == 0
    return files
