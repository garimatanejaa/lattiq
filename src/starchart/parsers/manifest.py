"""Package files become one searchable list of dependencies."""
from __future__ import annotations

import json
import re
import tomllib
import xml.etree.ElementTree as ElementTree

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


def _pom(text: str) -> tuple[str, dict]:
    if "<!DOCTYPE" in text:  # no entity tricks
        raise ValueError("pom.xml with a DOCTYPE is not read")
    root = ElementTree.fromstring(text)
    space = root.tag[: root.tag.index("}") + 1] if root.tag.startswith("{") else ""

    def value(node, name):
        return (node.findtext(space + name) or "").strip() if node is not None else ""

    artifact = value(root, "artifactId")
    group = value(root, "groupId") or value(root.find(space + "parent"), "groupId")
    deps = [f"{value(d, 'groupId')}:{value(d, 'artifactId')} {value(d, 'version')}".strip()
            for d in root.iter(space + "dependency")]
    return f"{group}:{artifact} {value(root, 'version')}" if artifact else "", {"dependencies": deps}


def _gradle(text: str) -> tuple[str, dict]:
    found = re.findall(r"""(?m)^\s*\w*(?:implementation|api|compileOnly|runtimeOnly|Implementation)\s*\(?\s*["']([^"':$]+:[^"':$]+)(?::([^"']*))?["']""", text)
    return "", {"dependencies": [f"{name} {version}".strip() for name, version in found]}


def _go_mod(text: str) -> tuple[str, dict]:
    module = re.search(r"(?m)^module\s+(\S+)", text)
    lines = re.findall(r"(?m)^(?:require\s+|\t)([\w.-]+\.\w+/\S+)\s+(v\S+)", text)
    return module[1] if module else "", {"dependencies": [f"{n} {v}" for n, v in lines]}


def _pubspec(text: str) -> tuple[str, dict]:
    name, groups, section = "", {"dependencies": [], "dev_dependencies": []}, None
    for line in text.split("\n"):
        if match := re.match(r"^([\w]+):\s*(.*)$", line):
            section = match[1]
            if section == "name":
                name = match[2].strip()
        elif section in groups and (match := re.match(r"^  ([\w]+):\s*(.*)$", line)):
            groups[section].append(f"{match[1]} {match[2]}".strip())
    return name, groups


def _key(ecosystem: str, name: str) -> str:
    if ecosystem == "py":  # Python treats these spellings as one package
        name = re.sub(r"[-_.]+", "-", name).lower()
    return f"{ecosystem}:{name}"


def _requirement_name(item: str, ecosystem: str) -> str | None:
    if "://" in item:
        return None
    if ecosystem == "mvn":
        return item.split(" ")[0]
    found = re.match(r"\s*(@?[A-Za-z0-9_./-]+)", item)
    return found[1] if found else None


READERS = {"package.json": ("npm", _package_json), "pyproject.toml": ("py", _pyproject),
           "pom.xml": ("mvn", _pom), "build.gradle": ("mvn", _gradle), "build.gradle.kts": ("mvn", _gradle),
           "go.mod": ("go", _go_mod), "pubspec.yaml": ("pub", _pubspec)}


def parse(file: SourceFile) -> ParseResult:
    result = ParseResult(file)
    ecosystem, read = READERS.get(file.path.rsplit("/", 1)[-1], ("py", _requirements))
    title, groups = read(file.content)
    if own := title.split(" ")[0]:
        result.provides.append(_key(ecosystem, own))
    result.uses += [_key(ecosystem, found) for items in groups.values()
                    for item in items if (found := _requirement_name(item, ecosystem))]
    lines = [f"package {title.strip()}".strip()]
    for group, items in groups.items():
        if items:
            lines += [f"{group}:", *(f"- {item}" for item in items)]
    if len(lines) > 1:
        count = len(file.content.rstrip("\n").split("\n"))
        result.sections.append(Section(f"packages: {file.path}", 1, count, "\n".join(lines), kind="package"))
    return result
