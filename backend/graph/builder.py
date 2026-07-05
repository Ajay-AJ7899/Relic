"""Build a repo's typed knowledge graph in Cognee (PRD F2).

Same low-level flow proven in scripts/validate_cognee.py -- create a per-repo
NodeSet, scope every node to it, and write the structure deterministically with
`add_data_points()` -- but fed by real GitHub data via the ingestion layer
instead of a synthetic fixture.

Run end to end:
    python -m backend.graph.builder <owner/name or github url> [--prune]
"""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

from backend import config  # noqa: F401  (sets Cognee env before cognee import)
from backend.graph.models import EXPECTED_EDGES, Commit
from backend.graph.symbols import (
    build_symbols,
    index_head_symbols,
    join_commits_to_symbols_historical,
)
from backend.ingestion.code_parser import language_for
from backend.ingestion.github_client import (
    fetch_file_contents,
    fetch_file_contents_at,
    fetch_repo,
    fetch_repo_totals,
    parse_repo_url,
)
from backend.ingestion.mappers import map_repository

import cognee
from cognee.modules.engine.models.node_set import NodeSet
from cognee.modules.engine.operations.setup import setup
from cognee.tasks.storage import add_data_points


async def build_graph(
    repo_url: str,
    *,
    prune: bool = False,
    commit_limit: int = config.DEFAULT_COMMIT_LIMIT,
    pr_limit: int = config.DEFAULT_PR_LIMIT,
    issue_limit: int = config.DEFAULT_ISSUE_LIMIT,
) -> dict[str, Any]:
    """Fetch, map, and write one repo into its own NodeSet. Returns a summary."""
    owner, name = parse_repo_url(repo_url)
    slug = f"{owner}/{name}"
    print(f"[1/5] Fetching {slug} via GitHub GraphQL "
          f"(<= {commit_limit} commits / {pr_limit} PRs / {issue_limit} issues)...")
    repository = await fetch_repo(
        owner, name, commit_limit=commit_limit, pr_limit=pr_limit, issue_limit=issue_limit
    )
    totals = await fetch_repo_totals(owner, name)  # repo's real counts, for honest UI

    print("[2/5] Mapping GraphQL response into typed DataPoints...")
    points = map_repository(repository)
    if not points:
        raise RuntimeError(f"No graph data produced for {slug}.")

    # Code layer: parse changed source files at HEAD into Symbol nodes, then link
    # each commit to the symbols its changed-line ranges actually touched.
    commits = [p for p in points if isinstance(p, Commit)]
    source_paths = sorted({
        cf["path"]
        for c in commits
        for cf in (c.changed_files or [])
        if cf.get("path") and language_for(cf["path"])
    })
    print(f"        parsing {len(source_paths)} source files at HEAD for symbols...")
    file_texts = await fetch_file_contents(owner, name, source_paths)
    symbols, _symbols_by_path = build_symbols(slug, file_texts)
    head_by_path_name = index_head_symbols(symbols)

    # Blame-accurate join: parse each changed file AS IT WAS at each commit, so a
    # commit's changed lines map to the symbol name it touched then (fixes drift).
    rev_pairs = sorted({
        (c.sha, cf["path"])
        for c in commits
        for cf in (c.changed_files or [])
        if cf.get("path") and language_for(cf["path"]) and cf.get("added_ranges")
    })
    print(f"        parsing {len(rev_pairs)} file revisions for blame-accurate symbol mapping...")
    blobs_at = await fetch_file_contents_at(owner, name, list(rev_pairs))
    symbol_edges = join_commits_to_symbols_historical(commits, head_by_path_name, blobs_at)
    points += symbols
    print(f"        extracted {len(symbols)} symbols; wired {symbol_edges} commit->symbol edges")

    # Scope every node to this repo's NodeSet so graphs never bleed across repos.
    node_set = NodeSet(name=f"repo:{slug}")
    for point in points:
        point.belongs_to_set = [node_set]
    print(f"        mapped {len(points)} nodes -> NodeSet '{node_set.name}'")

    if prune:
        print("        pruning prior Cognee state...")
        await cognee.prune.prune_data()
        await cognee.prune.prune_system(metadata=True)

    print("[3/5] Initializing Cognee databases (setup)...")
    await setup()

    print("[4/5] Writing DataPoints with add_data_points()...")
    await add_data_points([node_set, *points])

    print("[5/5] Summarizing this repo's subgraph...")
    # Count from the points we just wrote (scoped to THIS repo's NodeSet) rather
    # than the whole Cognee DB, so the numbers reflect one repo, not the cumulative
    # database across every ingest.
    type_counts, rel_counts = _summarize_points(points)
    print("        node types :", type_counts)
    print("        edge labels :", rel_counts)

    present_edges = sorted(EXPECTED_EDGES & set(rel_counts))
    missing_edges = sorted(EXPECTED_EDGES - set(rel_counts))
    print(f"        typed edges present : {present_edges}")
    if missing_edges:
        # Not necessarily a failure: a repo may simply lack, e.g., reviews.
        print(f"        typed edges absent  : {missing_edges} "
              "(repo may not contain that relationship)")

    summary = {
        "repo": slug,
        "node_set": node_set.name,
        "node_count": len(points),
        "node_types": type_counts,        # how many we ingested (scoped to this repo)
        "repo_totals": totals,            # the repo's real totals (issues/PRs/commits)
        "edge_labels": rel_counts,
        "edges_present": present_edges,
        "edges_absent": missing_edges,
    }

    # Cloud track: mirror this repo's decision chains to Cognee Cloud when
    # configured (best-effort via remember(); never fails the local ingest).
    if config.COGNEE_CLOUD_ENABLED:
        from backend.graph.cloud import sync_to_cloud
        print("        syncing decision chains to Cognee Cloud (remember)...")
        summary["cloud_sync"] = await sync_to_cloud(points, slug)

    return summary


def _summarize_points(points) -> tuple[dict[str, int], dict[str, int]]:
    """Count nodes by type and edges by label from the mapped DataPoints.

    Scoped to exactly what this ingest produced (one repo's NodeSet), derived
    from the edge fields we set on each node -- no whole-DB read.
    """
    type_counts: dict[str, int] = {}
    edge_counts: dict[str, int] = {}
    for point in points:
        tname = type(point).__name__
        if tname == "NodeSet":
            continue
        type_counts[tname] = type_counts.get(tname, 0) + 1
        for field in EXPECTED_EDGES:
            value = getattr(point, field, None)
            if value is None:
                continue
            edge_counts[field] = edge_counts.get(field, 0) + (
                len(value) if isinstance(value, (list, tuple)) else 1
            )
    return type_counts, edge_counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a repo's Relic graph in Cognee.")
    parser.add_argument("repo", help="GitHub repo as 'owner/name' or a full URL")
    parser.add_argument(
        "--prune", action="store_true",
        help="Wipe all prior Cognee data first (clean slate for the whole DB)",
    )
    parser.add_argument(
        "--depth", choices=list(config.INGEST_DEPTHS), default="standard",
        help="standard = ~40 PRs (fast); deep = 100 each (slower, richer)",
    )
    args = parser.parse_args()

    summary = asyncio.run(build_graph(args.repo, prune=args.prune, **config.INGEST_DEPTHS[args.depth]))
    print(f"\nRESULT: built graph for {summary['repo']} "
          f"({summary['node_count']} nodes, "
          f"{len(summary['edges_present'])}/{len(EXPECTED_EDGES)} edge types present).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
