"""JavaScript, TypeScript and TSX."""
from __future__ import annotations

import re

import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Parser

from starchart.model import HttpCall, Import, Mount, ParseResult, RawCall, Route, SourceFile
from starchart.parsers.base import Builder, text, walk
from starchart.parsers.urls import CLIENT_NAMES, client_path

LANGUAGES = {
    "javascript": Language(tree_sitter_javascript.language()),
    "typescript": Language(tree_sitter_typescript.language_typescript()),
    "tsx": Language(tree_sitter_typescript.language_tsx()),
}
HTTP = {"get", "post", "put", "patch", "delete", "head", "options", "all"}
FUNCTION_VALUES = {"arrow_function", "function_expression", "function", "generator_function"}
CALLEE = re.compile(r"^[A-Za-z_$#][\w$#]*(\??\.[A-Za-z_$#][\w$#]*)*$")


def _string(node) -> str | None:
    if node is None:
        return None
    if node.type == "string":
        return text(node)[1:-1]
    if node.type == "template_string" and "${" not in text(node):
        return text(node)[1:-1]
    return None


def _args(call) -> list:
    args = call.child_by_field_name("arguments")
    return [c for c in args.named_children if c.type != "comment"] if args else []


def _url(node) -> str | None:
    if node is None or node.type not in ("string", "template_string"):
        return None
    return re.sub(r"\$\{[^}]*\}", "{}", text(node)[1:-1])


def _method_option(node) -> str:
    """The `method` of a fetch options object; GET when absent."""
    for pair in node.named_children if node is not None and node.type == "object" else []:
        if pair.type == "pair" and text(pair.child_by_field_name("key")).strip("'\"") == "method":
            return (_string(pair.child_by_field_name("value")) or "").upper()
    return "GET"


def _http_call(call, target: str, caller_id: str, result: ParseResult) -> None:
    args = _args(call)
    if not args or any(a.type in FUNCTION_VALUES for a in args[1:]):
        return  # a handler argument means this declares a route
    if target == "fetch":
        method = _method_option(args[1] if len(args) > 1 else None)
    else:
        receiver, _, name = target.rpartition(".")
        if name not in HTTP - {"all"} or not CLIENT_NAMES.search(receiver) or receiver in result.routers:
            return
        method = name.upper()
    url = _url(args[0])
    if method and url is not None and (path := client_path(url)):
        result.http.append(HttpCall(method, path, url, call.start_point[0] + 1, caller_id))


def _require(node) -> str | None:
    if node is None or node.type != "call_expression":
        return None
    if text(node.child_by_field_name("function")) != "require":
        return None
    args = _args(node)
    return _string(args[0]) if args else None


def _es_imports(node, result: ParseResult) -> None:
    module = _string(node.child_by_field_name("source"))
    if module is None:
        return
    for clause in (c for c in node.named_children if c.type == "import_clause"):
        for item in clause.named_children:
            if item.type == "identifier":
                result.imports.append(Import(text(item), module, "default"))
            elif item.type == "namespace_import":
                result.imports.append(Import(text(item.named_children[-1]), module, None))
            else:
                for spec in item.named_children:
                    name = text(spec.child_by_field_name("name"))
                    alias = spec.child_by_field_name("alias")
                    result.imports.append(Import(text(alias) or name, module, name))


def _variable(node, result: ParseResult) -> None:
    """require() imports and express app / router variables."""
    target, value = node.child_by_field_name("name"), node.child_by_field_name("value")
    if target is None or value is None:
        return
    module = _require(value)
    if module is not None:
        if target.type == "identifier":
            result.imports.append(Import(text(target), module, None))
        elif target.type == "object_pattern":
            for item in target.named_children:
                if item.type == "pair_pattern":
                    result.imports.append(Import(text(item.child_by_field_name("value")), module,
                                                 text(item.child_by_field_name("key"))))
                else:
                    result.imports.append(Import(text(item), module, text(item)))
        return
    if value.type == "call_expression" and target.type == "identifier":
        factory = text(value.child_by_field_name("function"))
        if factory in {"express", "Router", "express.Router"}:
            result.routers[text(target)] = ""


