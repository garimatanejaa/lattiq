"""Turn raw names into links: calls to symbols, routes to endpoints."""
from __future__ import annotations

import posixpath
from collections import defaultdict
from dataclasses import dataclass

from lattiq.model import TEST_PATH, Call, Endpoint, ParseResult, Symbol

JS_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
# Calls on these go to the language, never to indexed code.
BUILTIN_OBJECTS = {"JSON", "Math", "Object", "Array", "Number", "String", "Date", "Promise",
                   "Reflect", "console", "process"}
ALIAS_PREFIXES = (".", "@/", "~/", "#")  # relative imports and common path aliases
TYPED = {"java", "go", "dart"}
IMPLICIT_THIS = {"java", "dart"}  # a bare call can mean a method of the same class
# On a receiver of unknown type these are almost always the language's or a library's.
LIBRARY_METHODS = {
    "add", "addAll", "build", "cancel", "clear", "close", "Close", "contains", "copy", "copyWith", "dispose",
    "equals", "Error", "Errorf", "firstWhere", "forEach", "format", "from", "get", "hashCode", "Info", "Infof",
    "isEmpty", "isPresent", "join", "length", "listen", "Lock", "log", "map", "next", "of", "open", "Open",
    "orElse", "parse", "print", "Printf", "put", "Read", "read", "remove", "RoundTrip", "run", "Run",
    "ServeHTTP", "set", "size", "split", "start", "stop", "stream", "String", "then", "toList", "toString",
    "Unlock", "value", "when", "where", "Write", "write",
}
# Methods of text, lists, dicts, sets, files and JavaScript's equivalents.
LIBRARY_METHODS |= {name for kind in (str, bytes, list, dict, set) for name in dir(kind) if not name.startswith("_")}
LIBRARY_METHODS |= {"concat", "endsWith", "every", "filter", "flush", "includes", "indexOf", "push", "reduce",
                    "seek", "slice", "some", "splice", "startsWith", "toLowerCase", "toUpperCase", "trim"}


@dataclass
class Linked:
    symbols: list[Symbol]
    calls: list[Call]
    endpoints: list[Endpoint]


