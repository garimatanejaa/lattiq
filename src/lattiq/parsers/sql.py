"""Make each table definition searchable. The schema itself is replayed across files."""
from __future__ import annotations

from lattiq.model import ParseResult, Section, SourceFile
from lattiq.schema.replay import statements, touched


def parse(file: SourceFile) -> ParseResult:
    result = ParseResult(file)
    lines = file.content.split("\n")
    for statement, first, last in statements(file.content):
        if names := touched(statement):
            result.sections.append(Section(f"table {', '.join(names)}", first, last,
                                           "\n".join(lines[first - 1 : last]), kind="schema"))
    return result
