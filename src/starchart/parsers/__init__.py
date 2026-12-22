from __future__ import annotations

from starchart.model import ParseResult, SourceFile
from starchart.parsers import javascript, python


def parse(file: SourceFile) -> ParseResult:
    parser = python if file.language == "python" else javascript
    try:
        return parser.parse(file)
    except Exception as exc:  # one bad file must not stop the run
        return ParseResult(file, error=f"{type(exc).__name__}: {exc}")
