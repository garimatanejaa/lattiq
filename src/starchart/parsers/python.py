from __future__ import annotations

import tree_sitter_python
from tree_sitter import Language, Parser

from starchart.model import HttpCall, Import, Mount, ParseResult, RawCall, Route, SourceFile
from starchart.parsers.base import Builder, text
from starchart.parsers.urls import CLIENT_NAMES, client_path

LANGUAGE = Language(tree_sitter_python.language())
HTTP = {"get", "post", "put", "patch", "delete", "head", "options"}


def _string(node) -> str | None:
    if node is None or node.type != "string":
        return None
    return "".join(text(c) for c in node.named_children if c.type == "string_content")


def _url(node) -> str | None:
    """A string or f-string, with `{}` for each filled-in part."""
    if node is None or node.type != "string":
        return None
    return "".join("{}" if c.type == "interpolation" else text(c)
                   for c in node.named_children if c.type in ("string_content", "interpolation"))


def _http_call(call, target: str, caller_id: str, result: ParseResult) -> None:
    receiver, _, method = target.rpartition(".")
    if method not in HTTP or not CLIENT_NAMES.search(receiver) or receiver.split(".")[-1] in result.routers:
        return
    positional, keywords = _arguments(call)
    url = _url(positional[0] if positional else keywords.get("url"))
    if url is not None and (path := client_path(url)):
        result.http.append(HttpCall(method.upper(), path, url, call.start_point[0] + 1, caller_id))


def _docstring(node) -> str:
    body = node.child_by_field_name("body")
    first = body.named_children[0] if body is not None and body.named_children else None
    if first is not None and first.type == "expression_statement" and first.named_children:
        first = first.named_children[0]
    return _string(first) or ""


def _arguments(call):
    args = call.child_by_field_name("arguments")
    positional, keywords = [], {}
    for child in args.named_children if args else []:
        if child.type == "keyword_argument":
            keywords[text(child.child_by_field_name("name"))] = child.child_by_field_name("value")
        elif child.type != "comment":
            positional.append(child)
    return positional, keywords


def _imports(node, result: ParseResult) -> None:
    if node.type == "import_statement":
        for item in node.children_by_field_name("name"):
            if item.type == "aliased_import":
                module = text(item.child_by_field_name("name"))
                local = text(item.child_by_field_name("alias"))
            else:
                module = local = text(item)
            result.imports.append(Import(local, module, None))
        return
    module = text(node.child_by_field_name("module_name"))
    for item in node.children_by_field_name("name"):
        if item.type == "aliased_import":
            name = text(item.child_by_field_name("name"))
            local = text(item.child_by_field_name("alias"))
        else:
            name = local = text(item)
        result.imports.append(Import(local, module, name))


def _assignment(node, result: ParseResult) -> None:
    left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
    if left is None or right is None or right.type != "call" or left.type != "identifier":
        return
    factory = text(right.child_by_field_name("function")).split(".")[-1]
    if factory in {"FastAPI", "APIRouter"}:
        prefix = _string(_arguments(right)[1].get("prefix")) or ""
        result.routers[text(left)] = prefix


def _include_router(call, result: ParseResult) -> None:
    function = call.child_by_field_name("function")
    if function.type != "attribute" or text(function.child_by_field_name("attribute")) != "include_router":
        return
    positional, keywords = _arguments(call)
    if positional:
        result.mounts.append(Mount(
            parent=text(function.child_by_field_name("object")),
            child=text(positional[0]),
            prefix=_string(keywords.get("prefix")) or "",
        ))


def _routes(decorator, symbol_id: str, result: ParseResult) -> None:
    call = decorator.named_children[0]
    if call.type != "call":
        return
    function = call.child_by_field_name("function")
    if function.type != "attribute":
        return
    method = text(function.child_by_field_name("attribute"))
    if method not in HTTP:
        return
    positional, keywords = _arguments(call)
    path = _string(positional[0] if positional else keywords.get("path"))
    if path is None or (path and not path.startswith("/")):
        return
    result.routes.append(Route(
        method=method.upper(), path=path, router=text(function.child_by_field_name("object")),
        handler=symbol_id, handler_is_id=True, line=decorator.start_point[0] + 1,
    ))


def parse(file: SourceFile) -> ParseResult:
    root = Parser(LANGUAGE).parse(file.content.encode("utf-8")).root_node
    builder = Builder(file)
    result = builder.result
    if root.has_error:
        result.error = "syntax error; parsed what was readable"

    # (node, enclosing names, enclosing kind, id of enclosing function)
    stack = [(root, (), None, None)]
    while stack:
        node, scope, scope_kind, owner = stack.pop()
        kind = node.type
        if kind in ("import_statement", "import_from_statement"):
            _imports(node, result)
            continue
        if kind == "assignment":
            _assignment(node, result)
        if kind in ("function_definition", "class_definition"):
            name = text(node.child_by_field_name("name"))
            qualname = ".".join((*scope, name))
            is_class = kind == "class_definition"
            symbol_kind = "class" if is_class else "method" if scope_kind == "class" else "function"
            decorated = node.parent if node.parent is not None and node.parent.type == "decorated_definition" else None
            symbol = builder.symbol(name, qualname, symbol_kind, node, decorated, _docstring(node))
            if decorated is not None:
                for child in decorated.named_children:
                    if child.type == "decorator":
                        _routes(child, symbol.id, result)
            body = node.child_by_field_name("body")
            if body is not None:
                stack.append((body, (*scope, name), "class" if is_class else "function",
                              owner if is_class else symbol.id))
            continue
        if kind == "call":
            _include_router(node, result)
            target = text(node.child_by_field_name("function"))
            if target.replace(".", "").replace("_", "").isalnum():
                caller = owner or builder.module(root).id
                result.calls.append(RawCall(caller, target, node.start_point[0] + 1))
                _http_call(node, target, caller, result)
        if kind == "decorator":
            continue
        stack.extend((child, scope, scope_kind, owner) for child in reversed(node.named_children))
    return result
