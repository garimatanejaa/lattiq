"""Plain data passed between sources, parsers, linker and stores."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

TEST_PATH = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*\.py$|\.(test|spec)\.[jt]sx?$"
                       r"|_test\.(go|dart)$|[a-z0-9]Tests?\.java$")


@dataclass
class SourceFile:
    source: str
    path: str  # relative to the source root, posix style
    language: str  # python | javascript | typescript | tsx
    content: str
    hash: str


@dataclass
class Symbol:
    id: str
    name: str
    qualname: str
    kind: str  # function | method | class
    path: str
    start: int
    end: int
    signature: str
    unresolved: list[str] = field(default_factory=list)
    doc: str = ""  # comment above and docstring
    doc_start: int = 0  # first line including that comment


@dataclass
class RawCall:
    """A call as written in the code, before linking."""
    caller_id: str
    target: str  # "foo", "self.foo", "mod.foo"
    line: int
    typed: bool = False  # receiver is a known type: never match by method name alone


@dataclass
class Call:
    caller_id: str
    callee_id: str
    line: int
    certainty: str  # exact | likely


@dataclass
class Import:
    local: str  # name used in this file
    module: str  # as written: "a.b", ".b", "./b"
    name: str | None  # imported symbol; None for a whole module


@dataclass
class Route:
    method: str
    path: str
    router: str  # variable the route was declared on
    handler: str  # symbol id, or a name to resolve
    handler_is_id: bool
    line: int


@dataclass
class Mount:
    parent: str
    child: str  # may be dotted: "users.router"
    prefix: str


@dataclass
class Endpoint:
    method: str
    path: str
    file: str
    line: int
    handler_id: str | None


@dataclass
class HttpCall:
    """An HTTP request made by the code, to match against endpoints elsewhere."""
    method: str
    path: str  # normalised, "{}" for filled-in parts
    url: str  # as written
    line: int
    caller_id: str


@dataclass
class Section:
    """A headed part of a document. Searchable, but not part of the call graph."""
    title: str  # "Setup > Database", or the file path before the first heading
    start: int
    end: int
    text: str
    kind: str = "doc"  # doc | package | schema


@dataclass
class ParseResult:
    file: SourceFile
    symbols: list[Symbol] = field(default_factory=list)
    calls: list[RawCall] = field(default_factory=list)
    imports: list[Import] = field(default_factory=list)
    routers: dict[str, str] = field(default_factory=dict)  # variable -> own prefix
    routes: list[Route] = field(default_factory=list)
    mounts: list[Mount] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    http: list[HttpCall] = field(default_factory=list)
    provides: list[str] = field(default_factory=list)  # package names, "npm:x" or "py:x"
    uses: list[str] = field(default_factory=list)
    bases: dict[str, list[str]] = field(default_factory=dict)  # class qualname -> parent names
    error: str | None = None


@dataclass
class Chunk:
    id: str
    symbol_id: str
    path: str
    start: int
    end: int
    text: str
    kind: str = "code"  # code | doc | package | schema
    title: str = ""
