"""Which file draws a screen, given the words visible on it."""
from __future__ import annotations

import json
import re
from collections import defaultdict

from starchart.model import TEST_PATH
from starchart.query.search import pick_sources
from starchart.schema.access import strings

UI_SUFFIXES = (".tsx", ".jsx", ".ts", ".js", ".dart", ".java")
JSX_TEXT = re.compile(r">([^<>{}]*[^<>{}\s][^<>{}]*)<")
PLACEHOLDER = re.compile(r"\$\{[^}]*\}|\$\w+|\{\{?[^{}]*\}?\}|%[sd]")
TEMPLATE_TAG = re.compile(r"\{%.*?%\}|\{\{.*?\}\}")
# `"key": "text"` or `key: 'text'`: the screen mentions the key, not the text
KEYED = re.compile(r"""^\s*["']?([A-Za-z_][\w.-]*)["']?\s*:\s*["'`]""")
MAX_TEXTS = 40
MAX_SCREENS = 10


def _normal(value: str) -> str:
    return " ".join(value.split()).lower()


def _literals(path: str, content: str):
    """(text, line) pairs that could be shown to a user."""
    language = "dart" if path.endswith(".dart") else "typescript"
    yield from strings(content, language)
    if path.endswith(".html"):  # {% tags %} and {{ values }} separate text like markup does
        content = TEMPLATE_TAG.sub("<>", f">{content}<")
    if path.endswith((".tsx", ".jsx", ".js", ".html")):
        for match in JSX_TEXT.finditer(content):
            yield match[1].strip(), content.count("\n", 0, match.start(1)) + 1


def _entries(content: str):
    """(dotted key, text) for every string in a JSON translation file."""
    try:
        stack = [("", json.loads(content))]
    except (ValueError, RecursionError):
        return
    while stack:
        key, value = stack.pop()
        if isinstance(value, dict):
            stack += [(f"{key}.{k}" if key else k, v) for k, v in value.items() if not k.startswith("@")]
        elif isinstance(value, str):
            yield key, value


def _shows(literal: str, wanted: str) -> bool:
    literal = _normal(literal)
    if wanted in literal:
        return True
    if not PLACEHOLDER.search(literal):
        return False
    pieces = PLACEHOLDER.split(literal)
    if sum(len(p.strip()) for p in pieces) < 4:  # all placeholder, would match anything
        return False
    return re.fullmatch(".*?".join(map(re.escape, pieces)), wanted) is not None


def find_screen(graph, sources, source: str, texts: list[str]) -> dict:
    wanted = {_normal(t): t for t in texts if len(t.strip()) >= 3}
    if not wanted or len(texts) > MAX_TEXTS:
        raise ValueError(f"give 1 to {MAX_TEXTS} texts of at least 3 characters, as seen on the screen")
    snapshot = pick_sources(graph, source)[source]
    handle = sources[source]
    files = {f.path: f.content for f in handle.files()
             if f.path.endswith(UI_SUFFIXES) and not TEST_PATH.search(f.path)}
    translations = {}
    for path, content in handle.translations():
        if path.endswith(".html"):
            files[path] = content
        else:
            translations[path] = content

    hits: dict[str, dict[str, int]] = defaultdict(dict)  # text -> path -> line
    keys: dict[str, set[str]] = defaultdict(set)  # text -> translation keys holding it
    for content in translations.values():
        for key, value in _entries(content):
            for text in wanted:
                if _shows(value, text):
                    keys[text].add(key)
    for path, content in files.items():
        lines = content.split("\n")
        for literal, line in _literals(path, content):
            for text in wanted:
                if not _shows(literal, text):
                    continue
                keyed = KEYED.match(lines[line - 1])
                if keyed:
                    keys[text].add(keyed[1])
                hits[text].setdefault(path, line)
    for text, names in keys.items():
        any_name = "|".join(map(re.escape, names))
        use = re.compile(rf"""(?:\.|["'])(?:{any_name})\b(?!\s*\()""")  # not a method call
        define = re.compile(rf"""^\s*["']?(?:{any_name})["']?\s*:""", re.M)
        definers = {p for p, c in files.items() if define.search(c)}
        users = {p for p, c in files.items() if p not in definers and use.search(c)}
        for path in users:
            hits[text][path] = next(n for n, line in enumerate(files[path].split("\n"), 1) if use.search(line))
        if users:  # the file holding the wording is not the screen
            for path in definers:
                hits[text].pop(path, None)

    scores: dict[str, float] = defaultdict(float)
    matched: dict[str, list] = defaultdict(list)
    for text, found in hits.items():
        for path, line in found.items():
            scores[path] += 1 + 1 / len(found)  # rare texts say more
            matched[path].append({"text": wanted[text], "line": line})

    symbols = graph.all_symbols(source, snapshot)
    screens = []
    for path in sorted(scores, key=lambda p: (-scores[p], p))[:MAX_SCREENS]:
        lines = [m["line"] for m in matched[path]]
        names = [s["qualname"] for s in symbols if s["path"] == path and s["kind"] != "module"
                 and any(s["start"] <= n <= s["end"] for n in lines)]
        screens.append({"path": path, "symbols": names[:5], "matched": sorted(matched[path], key=lambda m: m["line"])})
    return {"source": source, "screens": screens,
            "not_found": [original for text, original in wanted.items() if not hits.get(text)]}
