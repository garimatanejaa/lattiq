"""A folder on disk. Only supported code, markdown and package files inside the root are ever read."""
from __future__ import annotations

import fnmatch
import hashlib
import os
import re
from pathlib import Path
from typing import Iterator

from starchart.config import ConfigError, SourceConfig
from starchart.model import SourceFile

LANGUAGES = {
    ".py": "python",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".md": "markdown", ".mdx": "markdown",
    ".java": "java", ".go": "go", ".dart": "dart",
    ".sql": "sql",
}
SKIP_DIRS = {".git", "node_modules", "dist", "build", ".venv", "venv", "__pycache__", ".next", "coverage",
             "vendor", "target", ".dart_tool", ".gradle"}
GENERATED = (".min.js", ".g.dart", ".freezed.dart", ".pb.go")
SECRET_PATTERNS = (".env*", "*.pem", "*.key", "*secret*.json", "*credential*.json")
MAX_BYTES = 1_000_000
MANIFESTS = ("package.json", "pyproject.toml", "requirements*.txt", "pom.xml", "build.gradle",
             "build.gradle.kts", "go.mod", "pubspec.yaml")
URL_CREDENTIALS = re.compile(r"(://)[^/@\s\"']+@")
# password = "x", token: 'x', <password>x</password> in build files
NAMED_CREDENTIALS = re.compile(
    r"""(?i)((?:password|passwd|token|secret|apikey|api_key)\w*(?:\s*[=:(]\s*|\s+)(["']))[^"'\n]+(?=\2)""")
XML_CREDENTIALS = re.compile(r"(?i)(<(password|passphrase|token|privateKey)>)[^<]+")


# IDENTIFIED BY 'x', PASSWORD 'x' in SQL scripts
SQL_CREDENTIALS = re.compile(r"(?i)((?:IDENTIFIED\s+BY|PASSWORD)\s*[=(]?\s*')[^']+(?=')")


def language_of(name: str) -> str | None:
    if any(fnmatch.fnmatch(name, pattern) for pattern in MANIFESTS):
        return "manifest"
    return LANGUAGES.get(Path(name).suffix)


def _load(path: Path) -> str:
    content = path.read_text(encoding="utf-8", errors="replace")
    if language_of(path.name) == "manifest":  # registry and git URLs can carry passwords
        content = URL_CREDENTIALS.sub(r"\1***@", content)
        content = NAMED_CREDENTIALS.sub(r"\1***", content)
        content = XML_CREDENTIALS.sub(r"\1***", content)
    elif language_of(path.name) == "sql":
        content = SQL_CREDENTIALS.sub(r"\1***", content)
    return content


TRANSLATION_DIRS = {"locales", "locale", "i18n", "l10n", "lang", "translations", "messages"}


class LocalSource:
    repo = ""  # set for GitHub sources

    def __init__(self, config: SourceConfig):
        self.name = config.name
        self.root = Path(config.path)
        self.exclude = config.exclude

    def _check_root(self) -> Path:
        if not self.root.is_dir():
            raise ConfigError(f"source {self.name}: folder not found: {self.root}")
        return self.root.resolve()

    def _excluded(self, rel: str) -> bool:
        parts = rel.split("/")
        if any(part in SKIP_DIRS for part in parts[:-1]):
            return True
        name = parts[-1]
        if name.endswith(GENERATED) or any(fnmatch.fnmatch(name.lower(), p) for p in SECRET_PATTERNS):
            return True
        for pattern in self.exclude:
            bare = pattern.removesuffix("/**").rstrip("/")
            if fnmatch.fnmatch(rel, pattern) or rel == bare or rel.startswith(bare + "/"):
                return True
        return False

    def _allowed(self, path: Path, rel: str) -> bool:
        return (
            language_of(path.name) is not None
            and not self._excluded(rel)
            and not path.is_symlink()
            and path.is_file()
            and path.stat().st_size <= MAX_BYTES
        )

    def sync(self) -> None:
        """Bring the folder up to date. A local folder already is."""

    def files(self) -> Iterator[SourceFile]:
        root = self._check_root()
        for folder, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(names):
                path = Path(folder) / name
                rel = path.relative_to(root).as_posix()
                if not self._allowed(path, rel):
                    continue
                content = _load(path)
                yield SourceFile(
                    source=self.name,
                    path=rel,
                    language=language_of(path.name),
                    content=content,
                    hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
                )

    def translations(self) -> Iterator[tuple[str, str]]:
        """(path, content) of UI files that are not indexed: HTML, *.arb, JSON in a locale folder."""
        root = self._check_root()
        for folder, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(names):
                path = Path(folder) / name
                rel = path.relative_to(root).as_posix()
                wanted = name.endswith((".arb", ".html")) or (
                    name.endswith(".json") and TRANSLATION_DIRS & set(rel.lower().split("/")[:-1]))
                if wanted and not self._excluded(rel) and not path.is_symlink() and path.stat().st_size <= MAX_BYTES:
                    yield rel, path.read_text(encoding="utf-8", errors="replace")

    def read(self, rel: str, start: int, end: int) -> str:
        root = self._check_root()
        candidate = root / rel
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root):
            raise ValueError(f"path is outside the source: {rel}")
        clean = resolved.relative_to(root).as_posix()
        # resolve() must not have moved the path: that would mean a symlink or "..".
        if clean != rel or not self._allowed(candidate, clean):
            raise ValueError(f"file is not available: {rel}")
        lines = _load(candidate).splitlines()
        return "\n".join(lines[max(start, 1) - 1 : max(end, 0)])

    def revision(self) -> str:
        """Git commit if the folder is a repo, else empty."""
        head = self.root / ".git" / "HEAD"
        if not head.is_file():
            return ""
        value = head.read_text().strip()
        if not value.startswith("ref: "):
            return value[:12]
        ref = self.root / ".git" / value[5:]
        return ref.read_text().strip()[:12] if ref.is_file() else ""
