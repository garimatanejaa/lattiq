from __future__ import annotations

from starchart.model import ParseResult, SourceFile
from starchart.parsers import dart, go, java, javascript, manifest, markdown, python, sql


def parse(file: SourceFile) -> ParseResult:
    parser = {"python": python, "markdown": markdown, "manifest": manifest,
              "java": java, "go": go, "dart": dart, "sql": sql}.get(file.language, javascript)
    try:
        return parser.parse(file)
    except Exception as exc:  # one bad file must not stop the run
        return ParseResult(file, error=f"{type(exc).__name__}: {exc}")
