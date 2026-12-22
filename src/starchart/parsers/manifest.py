"""Package files become one searchable list of dependencies."""
from __future__ import annotations

import json
import tomllib

from starchart.model import ParseResult, Section, SourceFile


def _package_json(text: str) -> tuple[str, dict[str, list[str]]]:
    data = json.loads(text)
    groups = {
        key: [f"{name} {version}" for name, version in data.get(key, {}).items()]
        for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
    }
    return f"{data.get('name', '')} {data.get('version', '')}", groups


def _pyproject(text: str) -> tuple[str, dict[str, list[str]]]:
    data = tomllib.loads(text)
    project = data.get("project", {})
    groups = {"dependencies": list(project.get("dependencies", []))}
    for name, items in project.get("optional-dependencies", {}).items():
        groups[f"optional: {name}"] = list(items)
    poetry = data.get("tool", {}).get("poetry", {})
    groups["poetry dependencies"] = [f"{k} {v}" for k, v in poetry.get("dependencies", {}).items()]
    return f"{project.get('name') or poetry.get('name', '')} {project.get('version', '')}", groups


def _requirements(text: str) -> tuple[str, dict[str, list[str]]]:
    lines = (line.split(" #")[0].strip() for line in text.split("\n"))
    return "", {"dependencies": [x for x in lines if x and not x.startswith(("#", "-"))]}


def parse(file: SourceFile) -> ParseResult:
    result = ParseResult(file)
    name = file.path.rsplit("/", 1)[-1]
    read = {"package.json": _package_json, "pyproject.toml": _pyproject}.get(name, _requirements)
    title, groups = read(file.content)
    lines = [f"package {title.strip()}".strip()]
    for group, items in groups.items():
        if items:
            lines += [f"{group}:", *(f"- {item}" for item in items)]
    if len(lines) > 1:
        count = len(file.content.rstrip("\n").split("\n"))
        result.sections.append(Section(f"packages: {file.path}", 1, count, "\n".join(lines), kind="package"))
    return result
