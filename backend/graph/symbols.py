"""Code-layer nodes + the symbol-level join.

Turns HEAD file contents into Symbol nodes, then links each Commit to the
Symbols its changed-line ranges actually fall within (Commit -> modifies ->
Symbol), on top of the existing Commit -> File edges.

Line-range caveat: symbols are parsed at HEAD, while a commit's changed-line
ranges are from that commit's revision. For recent commits the line numbers line
up; for older commits they can drift (a function may have moved). Parsing at HEAD
is the starting point per the plan.
"""

from __future__ import annotations

from typing import Any

from backend.graph.models import Commit, Symbol, make_id
from backend.ingestion.code_parser import extract_symbols


def build_symbols(repo: str, file_texts: dict[str, str]) -> tuple[list[Symbol], dict[str, list[Symbol]]]:
    """Parse each file's text -> Symbol nodes. Returns (all symbols, by-path index)."""
    all_symbols: list[Symbol] = []
    by_path: dict[str, list[Symbol]] = {}
    for path, text in file_texts.items():
        syms: list[Symbol] = []
        for s in extract_symbols(path, text):
            sym = Symbol(
                id=make_id(repo, "Symbol", f"{path}::{s['kind']}::{s['name']}::{s['start_line']}"),
                path=path,
                name=s["name"],
                kind=s["kind"],
                start_line=s["start_line"],
                end_line=s["end_line"],
                language=s["language"],
            )
            syms.append(sym)
        if syms:
            by_path[path] = syms
            all_symbols.extend(syms)
    return all_symbols, by_path


def _overlaps(a: int, b: int, start: int, end: int) -> bool:
    """Do inclusive ranges [a,b] and [start,end] intersect?"""
    return not (b < start or a > end)


def index_head_symbols(symbols: list[Symbol]) -> dict[tuple[str, str], list[Symbol]]:
    """Index HEAD symbols by (path, name) -> [Symbol]. A list because a file can
    hold several symbols of the same name (e.g. two methods called `value`)."""
    index: dict[tuple[str, str], list[Symbol]] = {}
    for sym in symbols:
        index.setdefault((sym.path, sym.name), []).append(sym)
    return index


def join_commits_to_symbols_historical(
    commits: list[Commit],
    head_by_path_name: dict[tuple[str, str], list[Symbol]],
    blobs_at: dict[tuple[str, str], str],
) -> int:
    """Blame-accurate join: for each commit, parse the file AS IT WAS at that
    commit, find which symbol NAME contained the changed lines, then link the
    commit to the HEAD symbol of that name (Commit -> modifies -> Symbol).

    This fixes HEAD-drift: a commit that touched `run` when it lived at different
    lines still links to today's `run`. A changed range may hit several symbols
    (all linked) or none (top-level/import -> only the File edge stands). Symbols
    renamed/deleted since the commit have no HEAD node and are skipped.

    Returns the number of commit->symbol edges added; mutates commit.modifies.
    """
    edges = 0
    for commit in commits:
        touched: dict[Any, Symbol] = {}
        for cf in (commit.changed_files or []):
            path = cf.get("path")
            text = blobs_at.get((commit.sha, path))
            if not path or text is None:
                continue  # not a source file, or blob unavailable at this revision
            ranges = cf.get("added_ranges") or []
            if not ranges:
                continue  # pure deletion: nothing to locate in the post-commit file
            # symbols as they were AT this commit, in this commit's line coordinates
            hist = extract_symbols(path, text)
            names = {
                s["name"] for s in hist
                if any(_overlaps(a, b, s["start_line"], s["end_line"]) for a, b in ranges)
            }
            for name in names:
                for head_sym in head_by_path_name.get((path, name), []):
                    touched[head_sym.id] = head_sym
        if touched:
            existing = list(commit.modifies or [])
            seen = {getattr(x, "id", None) for x in existing}
            for sym in touched.values():
                if sym.id not in seen:
                    existing.append(sym)
                    edges += 1
            commit.modifies = existing
    return edges
