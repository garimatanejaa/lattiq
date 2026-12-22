from __future__ import annotations

import re

import tree_sitter_dart_orchard
from tree_sitter import Language, Parser

from starchart.model import HttpCall, Import, ParseResult, RawCall, SourceFile
from starchart.parsers.base import Builder, text, walk
from starchart.parsers.typed import NAME, typed_target
from starchart.parsers.urls import CLIENT_NAMES, client_path

LANGUAGE = Language(tree_sitter_dart_orchard.language())
TYPES = {"class_definition", "mixin_declaration", "enum_declaration", "extension_declaration"}
VERBS = {"get", "post", "put", "patch", "delete", "head"}


def _url(node) -> str | None:
    """A string, or Uri.parse(string), with `{}` for each interpolation."""
    if node is None:
        return None
    if node.type == "method_invocation" and text(node.child_by_field_name("function")) == "Uri.parse":
        found = [n for n in walk(node) if n.type == "string_literal"]
        return _url(found[0]) if found else None
    if node.type != "string_literal":
        return None
    return re.sub(r"\$\{[^}]*\}|\$\w+", "{}", text(node).lstrip("r").strip("'\""))


def _declared_types(node) -> dict[str, str]:
    types, stack = {}, list(node.named_children)
    while stack:
        item = stack.pop()
        if item.type in TYPES:
            continue
        kind = next((c for c in item.named_children if c.type == "type_identifier"), None)
        if kind is not None and item.type == "formal_parameter":
            name = item.child_by_field_name("name")
            if name is not None:
                types[text(name)] = text(kind)
        elif kind is not None and item.type in ("declaration", "initialized_variable_definition",
                                                "local_variable_declaration"):
            for child in walk(item):
                if child.type == "initialized_identifier" and child.named_children:
                    types[text(child.named_children[0])] = text(kind)
                elif child.type == "initialized_variable_definition" and child.child_by_field_name("name"):
                    types[text(child.child_by_field_name("name"))] = text(kind)
        stack.extend(item.named_children)
    return types


def _name_of(node) -> str:
    """Name of a function, method, getter, setter or constructor declaration."""
    signature = node.child_by_field_name("signature")
    for item in walk(signature if signature is not None else node):
        if item.child_by_field_name("name") is not None:
            return text(item.child_by_field_name("name"))
    return ""


def parse(file: SourceFile) -> ParseResult:
    root = Parser(LANGUAGE).parse(file.content.encode("utf-8")).root_node
    builder = Builder(file)
    result = builder.result
    if root.has_error:
        result.error = "syntax error; parsed what was readable"

    stack = [(root, (), None, {})]
    while stack:
        node, scope, owner, types = stack.pop()
        kind = node.type
        if kind == "import_or_export":
            uri = next((text(n)[1:-1] for n in walk(node) if n.type == "string_literal"), None)
            if uri:
                spec = next((n for n in walk(node) if n.type == "import_specification"), None)
                alias = next((text(c) for c in spec.named_children if c.type == "identifier"), "") if spec else ""
                result.imports.append(Import(alias, uri, None))
            continue
        if kind in TYPES:
            name = text(node.child_by_field_name("name"))
            builder.symbol(name, ".".join((*scope, name)), "class", node)
            parents = [c for c in node.named_children if c.type in ("superclass", "interfaces", "mixins")]
            result.bases[".".join((*scope, name))] = [
                text(n) for p in parents for n in walk(p) if n.type == "type_identifier"]
            body = node.child_by_field_name("body")
            if body is not None:
                stack.append((body, (*scope, name), None, {**types, **_declared_types(body)}))
            continue
        if kind in ("function_declaration", "method_declaration") and (name := _name_of(node)):
            method = kind == "method_declaration"
            symbol = builder.symbol(name, ".".join((*scope, name)), "method" if method else "function", node)
            stack.extend((c, (*scope, name), symbol.id, {**types, **_declared_types(node)})
                         for c in reversed(node.named_children))
            continue
        target = None
        if kind == "method_invocation":
            target = text(node.child_by_field_name("function")).replace("?.", ".")
            receiver, _, verb = target.rpartition(".")
            arguments = node.child_by_field_name("arguments")
            first = next((n for n in walk(arguments) if n.type == "argument"), None) if arguments else None
            if verb in VERBS and receiver and (CLIENT_NAMES.search(receiver) or receiver == "dio") and first:
                url = _url(first.named_children[0]) if first.named_children else None
                if url and (path := client_path(url)):
                    result.http.append(HttpCall(verb.upper(), path, url, node.start_point[0] + 1,
                                                owner or builder.module(root).id))
        elif kind == "new_expression":
            found = next((c for c in node.named_children if c.type == "type_identifier"), None)
            target = text(found) if found else None
        if target and NAME.match(target):
            target, typed = typed_target(target, types)
            result.calls.append(RawCall(owner or builder.module(root).id, target, node.start_point[0] + 1, typed))
        stack.extend((child, scope, owner, types) for child in reversed(node.named_children))
    return result