def parse(file: SourceFile) -> ParseResult:
    root = Parser(LANGUAGES[file.language]).parse(file.content.encode("utf-8")).root_node
    builder = Builder(file)
    result = builder.result
    if root.has_error:
        result.error = "syntax error; parsed what was readable"

    # Imports and routers first: routes may appear before them in odd files.
    for node in walk(root):
        if node.type == "import_statement":
            _es_imports(node, result)
        elif node.type == "variable_declarator":
            _variable(node, result)

    inline: dict[int, str] = {}  # node id of an inline handler -> symbol id

    def route(call) -> None:
        function = call.child_by_field_name("function")
        if function.type != "member_expression":
            return
        receiver = text(function.child_by_field_name("object"))
        method = text(function.child_by_field_name("property"))
        args = _args(call)
        if receiver not in result.routers or not args:
            return
        path = _string(args[0])
        if method == "use":
            prefix = path or ""
            for arg in args[1 if path is not None else 0:]:
                if arg.type in ("identifier", "member_expression"):
                    result.mounts.append(Mount(receiver, text(arg), prefix))
            return
        if method not in HTTP or path is None or not path.startswith("/") or len(args) < 2:
            return
        handler, line = args[-1], call.start_point[0] + 1
        if handler.type in FUNCTION_VALUES:
            name = f"{method.upper()} {path}"
            symbol = builder.symbol(name, name, "function", handler)
            inline[handler.id] = symbol.id
            result.routes.append(Route(method.upper(), path, receiver, symbol.id, True, line))
        else:
            result.routes.append(Route(method.upper(), path, receiver, text(handler), False, line))

    stack = [(root, (), None)]
    while stack:
        node, scope, owner = stack.pop()
        kind = node.type
        name, body, symbol_kind = None, node, "function"
        if kind in ("function_declaration", "generator_function_declaration"):
            name = text(node.child_by_field_name("name"))
        elif kind in ("class_declaration", "abstract_class_declaration"):
            name, symbol_kind = text(node.child_by_field_name("name")), "class"
        elif kind == "method_definition":
            name, symbol_kind = text(node.child_by_field_name("name")), "method"
        elif kind in ("variable_declarator", "public_field_definition", "field_definition"):
            value = node.child_by_field_name("value")
            target = node.child_by_field_name("name") or node.child_by_field_name("property")
            if value is not None and value.type in FUNCTION_VALUES and target is not None:
                name, body = text(target), value
                symbol_kind = "function" if kind == "variable_declarator" else "method"
        if name:
            symbol = builder.symbol(name, ".".join((*scope, name)), symbol_kind, node)
            scope = (*scope, name)
            if symbol_kind != "class":
                owner = symbol.id
            stack.extend((child, scope, owner) for child in reversed(body.named_children))
            continue
        owner = inline.get(node.id, owner)
        if kind in ("call_expression", "new_expression"):
            field = "constructor" if kind == "new_expression" else "function"
            target = text(node.child_by_field_name(field))
            if kind == "call_expression":
                route(node)
            if target != "require" and CALLEE.match(target):
                caller = owner or builder.module(root).id
                result.calls.append(RawCall(caller, target.replace("?.", "."), node.start_point[0] + 1))
                if kind == "call_expression":
                    _http_call(node, target.replace("?.", "."), caller, result)
        elif kind in ("jsx_opening_element", "jsx_self_closing_element"):
            tag = text(node.child_by_field_name("name"))
            if tag[:1].isupper():
                result.calls.append(RawCall(owner or builder.module(root).id, tag, node.start_point[0] + 1))
        stack.extend((child, scope, owner) for child in reversed(node.named_children))
    return result