class _Index:
    def __init__(self, results: list[ParseResult]):
        self.files = {r.file.path: r for r in results}
        self.by_name: dict[str, list[Symbol]] = defaultdict(list)
        self.top: dict[tuple[str, str], list[Symbol]] = defaultdict(list)
        # folder and file names, to tell this source's modules from libraries
        self.parts = {part for path in self.files for part in posixpath.splitext(path)[0].split("/")}
        self.by_qualname: dict[str, list[Symbol]] = defaultdict(list)
        self.folders: dict[str, list[str]] = defaultdict(list)
        self.packages: dict[str, list[str]] = defaultdict(list)
        for path in self.files:
            self.folders[posixpath.dirname(path)].append(path)
            self.packages[self.package(path)].append(path)
        for result in results:
            for symbol in result.symbols:
                self.by_qualname[symbol.qualname].append(symbol)
            kinds = {s.qualname: s.kind for s in result.symbols}
            for symbol in result.symbols:
                self.top[(result.file.path, symbol.qualname)].append(symbol)
                # a helper nested inside a function cannot be called from elsewhere
                if kinds.get(symbol.qualname.rpartition(".")[0]) not in ("function", "method"):
                    self.by_name[symbol.name].append(symbol)

    def module_file(self, importer: ParseResult, module: str) -> str | None:
        """The file a module string refers to, if it is inside this source."""
        here = posixpath.dirname(importer.file.path)
        if importer.file.language == "python":
            dots = len(module) - len(module.lstrip("."))
            rest = module.lstrip(".").replace(".", "/")
            if dots:
                base = here
                for _ in range(dots - 1):
                    base = posixpath.dirname(base)
                bases = [posixpath.join(base, rest) if rest else base]
            else:
                bases = [rest, posixpath.join("src", rest), posixpath.join(here, rest)]
            for base in bases:
                for candidate in (f"{base}.py", posixpath.join(base, "__init__.py")):
                    if candidate in self.files:
                        return candidate
            return None
        if not module.startswith("."):
            return None
        base = posixpath.normpath(posixpath.join(here, module))
        candidates = [base, *(base + s for s in JS_SUFFIXES), *(f"{base}/index{s}" for s in JS_SUFFIXES)]
        if base.endswith(".js"):  # TypeScript source imported with a .js suffix
            candidates += [base[:-3] + s for s in (".ts", ".tsx")]
        return next((c for c in candidates if c in self.files), None)

    def imported(self, result: ParseResult, name: str) -> tuple[str, str] | None:
        """For a dotted or plain name that starts with an import: (file, rest)."""
        for item in result.imports:
            if name != item.local and not name.startswith(item.local + "."):
                continue
            rest = name[len(item.local):].lstrip(".")
            if item.name is None:
                path = self.module_file(result, item.module)
                return (path, rest) if path else None
            # "from pkg import mod" imports a file, not a symbol.
            joiner = "" if item.module.endswith(".") else "."
            submodule = self.module_file(result, f"{item.module}{joiner}{item.name}")
            if submodule and result.file.language == "python":
                return submodule, rest
            path = self.module_file(result, item.module)
            if path is None:
                return None
            if item.name == "default":
                return path, rest or item.local
            return path, f"{item.name}.{rest}" if rest else item.name
        return None

    def is_external(self, result: ParseResult, target: str) -> bool:
        first = target.split(".")[0]
        if "." in target and first in BUILTIN_OBJECTS:
            return True
        for item in result.imports:
            if first != item.local.split(".")[0] or item.module.startswith(ALIAS_PREFIXES):
                continue
            separator = "." if result.file.language == "python" else "/"
            return item.module.split(separator)[0] not in self.parts
        return False

    @staticmethod
    def package(path: str) -> str:
        """Java's main and test trees share packages: compare what follows the source root."""
        folder = posixpath.dirname(path)
        return folder.rsplit("java/", 1)[-1] if path.endswith(".java") else folder

    def member(self, files: list[str], wanted: str, seen: frozenset = frozenset()) -> Symbol | None:
        """`wanted` in one of `files`, or inherited: "Pet.name" may be declared on a parent of Pet."""
        for path in files:
            if found := self.top.get((path, wanted)):
                return found[0]
        owner, _, name = wanted.rpartition(".")
        for path in files:
            result = self.files[path]
            for parent in result.bases.get(owner, []):
                if (path, parent) in seen:
                    continue
                if inherited := self.member(self.visible(result, parent), f"{parent}.{name}",
                                            seen | {(path, parent)}):
                    return inherited
        return None

    def visible(self, result: ParseResult, name: str) -> list[str]:
        """Files where `name` can be defined as seen from this one."""
        here, language = result.file.path, result.file.language
        for item in result.imports:
            if language == "java" and item.local == name and item.name:
                return self.imported_files(result, item)
        files = [here]
        if language in ("java", "go"):  # same package
            files += self.packages[self.package(here)]
        else:
            files += [f for i in result.imports if not i.local for f in self.imported_files(result, i)]
        return list(dict.fromkeys(files))

    def unique(self, found: list[Symbol], caller_path: str) -> Symbol | None:
        """The only candidate. Code outside tests never gets guessed into a test file."""
        if not TEST_PATH.search(caller_path):
            found = [s for s in found if not TEST_PATH.search(s.path)]
        return found[0] if len(found) == 1 else None

    def ending_with(self, suffix: str) -> str | None:
        found = [p for p in self.files if p == suffix or p.endswith("/" + suffix)]
        return found[0] if len(found) == 1 else None

    def imported_files(self, result: ParseResult, item) -> list[str]:
        """The files an import of a typed language makes available."""
        language = result.file.language
        if language == "java":
            path = self.ending_with(item.module.replace(".", "/") + ".java")
            return [path] if path else []
        if language == "go":  # the module prefix is unknown, so match the longest folder
            matches = [d for d in self.folders if d and (item.module == d or item.module.endswith("/" + d))]
            return self.folders[max(matches, key=len)] if matches else []
        if item.module.startswith("package:"):
            path = self.ending_with("lib/" + item.module.split("/", 1)[-1])
        elif ":" in item.module:
            path = None
        else:
            path = posixpath.normpath(posixpath.join(posixpath.dirname(result.file.path), item.module))
        return [path] if path in self.files else []

    def resolve_typed(self, result: ParseResult, target: str, typed: bool, caller) -> tuple[Symbol | None, str]:
        language, here = result.file.language, result.file.path
        head, _, last = target.rpartition(".")
        if head == "this" and caller is not None:
            head, target = "", last

        if not head and caller is not None:  # nearest scope first
            scope = caller.qualname.split(".")
            while scope:
                wanted = ".".join([*scope, last])
                found = self.member([here], wanted) if language in IMPLICIT_THIS else None
                direct = self.top.get((here, wanted))
                found = found or (direct[0] if direct and direct[0].kind != "method" else None)
                if found:
                    return found, "exact"
                scope.pop()

        first, _, rest = target.partition(".")
        alias = next((i for i in result.imports if i.local == first and (language != "java" or i.name)), None)
        if alias and (rest or language == "java"):
            files = self.imported_files(result, alias)
            wanted = rest if language != "java" else target
            found = self.member(files, wanted)
            return (found, "exact") if found else (None, "unknown")  # a library, or not found

        found = self.member(self.visible(result, first), target)
        if found:
            return found, "exact"

        if typed:
            found = self.unique(self.by_qualname.get(target, []), here)
            return (found, "likely") if found else (None, "unknown")
        if first in BUILTIN_OBJECTS or (head and last in LIBRARY_METHODS):
            return None, "unknown"
        named = self.by_name.get(last, [])
        if not head:  # own and inherited methods were looked up above
            named = [s for s in named if s.kind != "method"]
        elif head:
            named = [s for s in named if s.kind == "method"]
        found = self.unique(named, here)
        return (found, "likely") if found else (None, "unknown")

    def resolve(self, result: ParseResult, target: str, caller: Symbol | None,
                typed: bool = False) -> tuple[Symbol | None, str]:
        if result.file.language in TYPED:
            return self.resolve_typed(result, target, typed, caller)
        path = result.file.path
        head, _, last = target.rpartition(".")

        if head in ("self", "cls", "this") and caller is not None:
            owner = caller.qualname.rpartition(".")[0]
            found = self.top.get((path, f"{owner}.{last}"), [])
            if found:
                return found[0], "exact"

        if not head:
            # Nearest scope first: a nested function, then the file's own.
            scope = caller.qualname.split(".") if caller else []
            while True:
                found = self.top.get((path, ".".join([*scope, last])), [])
                if found and (not scope or found[0].kind != "method"):
                    return found[0], "exact"
                if not scope:
                    break
                scope.pop()
        else:
            found = self.top.get((path, target), [])
            if found:
                return found[0], "exact"

        via_import = self.imported(result, target)
        if via_import:
            found = self.top.get(via_import, [])
            if found:
                return found[0], "exact"

        if self.is_external(result, target):
            return None, "unknown"
        if head and last in LIBRARY_METHODS and not self.imported(result, head):
            return None, "unknown"  # `items.append()` is the list's own, not a function of that name
        named = self.by_name.get(last, [])
        if not head:  # a bare call cannot mean a method
            named = [s for s in named if s.kind != "method"]
        elif imported_from := self.imported(result, head):
            # on an imported object: a method, or something from that object's own file
            named = [s for s in named if s.kind == "method" or s.path == imported_from[0]]
        if found := self.unique(named, path):
            return found, "likely"
        return None, "unknown"


