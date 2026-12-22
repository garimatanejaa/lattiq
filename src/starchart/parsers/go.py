from __future__ import annotations

import re

import tree_sitter_go
from tree_sitter import Language, Parser

from starchart.model import HttpCall, Import, Mount, ParseResult, RawCall, Route, SourceFile
from starchart.parsers.base import Builder, text, walk
from starchart.parsers.typed import NAME, typed_target
from starchart.parsers.urls import CLIENT_NAMES, client_path

LANGUAGE = Language(tree_sitter_go.language())
VERBS = {"GET": "GET", "POST": "POST", "PUT": "PUT", "PATCH": "PATCH", "DELETE": "DELETE",
         "HEAD": "HEAD", "OPTIONS": "OPTIONS", "Any": "ALL"}
ROUTER_TYPES = re.compile(r"(gin\.(Engine|RouterGroup|IRouter|IRoutes)|echo\.(Echo|Group))$")
ROUTER_NAMES = re.compile(r"(router|routes|engine|group)$", re.IGNORECASE)


def _literal(node) -> str | None:
    if node is None or node.type not in ("interpreted_string_literal", "raw_string_literal"):
        return None
    return text(node)[1:-1]


def _url(node) -> str | None:
    """A literal, a concatenation or fmt.Sprintf, with `{}` for filled-in parts."""
    if node is None:
        return None
    if (value := _literal(node)) is not None:
        return value
    if node.type == "binary_expression":
        parts = [_url(node.child_by_field_name(side)) for side in ("left", "right")]
        return "".join("{}" if p is None else p for p in parts)
    if node.type == "call_expression" and text(node.child_by_field_name("function")) == "fmt.Sprintf":
        args = node.child_by_field_name("arguments").named_children
        template = _literal(args[0]) if args else None
        return re.sub(r"%[-+# 0-9.]*[a-zA-Z]", "{}", template) if template is not None else None
    return None


def _type_name(node) -> str:
    return re.sub(r"\[.*", "", text(node).lstrip("*&"))


def _value_type(node) -> str | None:
    """The type of `T{}`, `&T{}` or `NewT()`."""
    if node is None:
        return None
    if node.type == "unary_expression":
        node = node.child_by_field_name("operand")
    if node is not None and node.type == "composite_literal":
        return _type_name(node.child_by_field_name("type"))
    return None


def _variables(node) -> dict[str, str]:
    types = {}
    for item in walk(node):
        if item.type in ("parameter_declaration", "var_spec"):
            kind = item.child_by_field_name("type")
            if kind is not None:
                for name in item.children_by_field_name("name"):
                    types[text(name)] = _type_name(kind)
        elif item.type == "short_var_declaration":
            names = item.child_by_field_name("left").named_children
            values = item.child_by_field_name("right").named_children
            for name, value in zip(names, values):
                if found := _value_type(value):
                    types[text(name)] = found
    return types


def _fields(root) -> dict[str, str]:
    """"Struct.field" -> type."""
    fields = {}
    for spec in (n for n in walk(root) if n.type == "type_spec"):
        owner = text(spec.child_by_field_name("name"))
        for item in walk(spec):
            if item.type == "field_declaration" and item.child_by_field_name("type") is not None:
                for name in item.children_by_field_name("name"):
                    fields[f"{owner}.{text(name)}"] = _type_name(item.child_by_field_name("type"))
    return fields


