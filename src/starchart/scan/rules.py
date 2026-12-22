"""Pattern checks for common security mistakes. A hint list, not a full scanner."""
from __future__ import annotations

import re

from starchart.model import TEST_PATH
from starchart.query.search import pick_sources
from starchart.schema.access import looks_like_sql

SCANNED = {"python", "javascript", "typescript", "tsx", "java", "go", "dart", "manifest", "sql"}
MAX_FINDINGS = 300
KNOWN_KEYS = re.compile(
    r"AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{36}|github_pat_\w{40,}|sk-[A-Za-z0-9_-]{32,}"
    r"|xox[abprs]-[A-Za-z0-9-]{20,}|AIza[0-9A-Za-z_-]{35}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")
NAMED_SECRET = re.compile(
    r"""(?i)\b\w*(?:password|passwd|secret|api_?key|access_?token|private_?key)\w*["']?\s*(?::=|=|:)\s*(["'])([^"'\s]{8,})\1""")
PLACEHOLDER = re.compile(r"(?i)change.?me|example|dummy|test|xxx|\*\*\*|^<.*>$|\$\{|\{\{|your[_-]|password|secret|token|^[A-Z_]+$")

# (rule, severity, message, pattern)
LINE_RULES = [
    ("tls-off", "high", "certificate checking is switched off",
     re.compile(r"verify\s*=\s*False|rejectUnauthorized\s*:\s*false|InsecureSkipVerify\s*:\s*true|badCertificateCallback\s*=|NODE_TLS_REJECT_UNAUTHORIZED")),
    ("shell", "medium", "runs through a shell; input in the command can run other commands",
     re.compile(r"shell\s*=\s*True|\bshell\s*:\s*true|runInShell\s*:\s*true|os\.system\(|os\.popen\("
                r"|\bexecSync\(\s*`[^`]*\$\{|\bexec\(\s*`[^`]*\$\{"
                r"""|["'](?:/bin/)?(?:ba|z)?sh["']\s*,\s*\[?\s*["']-c["']""")),
    ("eval", "medium", "evaluates text as code", re.compile(r"(?<![\w.])eval\(|new Function\(")),
    ("unsafe-load", "medium", "loading untrusted data this way can run code",
     re.compile(r"pickle\.loads?\(|yaml\.load\((?![^)]*Safe)|yaml\.unsafe_load\(")),
    ("raw-html", "low", "inserts raw HTML; check the content is escaped",
     re.compile(r"dangerouslySetInnerHTML|\.innerHTML\s*=")),
]
SEVERITY = {"high": 0, "medium": 1, "low": 2}
COMMENTS = re.compile(r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)|(\#[^\n]*)|(//[^\n]*|/\*[\s\S]*?\*/)""")
STRING = re.compile(r"""([fF])?(["'`])((?:\\.|(?!\2)[^\\\n])*)\2""")


def _without_comments(content: str, language: str) -> str:
    """Comments blanked, line numbers kept. `#` starts one only in Python."""
    def blank(match):
        if match[1] or (match[2] and language != "python") or (match[3] and language == "python"):
            return match[0]
        return "\n" * match[0].count("\n")

    return COMMENTS.sub(blank, content)


def _built_sql(line: str) -> bool:
    """A query with values pasted into it rather than passed separately."""
    for match in STRING.finditer(line):
        prefix, quote, body = match.groups()
        if not looks_like_sql(body):
            continue
        interpolated = (prefix and "{" in body) or (quote == "`" and "${" in body)
        joined = re.match(r"\s*\+\s*[A-Za-z_]", line[match.end():])
        if interpolated or joined or re.match(r"\s*(%|\.format\()\s*[\w(]", line[match.end():]):
            return True
    return False


def _check(line: str, language: str):
    if KNOWN_KEYS.search(line):
        yield "secret", "high", "looks like a real key or token"
    elif (found := NAMED_SECRET.search(line)) and not PLACEHOLDER.search(found[2]):
        yield "secret", "high", "a secret value is written in the code"
    if language in ("manifest", "sql"):
        return
    for rule, severity, message, pattern in LINE_RULES:
        if pattern.search(line):
            yield rule, severity, message
    if _built_sql(line):
        yield "sql-built", "high", "SQL built by joining text; pass values as parameters"


def scan(graph, sources, source: str, include_tests: bool = False) -> dict:
    snapshot = pick_sources(graph, source)[source]
    symbols: dict[str, list] = {}
    for symbol in graph.all_symbols(source, snapshot):
        if symbol["kind"] != "module":
            symbols.setdefault(symbol["path"], []).append(symbol)

    findings = []
    for file in sources[source].files():
        if file.language not in SCANNED or (not include_tests and TEST_PATH.search(file.path)):
            continue
        code = _without_comments(file.content, file.language)
        for number, line in enumerate(code.split("\n"), 1):
            if len(line) > 2000:
                continue  # generated or minified
            for rule, severity, message in _check(line, file.language):
                holding = [s for s in symbols.get(file.path, []) if s["start"] <= number <= s["end"]]
                inner = min(holding, key=lambda s: s["end"] - s["start"]) if holding else None
                findings.append({"rule": rule, "severity": severity, "message": message, "path": file.path,
                                 "line": number, "symbol": inner["qualname"] if inner else None})
    findings.sort(key=lambda f: (SEVERITY[f["severity"]], f["path"], f["line"]))
    return {"source": source, "findings": findings[:MAX_FINDINGS], "total": len(findings),
            "note": "pattern checks only: confirm each in the code; no finding does not mean safe"}
