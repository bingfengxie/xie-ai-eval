"""Small, dependency-free JSONPath query engine for deterministic Graders.

Supported syntax::

    $                      root
    $.a.b                  child fields
    $['a']["b"]            quoted child fields
    $.items[0].name        array indexes (negative allowed)
    $.items[*].id          wildcards for arrays / objects
    $.*                    object wildcard
    $..count               recursive descent by field name
    $..*                   recursive wildcard

Filter expressions and slices are intentionally unsupported.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any

FieldToken = tuple[str, str | int | None]


@dataclass(frozen=True)
class JsonPath:
    tokens: tuple[FieldToken, ...]

    def find(self, document: Any) -> list[Any]:
        nodes = [document]
        for kind, value in self.tokens:
            if kind == "field":
                nodes = [
                    node[value]
                    for node in nodes
                    if isinstance(node, dict) and value in node
                ]
            elif kind == "index":
                assert isinstance(value, int)
                index = value
                selected: list[Any] = []
                for node in nodes:
                    if isinstance(node, list) and -len(node) <= index < len(node):
                        selected.append(node[index])
                nodes = selected
            elif kind == "wildcard":
                selected = []
                for node in nodes:
                    if isinstance(node, dict):
                        selected.extend(node.values())
                    elif isinstance(node, list):
                        selected.extend(node)
                nodes = selected
            elif kind == "recursive":
                assert isinstance(value, str)
                selected = []
                for node in nodes:
                    selected.extend(_find_recursive_field(node, value))
                nodes = selected
            elif kind == "recursive_wildcard":
                selected = []
                for node in nodes:
                    selected.extend(_find_recursive_values(node))
                nodes = selected
        return nodes


def _find_recursive_field(node: Any, name: str) -> list[Any]:
    found: list[Any] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == name:
                found.append(value)
            found.extend(_find_recursive_field(value, name))
    elif isinstance(node, list):
        for item in node:
            found.extend(_find_recursive_field(item, name))
    return found


def _find_recursive_values(node: Any) -> list[Any]:
    found: list[Any] = []
    if isinstance(node, dict):
        for value in node.values():
            found.append(value)
            found.extend(_find_recursive_values(value))
    elif isinstance(node, list):
        for item in node:
            found.append(item)
            found.extend(_find_recursive_values(item))
    return found


def _read_bracket(path: str, start: int, source: str) -> tuple[FieldToken, int]:
    """Parse ``[...]`` starting at ``start``; return token and next index."""
    content_start = start + 1
    in_quote: str | None = None
    escaped = False
    index = content_start
    while index < len(path):
        char = path[index]
        if in_quote is not None:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == in_quote:
                in_quote = None
        elif char in {"'", '"'}:
            in_quote = char
        elif char == "]":
            break
        index += 1
    if index >= len(path):
        raise ValueError(f"unterminated '[' in JSONPath {source!r}")

    content = path[content_start:index].strip()
    if not content:
        raise ValueError(f"empty brackets in JSONPath {source!r}")
    if content == "*":
        return ("wildcard", None), index + 1
    if content[0] in {"'", '"'}:
        try:
            key = ast.literal_eval(content)
        except (SyntaxError, ValueError) as exc:
            raise ValueError(
                f"invalid quoted key in JSONPath {source!r}: {content!r}"
            ) from exc
        if not isinstance(key, str):
            raise ValueError(f"bracket key must be a string in JSONPath {source!r}")
        return ("field", key), index + 1
    try:
        number = int(content)
    except ValueError as exc:
        raise ValueError(f"invalid bracket selector in JSONPath {source!r}: {content!r}") from exc
    return ("index", number), index + 1


def compile_jsonpath(path: str) -> JsonPath:
    """Parse a JSONPath expression, raising ``ValueError`` when invalid."""
    if not isinstance(path, str) or not path.startswith("$"):
        raise ValueError(f"JSONPath must start with '$': {path!r}")
    tokens: list[FieldToken] = []
    index = 1
    while index < len(path):
        if path.startswith("..", index):
            index += 2
            if index >= len(path):
                raise ValueError(f"trailing '..' in JSONPath {path!r}")
            if path[index] == "*":
                tokens.append(("recursive_wildcard", None))
                index += 1
            elif path[index] == "[":
                token, index = _read_bracket(path, index, path)
                if token[0] != "field":
                    raise ValueError(
                        f"recursive descent requires a field name in JSONPath {path!r}"
                    )
                tokens.append(("recursive", str(token[1])))
            else:
                end = index
                while end < len(path) and path[end] not in ".[":
                    end += 1
                name = path[index:end]
                if not name:
                    raise ValueError(f"missing field after '..' in JSONPath {path!r}")
                tokens.append(("recursive", name))
                index = end
        elif path[index] == ".":
            index += 1
            if index >= len(path):
                raise ValueError(f"trailing '.' in JSONPath {path!r}")
            if path[index] == "*":
                tokens.append(("wildcard", None))
                index += 1
            else:
                end = index
                while end < len(path) and path[end] not in ".[":
                    end += 1
                name = path[index:end]
                if not name:
                    raise ValueError(f"missing field name in JSONPath {path!r}")
                tokens.append(("field", name))
                index = end
        elif path[index] == "[":
            token, index = _read_bracket(path, index, path)
            tokens.append(token)
        else:
            raise ValueError(
                f"unexpected character {path[index]!r} in JSONPath {path!r}"
            )
    return JsonPath(tokens=tuple(tokens))


def query_jsonpath(document: Any, path: str) -> list[Any]:
    """Return every value selected by ``path`` in ``document``."""
    return compile_jsonpath(path).find(document)