def _join(*parts: str) -> str:
    joined = "/".join(p.strip("/") for p in parts if p and p.strip("/"))
    return "/" + joined


def _prefixes(index: _Index) -> dict[tuple[str, str], list[str]]:
    """Full prefixes for every (file, router variable), following mounts."""
    parents: dict[tuple[str, str], list[tuple[tuple[str, str], str]]] = defaultdict(list)
    for path, result in index.files.items():
        for mount in result.mounts:
            child = (path, mount.child)
            if mount.child not in result.routers:
                found = index.imported(result, mount.child)
                if not found:
                    continue
                target_file, variable = found
                routers = index.files[target_file].routers
                if variable not in routers:
                    # default export under another name: take the only router
                    if len(routers) != 1:
                        continue
                    variable = next(iter(routers))
                child = (target_file, variable)
            parents[child].append(((path, mount.parent), mount.prefix))

    def full(key: tuple[str, str], seen: frozenset) -> list[str]:
        own = index.files[key[0]].routers.get(key[1], "")
        if key not in parents or key in seen:
            return [own]
        return [
            _join(outer, prefix, own)
            for parent, prefix in parents[key]
            for outer in full(parent, seen | {key})
        ]

    return {
        (path, variable): full((path, variable), frozenset())
        for path, result in index.files.items()
        for variable in set(result.routers) | {r.router for r in result.routes}
    }


def link(results: list[ParseResult]) -> Linked:
    index = _Index(results)
    symbols = [s for r in results for s in r.symbols]
    by_id = {s.id: s for s in symbols}
    for symbol in symbols:
        symbol.unresolved = []

    calls: dict[tuple[str, str, int], Call] = {}
    for result in results:
        for raw in result.calls:
            caller = by_id.get(raw.caller_id)
            if caller is None:
                continue
            callee, certainty = index.resolve(result, raw.target, caller, raw.typed)
            if callee is None:
                if raw.target not in caller.unresolved:
                    caller.unresolved.append(raw.target)
                continue
            calls[(caller.id, callee.id, raw.line)] = Call(caller.id, callee.id, raw.line, certainty)

    prefixes = _prefixes(index)
    endpoints: dict[tuple[str, str, str], Endpoint] = {}
    for result in results:
        path = result.file.path
        for route in result.routes:
            handler_id = route.handler if route.handler_is_id else None
            if not route.handler_is_id:
                handler, _ = index.resolve(result, route.handler, None)
                handler_id = handler.id if handler else None
            for prefix in prefixes[(path, route.router)]:
                url = _join(prefix, route.path)
                endpoints[(route.method, url, path)] = Endpoint(route.method, url, path, route.line, handler_id)

    return Linked(symbols, list(calls.values()), list(endpoints.values()))
