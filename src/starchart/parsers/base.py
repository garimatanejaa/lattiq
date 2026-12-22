from __future__ import annotations

import hashlib
import re

from starchart.model import ParseResult, SourceFile, Symbol
from starchart.parsers import comments


def text(node) -> str:
    return node.text.decode("utf-8", errors="replace") if node is not None else ""


def walk(node):
    """Every named descendant, without recursion limits."""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.named_children))


class Builder:
    """Collects symbols for one file and gives each a stable id."""

    def __init__(self, file: SourceFile):
        self.result = ParseResult(file)
        self._seen: dict[str, int] = {}
        self._module: Symbol | None = None
        self._lines = file.content.split("\n")

    def module(self, root) -> Symbol:
        """Stands for code outside any named function, so its calls are not lost."""
        if self._module is None:
            self._module = self.symbol("<module>", "<module>", "module", root)
            self._module.signature = self.result.file.path
        return self._module

    def symbol(self, name: str, qualname: str, kind: str, node, outer=None, docstring: str = "") -> Symbol:
        """`outer` is the wrapping node (decorators), where a leading comment would sit."""
        file = self.result.file
        index = self._seen.get(qualname, 0)
        self._seen[qualname] = index + 1
        key = f"{file.source}\0{file.path}\0{qualname}\0{index}"
        first_line = text(node).split("\n", 1)[0]
        comment, first = "", node.start_point[0]
        if kind != "module":
            comment, first = comments.above(self._lines, (outer or node).start_point[0], file.language == "python")
        symbol = Symbol(
            id=hashlib.sha1(key.encode("utf-8")).hexdigest()[:20],
            name=name,
            qualname=qualname,
            kind=kind,
            path=file.path,
            start=node.start_point[0] + 1,
            end=node.end_point[0] + 1,
            signature=re.sub(r"\s+", " ", first_line).strip()[:200],
            doc="\n".join(filter(None, (comment, docstring.strip()))),
            doc_start=first + 1,
        )
        self.result.symbols.append(symbol)
        return symbol
