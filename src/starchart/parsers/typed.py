"""Shared by the statically typed languages: know a variable's type, name calls after it."""
from __future__ import annotations

import re

NAME = re.compile(r"^[A-Za-z_$][\w$]*(\.[A-Za-z_$][\w$]*)*$")


def typed_target(target: str, types: dict[str, str]) -> tuple[str, bool]:
    """`order.save` with order: Order -> ("Order.save", True). Untyped names are kept."""
    if not target.startswith(("this.", "self.")) and "." not in target:
        return target, False
    receiver, _, method = target.removeprefix("this.").rpartition(".")
    if not receiver:
        return target, False
    if receiver in types:
        return f"{types[receiver]}.{method}", True
    # A capitalised receiver is a type (or System.out and friends): never match it by name alone.
    return target, receiver[:1].isupper()
