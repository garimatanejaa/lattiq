"""Run a source's .sql files in order, in memory, to learn which tables exist now.

Only CREATE, ALTER, RENAME and DROP of tables are understood; nothing is executed."""
from __future__ import annotations

import re

NAME = r'((?:[\w"`\[\]]+\.)*[\w"`\[\]]+)'
CREATE = re.compile(rf"^CREATE\s+(?:(?:GLOBAL|LOCAL|TEMP|TEMPORARY|UNLOGGED)\s+)*TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{NAME}\s*(\(.*)?", re.I | re.S)
ALTER = re.compile(rf"^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?{NAME}\s+(.*)$", re.I | re.S)
DROP = re.compile(r"^DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?(.*?)(?:\s+(?:CASCADE|RESTRICT))?$", re.I | re.S)
RENAME = re.compile(rf"^RENAME\s+TABLE\s+{NAME}\s+TO\s+{NAME}", re.I)
CONSTRAINT = re.compile(r"^(PRIMARY|FOREIGN|UNIQUE|CONSTRAINT|CHECK|INDEX|KEY|EXCLUDE|FULLTEXT|SPATIAL|LIKE)\b", re.I)
# comments, quoted text and $$ bodies are matched first so a ';' inside them does not split
TOKEN = re.compile(r"--[^\n]*|/\*.*?\*/|'(?:[^']|'')*'|\"[^\"]*\"|\$(\w*)\$.*?\$\1\$|;", re.S)
ROLLBACK = re.compile(r"(\.down|\.rollback|_rollback|_down)\.sql$|(^|/)(rollback|down)/", re.I)


def table_name(raw: str) -> str:
    return re.sub(r'["`\[\]]', "", raw).split(".")[-1].lower()


def statements(text: str):
    """(statement without comments, first line, last line)."""
    pieces, start, last = [], 0, 0
    for match in TOKEN.finditer(text):
        token = match[0]
        if token.startswith(("--", "/*")):
            pieces.append(text[last : match.start()] + " " + "\n" * token.count("\n"))
            last = match.end()
        elif token == ";":
            pieces.append(text[last : match.start()])
            yield from _statement(text, "".join(pieces), start)
            pieces, start, last = [], match.end(), match.end()
    pieces.append(text[last:])
    yield from _statement(text, "".join(pieces), start)


def _statement(text: str, body: str, start: int):
    if clean := body.strip():
        first = text.count("\n", 0, start) + 1 + body[: len(body) - len(body.lstrip())].count("\n")
        yield clean, first, first + clean.count("\n")


def _split(body: str) -> list[str]:
    """Split on commas that are not inside brackets or quotes."""
    parts, depth, quote, current = [], 0, "", ""
    for char in body:
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"`":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(current)
            current = ""
            continue
        current += char
    return [p.strip() for p in (*parts, current) if p.strip()]


def _columns(body: str) -> list[dict]:
    depth, end = 0, len(body)
    for position, char in enumerate(body):
        depth += (char == "(") - (char == ")")
        if depth == 0:
            end = position
            break
    columns = []
    for part in _split(body[1:end]):
        if not CONSTRAINT.match(part):
            columns.append(_column(part))
    return columns


def _column(definition: str) -> dict:
    name, _, rest = definition.partition(" ")
    kind = re.match(r"\s*([\w ]+?(\([^)]*\))?)(?=\s+(NOT|NULL|DEFAULT|PRIMARY|REFERENCES|UNIQUE|CHECK|GENERATED|AUTO\w*|COLLATE|CONSTRAINT)\b|$)", rest, re.I)
    return {"name": re.sub(r'["`\[\]]', "", name).lower(), "type": (kind[1] if kind else rest).strip()[:60]}


def _alter(table: dict, actions: str, tables: dict) -> None:
    for action in _split(actions):
        words = action.split()
        if found := re.match(r"(?i)ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?(.*)", action, re.S):
            if not CONSTRAINT.match(found[1]):
                column = _column(found[1])
                if column["name"] not in [c["name"] for c in table["columns"]]:
                    table["columns"].append(column)
        elif found := re.match(r"(?i)DROP\s+(?:COLUMN\s+)?(?:IF\s+EXISTS\s+)?(\S+)", action):
            if not CONSTRAINT.match(found[1]) and words[1].upper() != "CONSTRAINT":
                table["columns"] = [c for c in table["columns"] if c["name"] != table_name(found[1])]
        elif found := re.match(r"(?i)RENAME\s+TO\s+(\S+)", action):
            new = table_name(found[1])
            tables[new] = tables.pop(table["name"])
            table["name"] = new
        elif found := re.match(r"(?i)RENAME\s+(?:COLUMN\s+)?(\S+)\s+TO\s+(\S+)", action):
            for column in table["columns"]:
                if column["name"] == table_name(found[1]):
                    column["name"] = table_name(found[2])


def order(path: str) -> list:
    """V2 before V10."""
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", path)]


def touched(statement: str) -> list[str]:
    """Table names a single statement creates, changes or removes."""
    if found := CREATE.match(statement) or ALTER.match(statement):
        return [table_name(found[1])]
    if found := DROP.match(statement):
        return [table_name(n) for n in found[1].split(",")]
    if found := RENAME.match(statement):
        return [table_name(found[1]), table_name(found[2])]
    return []


def replay(files: dict[str, str]) -> dict[str, dict]:
    """path -> text in; table name -> {name, columns, changes} out."""
    tables: dict[str, dict] = {}
    for path in sorted((p for p in files if not ROLLBACK.search(p)), key=order):
        for statement, first, last in statements(files[path]):
            change = {"file": path, "line": first, "end": last, "action": " ".join(statement.split())[:120]}
            if found := CREATE.match(statement):
                name = table_name(found[1])
                table = tables.setdefault(name, {"name": name, "columns": [], "changes": []})
                if not table["columns"] and found[2]:
                    table["columns"] = _columns(found[2])
                table["changes"].append(change)
            elif found := ALTER.match(statement):
                if table := tables.get(table_name(found[1])):
                    table["changes"].append(change)
                    _alter(table, found[2], tables)
            elif found := RENAME.match(statement):
                if table := tables.get(table_name(found[1])):
                    table["changes"].append(change)
                    _alter(table, f"RENAME TO {found[2]}", tables)
            elif found := DROP.match(statement):
                for name in found[1].split(","):
                    tables.pop(table_name(name), None)
    return tables