def parse(file: SourceFile) -> ParseResult:
    root = Parser(LANGUAGE).parse(file.content.encode("utf-8")).root_node
    builder = Builder(file)
    result = builder.result
    if root.has_error:
        result.error = "syntax error; parsed what was readable"
    fields = _fields(root)

    for spec in (n for n in walk(root) if n.type == "import_spec"):
        module = text(spec.child_by_field_name("path"))[1:-1]
        alias = spec.child_by_field_name("name")
        parts = module.split("/")
        last = parts[-2] if len(parts) > 1 and re.fullmatch(r"v\d+", parts[-1]) else parts[-1]
        result.imports.append(Import(text(alias) if alias else last, module, None))

    # (node, id of enclosing function, its qualname, variable types)
    stack = [(root, None, "", {})]
    while stack:
        node, owner, where, types = stack.pop()
        kind = node.type
        if kind == "type_spec":
            name = text(node.child_by_field_name("name"))
            builder.symbol(name, name, "class", node, node.parent)
            continue
        if kind in ("function_declaration", "method_declaration"):
            name = text(node.child_by_field_name("name"))
            qualname = name
            receiver = node.child_by_field_name("receiver")
            types = _variables(node)
            if receiver is not None:
                for item in walk(receiver):
                    if item.type == "parameter_declaration":
                        struct = _type_name(item.child_by_field_name("type"))
                        qualname = f"{struct}.{name}"
                        for var in item.children_by_field_name("name"):
                            for field, field_type in fields.items():
                                if field.startswith(struct + "."):
                                    types[f"{text(var)}.{field[len(struct) + 1:]}"] = field_type
            symbol = builder.symbol(name, qualname, "method" if receiver else "function", node)
            for var, var_type in types.items():
                if ROUTER_TYPES.search(var_type):
                    result.routers[f"{qualname}:{var}"] = ""
            body = node.child_by_field_name("body")
            if body is not None:
                stack.append((body, symbol.id, qualname, types))
            continue
        if kind == "short_var_declaration":
            _router_variable(node, where, result)
        if kind == "call_expression":
            function = node.child_by_field_name("function")
            target = text(function)
            args = [c for c in node.child_by_field_name("arguments").named_children if c.type != "comment"]
            receiver, _, method = target.rpartition(".")
            router = f"{where}:{receiver}"
            path = _literal(args[0]) if args else None
            is_route = (method in VERBS and len(args) >= 2 and path is not None and path.startswith("/")
                        and (router in result.routers or ROUTER_NAMES.search(receiver)))
            if is_route:
                handler, line = args[-1], node.start_point[0] + 1
                result.routers.setdefault(router, "")
                if handler.type == "func_literal":
                    name = f"{VERBS[method]} {path}"
                    symbol = builder.symbol(name, name, "function", handler)
                    result.routes.append(Route(VERBS[method], path, router, symbol.id, True, line))
                    stack.append((handler.child_by_field_name("body"), symbol.id, where,
                                  {**types, **_variables(handler)}))
                    continue
                result.routes.append(Route(VERBS[method], path, router,
                                           typed_target(text(handler), types)[0], False, line))
            else:
                _http_call(node, receiver, method, args, owner, result, builder, root)
            if NAME.match(target):
                target, typed = typed_target(target, types)
                result.calls.append(RawCall(owner or builder.module(root).id, target,
                                            node.start_point[0] + 1, typed))
        stack.extend((child, owner, where, types) for child in reversed(node.named_children))
    return result


def _router_variable(node, where: str, result: ParseResult) -> None:
    names = node.child_by_field_name("left").named_children
    values = node.child_by_field_name("right").named_children
    if len(names) != 1 or len(values) != 1 or values[0].type != "call_expression":
        return
    function = text(values[0].child_by_field_name("function"))
    args = values[0].child_by_field_name("arguments").named_children
    name = f"{where}:{text(names[0])}"
    if function in ("gin.Default", "gin.New", "echo.New"):
        result.routers[name] = ""
    elif function.endswith(".Group") and args and (prefix := _literal(args[0])) is not None:
        parent = f"{where}:{function.rpartition('.')[0]}"
        result.routers.setdefault(parent, "")
        result.routers[name] = ""
        result.mounts.append(Mount(parent, name, prefix))


def _http_call(node, receiver, method, args, owner, result, builder, root) -> None:
    verb = url = None
    if receiver == "http" and method in ("NewRequest", "NewRequestWithContext"):
        args = args[1:] if method == "NewRequestWithContext" else args
        if len(args) >= 2:
            verb = _literal(args[0]) or text(args[0]).removeprefix("http.Method").upper()
            url = _url(args[1])
    elif method in ("Get", "Post", "Head", "Put", "Delete", "Patch") and args and CLIENT_NAMES.search(receiver):
        verb, url = method.upper(), _url(args[0])
    if verb and url and (path := client_path(url)):
        result.http.append(HttpCall(verb, path, url, node.start_point[0] + 1, owner or builder.module(root).id))
