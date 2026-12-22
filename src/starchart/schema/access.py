"""Which code reads or writes which table: SQL in strings, JPA / Spring Data, SQLAlchemy."""
from __future__ import annotations

import re

from starchart.model import ParseResult
from starchart.schema.replay import table_name

COMMENTS = {"python": r"\#[^\n]*"}
STRINGS = r'''"""(?:\\.|[^\\])*?"""|\'\'\'(?:\\.|[^\\])*?\'\'\'|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`'''
JOINER = re.compile(r"(?:\s|\+|\\)*[rRbBfFuU]{0,2}")  # what may sit between those pieces
SQL_START = re.compile(r"^[\s(]*(SELECT|INSERT|UPDATE|DELETE|WITH|MERGE|REPLACE)\b", re.I)
TABLE_REF = r'((?:[\w"`\[\]]+\.)?[\w"`\[\]]+)'
WRITES = [re.compile(p + TABLE_REF, re.I) for p in (
    r"\bINSERT\s+(?:IGNORE\s+)?INTO\s+", r"\bUPDATE\s+(?=\S+\s+(?:\w+\s+)?SET\b)", r"\bDELETE\s+FROM\s+",
    r"\bMERGE\s+INTO\s+", r"\bREPLACE\s+INTO\s+")]
READS = re.compile(r"\b(?<!DELETE )(?:FROM|JOIN)\s+" + TABLE_REF, re.I)
REPOSITORY = re.compile(r"\binterface\s+(\w+)\s+extends\s+\w*Repository\s*<\s*(\w+)")
JPA_ENTITY = re.compile(r"@(?:Entity|Table)\b(?:\s*\([^)]*\))?[\s\S]{0,300}?\bclass\s+(\w+)")
JPA_TABLE = re.compile(r'@Table\s*\([^)]*?name\s*=\s*"([^"]+)"[^)]*\)[\s\S]{0,300}?\bclass\s+(\w+)')
# one line at a time: a pattern spanning a class body backtracks without end
CLASS_LINE = re.compile(r"([ \t]*)class\s+(\w+)")
TABLENAME_LINE = re.compile(r"([ \t]+)__tablename__\s*=\s*[\"'](\w+)")
ORM_CALL = re.compile(r"\b(select|query|get|insert|update|delete|add)\s*\(\s*(\w+)")
READ_METHODS = re.compile(r"^(find|get|read|query|count|exists|search|stream)")
WRITE_METHODS = re.compile(r"^(save|delete|insert|update|remove)")


def looks_like_sql(text: str) -> bool:
    start = SQL_START.match(text)
    if not start:
        return False
    verb = start[1].lower()
    # "update the app" is a sentence; the statement needs its second keyword
    needs = {"update": r"\bset\b", "delete": r"\bfrom\b", "insert": r"\binto\b",
             "replace": r"\binto\b", "merge": r"\binto\b"}.get(verb)
    if needs:
        return re.search(needs, text, re.I) is not None
    if verb != "select" or start[1].isupper():
        return True
    # "Select a name from the list" is prose: lower-case queries must list real columns
    columns = re.split(r"(?i)\bfrom\b", text[start.end():], maxsplit=1)[0]
    while (flat := re.sub(r"\([^()]*\)", "", columns)) != columns:
        columns = flat
    return all(re.fullmatch(r"(?is)\s*(?:distinct\s+)?\S+(?:\s+as\s+\S+)?\s*", part) for part in columns.split(","))


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def strings(content: str, language: str):
    """(string literal body, line). Comments are skipped; pieces of one query are joined."""
    comment = COMMENTS.get(language, r"//[^\n]*|/\*[\s\S]*?\*/")
    text = line = end = None
    for match in re.finditer(f"(?P<comment>{comment})|(?P<string>{STRINGS})", content):
        if not (literal := match["string"]):
            continue
        quote = 3 if literal[:3] in ('"""', "'''") else 1
        if text is not None and JOINER.fullmatch(content, end, match.start()):
            text += literal[quote:-quote]
        else:
            if text is not None:
                yield text, line
            text, line = literal[quote:-quote], content.count("\n", 0, match.start()) + 1
        end = match.end()
    if text is not None:
        yield text, line


