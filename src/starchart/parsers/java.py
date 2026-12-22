from __future__ import annotations

import re

import tree_sitter_java
from tree_sitter import Language, Parser

from starchart.model import HttpCall, Import, ParseResult, RawCall, Route, SourceFile
from starchart.parsers.base import Builder, text, walk
from starchart.parsers.typed import NAME, typed_target
from starchart.parsers.urls import client_path

LANGUAGE = Language(tree_sitter_java.language())
TYPES = {"class_declaration", "interface_declaration", "enum_declaration", "record_declaration"}
MAPPINGS = {"GetMapping": "GET", "PostMapping": "POST", "PutMapping": "PUT", "PatchMapping": "PATCH",
            "DeleteMapping": "DELETE", "RequestMapping": "ALL"}
REST_TEMPLATE = {"getForObject": "GET", "getForEntity": "GET", "postForObject": "POST",
                 "postForEntity": "POST", "put": "PUT", "delete": "DELETE"}


def _annotations(node) -> dict:
    """name -> {argument: node}; a lone argument is called "value"."""
    found = {}
    modifiers = next((c for c in node.named_children if c.type == "modifiers"), None)
    for item in modifiers.named_children if modifiers else []:
        if item.type not in ("annotation", "marker_annotation"):
            continue
        arguments = item.child_by_field_name("arguments")
        values = {}
        for argument in arguments.named_children if arguments else []:
            if argument.type == "element_value_pair":
                values[text(argument.child_by_field_name("key"))] = argument.child_by_field_name("value")
            else:
                values["value"] = argument
        found[text(item.child_by_field_name("name")).split(".")[-1]] = values
    return found


def _strings(node) -> list[str]:
    if node is None:
        return []
    if node.type == "string_literal":
        return [text(node)[1:-1]]
    return [text(c)[1:-1] for c in node.named_children if c.type == "string_literal"]


def _mappings(annotations: dict):
    """(method, path) for each mapping annotation."""
    for name, method in MAPPINGS.items():
        if name not in annotations:
            continue
        values = annotations[name]
        if name == "RequestMapping" and "method" in values:
            method = re.findall(r"\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b", text(values["method"]))
            method = method[0] if method else "ALL"
        for path in _strings(values.get("value") or values.get("path")) or [""]:
            yield method, path


def _url(node) -> str | None:
    if node is None:
        return None
    if node.type == "string_literal":
        return text(node)[1:-1]
    if node.type == "binary_expression":
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        parts = [_url(left), _url(right)]
        return "".join("{}" if p is None else p for p in parts)
    return None


def _declared_types(node) -> dict[str, str]:
    """Variables declared under `node`, not looking inside nested classes."""
    types, stack = {}, list(node.named_children)
    while stack:
        item = stack.pop()
        if item.type in TYPES:
            continue
        if item.type in ("field_declaration", "local_variable_declaration", "formal_parameter"):
            kind = item.child_by_field_name("type")
            name = re.sub(r"<.*", "", text(kind))
            if item.type == "formal_parameter":
                types[text(item.child_by_field_name("name"))] = name
            for declarator in item.children_by_field_name("declarator"):
                actual = name
                value = declarator.child_by_field_name("value")
                if actual == "var" and value is not None and value.type == "object_creation_expression":
                    actual = re.sub(r"<.*", "", text(value.child_by_field_name("type")))
                if actual != "var":
                    types[text(declarator.child_by_field_name("name"))] = actual
        stack.extend(item.named_children)
    return types


def parse(file: SourceFile) -> ParseResult:
    root = Parser(LANGUAGE).parse(file.content.encode("utf-8")).root_node
    builder = Builder(file)
    result = builder.result
    if root.has_error:
        result.error = "syntax error; parsed what was readable"

    # (node, enclosing names, id of enclosing method, variable types, class facts)
    stack = [(root, (), None, {}, None)]
    while stack:
        node, scope, owner, types, klass = stack.pop()
        kind = node.type
        if kind == "import_declaration":
            module = text(node.named_children[0]) if node.named_children else ""
            last = module.rsplit(".", 1)[-1]
            if not text(node).rstrip(";").endswith("*"):
                result.imports.append(Import(last, module, last))
            continue
        if kind in TYPES:
            name = text(node.child_by_field_name("name"))
            qualname = ".".join((*scope, name))
            annotations = _annotations(node)
            builder.symbol(name, qualname, "class", node)
            parents = [node.child_by_field_name("superclass"), node.child_by_field_name("interfaces")]
            parents += [c for c in node.named_children if c.type == "extends_interfaces"]
            result.bases[qualname] = [text(n) for p in parents if p is not None
                                      for n in walk(p) if n.type == "type_identifier"]
            paths = [path for _, path in _mappings(annotations)]
            feign = "FeignClient" in annotations
            if not feign:
                result.routers[qualname] = paths[0] if paths else ""
            facts = {"name": qualname, "feign": feign, "prefix": paths[0] if paths else ""}
            body = node.child_by_field_name("body")
            if body is not None:
                stack.append((body, (*scope, name), None, {**types, **_declared_types(body)}, facts))
            continue
        if kind in ("method_declaration", "constructor_declaration"):
            name = text(node.child_by_field_name("name"))
            symbol = builder.symbol(name, ".".join((*scope, name)), "method", node)
            for method, path in _mappings(_annotations(node)):
                line = node.start_point[0] + 1
                if klass and klass["feign"]:  # the annotations describe a call to another service
                    url = klass["prefix"].rstrip("/") + "/" + path.lstrip("/")
                    if clean := client_path(re.sub(r"\{[^}]*\}", "{}", url)):
                        result.http.append(HttpCall(method, clean, url, line, symbol.id))
                elif klass:
                    result.routes.append(Route(method, path, klass["name"], symbol.id, True, line))
            stack.extend((c, (*scope, name), symbol.id, {**types, **_declared_types(node)}, klass)
                         for c in reversed(node.named_children) if c.type != "modifiers")
            continue
        target = typed = None
        if kind == "method_invocation":
            receiver = node.child_by_field_name("object")
            method = text(node.child_by_field_name("name"))
            target = method if receiver is None else f"{text(receiver)}.{method}"
            args = node.child_by_field_name("arguments").named_children
            simple = text(receiver).removeprefix("this.")
            if method in REST_TEMPLATE and args and types.get(simple, "").endswith("RestTemplate"):
                url = _url(args[0])
                if url and (clean := client_path(re.sub(r"\{[^}]*\}", "{}", url))):
                    result.http.append(HttpCall(REST_TEMPLATE[method], clean, url, node.start_point[0] + 1,
                                                owner or builder.module(root).id))
        elif kind == "object_creation_expression":
            target = re.sub(r"<.*", "", text(node.child_by_field_name("type")))
        if target and NAME.match(target):
            target, typed = typed_target(target, types)
            result.calls.append(RawCall(owner or builder.module(root).id, target, node.start_point[0] + 1, typed))
        stack.extend((child, scope, owner, types, klass) for child in reversed(node.named_children))
    return result
