"""Package files become one searchable list of dependencies."""
from __future__ import annotations

import json
import re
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


def _key(ecosystem: str, name: str) -> str:
    if ecosystem == "py":  # Python treats these spellings as one package
        name = re.sub(r"[-_.]+", "-", name).lower()
    return f"{ecosystem}:{name}"


def _requirement_name(item: str) -> str | None:
    found = None if "://" in item else re.match(r"\s*(@?[A-Za-z0-9_./-]+)", item)
    return found[1] if found else None


def parse(file: SourceFile) -> ParseResult:
    result = ParseResult(file)
    name = file.path.rsplit("/", 1)[-1]
    read = {"package.json": _package_json, "pyproject.toml": _pyproject}.get(name, _requirements)
    title, groups = read(file.content)
    ecosystem = "npm" if name == "package.json" else "py"
    if own := title.split(" ")[0]:
        result.provides.append(_key(ecosystem, own))
    result.uses += [_key(ecosystem, found) for items in groups.values()
                    for item in items if (found := _requirement_name(item))]
    lines = [f"package {title.strip()}".strip()]
    for group, items in groups.items():
        if items:
            lines += [f"{group}:", *(f"- {item}" for item in items)]
    if len(lines) > 1:
        count = len(file.content.rstrip("\n").split("\n"))
        result.sections.append(Section(f"packages: {file.path}", 1, count, "\n".join(lines), kind="package"))
    return result