def _tablenames(content: str):
    """(class name, table) for each `__tablename__`: the nearest less-indented class owns it."""
    classes: list[tuple[int, str]] = []
    for line in content.split("\n"):
        if found := CLASS_LINE.match(line):
            depth = len(found[1])
            classes = [c for c in classes if c[0] < depth] + [(depth, found[2])]
        elif found := TABLENAME_LINE.match(line):
            depth = len(found[1])
            if owners := [name for indent, name in classes if indent < depth]:
                yield owners[-1], found[2]


def _entities(results: list[ParseResult], tables: dict) -> dict[str, str]:
    """Class name -> table, from ORM declarations."""
    entities = {}
    for result in results:
        content, language = result.file.content, result.file.language
        if language == "java":
            for name in JPA_ENTITY.findall(content):
                for guess in (_snake(name), name.lower(), _snake(name) + "s"):
                    if guess in tables:
                        entities[name] = guess
                        break
            for table, name in JPA_TABLE.findall(content):
                entities[name] = table_name(table)
        elif language == "python":
            for name, table in _tablenames(content):
                entities[name] = table.lower()
    return entities


def _owner(result: ParseResult, line: int) -> str | None:
    holding = [s for s in result.symbols if s.kind != "module" and (s.doc_start or s.start) <= line <= s.end]
    return min(holding, key=lambda s: s.end - s.start).id if holding else None


def find_access(results: list[ParseResult], tables: dict) -> list[dict]:
    """{table, mode, file, line, symbol_id, symbol} for tables the schema knows."""
    if not tables:
        return []
    entities = _entities(results, tables)
    repositories = {}
    for result in results:
        if result.file.language == "java":
            for name, entity in REPOSITORY.findall(result.file.content):
                if entity in entities:
                    repositories[name] = entities[entity]

    found: dict[tuple, dict] = {}
    for result in results:
        language = result.file.language
        if language in ("sql", "markdown", "manifest"):
            continue
        symbols = {s.id: s for s in result.symbols}

        def add(table, mode, line, symbol_id=None):
            symbol_id = symbol_id or _owner(result, line)
            if table not in tables:
                return
            name = symbols[symbol_id].qualname if symbol_id in symbols else "<module>"
            found[(table, mode, result.file.path, name)] = {
                "table": table, "mode": mode, "file": result.file.path, "line": line,
                "symbol_id": symbol_id, "symbol": name}

        for body, line in strings(result.file.content, language):
            if not looks_like_sql(body):
                continue
            written = [m for pattern in WRITES for m in pattern.finditer(body)]
            for match in written:
                add(table_name(match[1]), "write", line)
            for match in READS.finditer(body):
                raw = match[1].strip('"`')
                add(entities.get(raw, table_name(match[1])), "read", line)

        for call in result.calls:
            repository, _, method = call.target.rpartition(".")
            if repository in repositories:
                mode = "read" if READ_METHODS.match(method) else "write" if WRITE_METHODS.match(method) else None
                if mode:
                    add(repositories[repository], mode, call.line, call.caller_id)

        if language == "python" and entities:
            for number, text in enumerate(result.file.content.split("\n"), 1):
                code = text.split("#")[0]
                for verb, name in ORM_CALL.findall(code):
                    if name in entities:
                        add(entities[name], "read" if verb in ("select", "query", "get") else "write", number)
                for name in re.findall(r"\.add\(\s*(\w+)\(", code):
                    if name in entities:
                        add(entities[name], "write", number)
    return sorted(found.values(), key=lambda a: (a["table"], a["file"], a["line"]))
