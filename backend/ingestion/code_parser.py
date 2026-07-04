"""AST parsing (tree-sitter) -> code symbols. The code layer (PRD-beyond).

Extracts functions / methods / classes (name, kind, 1-indexed start/end line)
from a source file's text, for JS/TS/Python. Parsing is done at the repo's
current HEAD; symbol line ranges are then joined against commits' changed-line
ranges (see graph/symbols.py) to link commits to the actual symbols they touched.
"""

from __future__ import annotations

import os
from typing import Optional

from tree_sitter import Parser
from tree_sitter_language_pack import get_language

# File extension -> tree-sitter language name.
_EXT_LANG = {
    ".py": "python",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript",
    ".tsx": "tsx",
}

# AST node types that define a symbol, and the kind we record.
_DEFS = {
    "function_definition": "function",           # python
    "class_definition": "class",                 # python
    "function_declaration": "function",          # js/ts
    "generator_function_declaration": "function",
    "method_definition": "method",               # js/ts
    "class_declaration": "class",                 # js/ts
    "arrow_function": "function",                 # js/ts (const f = () => ...)
    "function_expression": "function",
}

_parsers: dict[str, Parser] = {}


def language_for(path: str) -> Optional[str]:
    """Tree-sitter language name for a path, or None if unsupported."""
    return _EXT_LANG.get(os.path.splitext(path)[1].lower())


def _parser(lang: str) -> Parser:
    if lang not in _parsers:
        _parsers[lang] = Parser(get_language(lang))
    return _parsers[lang]


def _walk(node):
    yield node
    for child in node.children:
        yield from _walk(child)


def extract_symbols(path: str, text: str) -> list[dict]:
    """Parse `text` -> [{name, kind, start_line, end_line, language}] (1-indexed)."""
    lang = language_for(path)
    if not lang or not text:
        return []
    tree = _parser(lang).parse(bytes(text, "utf8"))
    symbols: list[dict] = []
    for node in _walk(tree.root_node):
        kind = _DEFS.get(node.type)
        if kind is None:
            continue

        name_node = node.child_by_field_name("name")
        name = name_node.text.decode() if name_node else None
        # `const foo = () => {}` / `const foo = function() {}` -> name on the declarator
        if name is None and node.type in ("arrow_function", "function_expression"):
            parent = node.parent
            if parent and parent.type == "variable_declarator":
                dn = parent.child_by_field_name("name")
                name = dn.text.decode() if dn else None
        if not name:
            continue

        # A python function nested in a class is a method.
        if node.type == "function_definition":
            p = node.parent
            while p and p.type != "class_definition":
                p = p.parent
            if p:
                kind = "method"

        symbols.append({
            "name": name,
            "kind": kind,
            "start_line": node.start_point[0] + 1,
            "end_line": node.end_point[0] + 1,
            "language": lang,
        })
    return symbols
