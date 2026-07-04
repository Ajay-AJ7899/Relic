"""The "why" query: walk the decision chain and compose a grounded answer (PRD F3).

Pipeline:
  1. Cognee vector retrieval finds the entry nodes most relevant to the question.
  2. We walk the graph outward from those seeds along the *meaningful* typed edges
     (modifies / part_of / closes / raised_by / authored_by / reviewed_by /
     supersedes), skipping NodeSet bookkeeping, to assemble the provenance chain.
  3. The Groq LLM composes an answer grounded ONLY in that walked subgraph, so it
     can't hallucinate beyond what the graph actually says.
  4. Every node in the chain becomes a cited, GitHub-linked source.

This is the multi-hop graph walk flat vector RAG structurally cannot do.

Run:  python -m backend.retrieval.query "why ...?" [--repo owner/name] [--top-k N]
"""

from __future__ import annotations

import argparse
import asyncio
import re
from collections import defaultdict
from typing import Any, Optional

from backend import config  # noqa: F401  (sets Cognee env before cognee import)
from backend.retrieval.citations import build_citations, describe_node

import litellm
from cognee.infrastructure.databases.graph import get_graph_engine
from cognee.infrastructure.databases.vector import get_vector_engine
from cognee.infrastructure.llm.config import get_llm_config
from cognee.modules.engine.models.node_set import NodeSet

# Relic's OWN per-field vector collections (from the models' index_fields). We
# search these directly for entry seeds instead of Cognee's default cognify
# collections, which don't index our Commit/PR/Issue/File/Symbol nodes.
_ENTRY_COLLECTIONS = [
    "Issue_title", "Issue_body", "Issue_discussion",
    "PullRequest_title", "PullRequest_discussion",
    "Commit_message", "File_path", "Symbol_name",
]

_MAX_HOPS = 2
_MAX_SUBGRAPH_NODES = 30
_MAX_SEEDS = 5
_FANOUT = 5        # max new neighbors pulled in per expanded node
_SEED_FANOUT = 18  # a referenced person seed expands to more of their contributions

# Only these node types are expanded during the walk. File and Person are hubs
# (every commit modifies the same few files), so we include them as terminal
# leaves but never traverse *through* them — otherwise the walk floods the repo.
_EXPANDABLE = {"Commit", "PullRequest", "Issue"}

# The decision "spine" — the edges that actually explain *why*. These are
# prioritized when we cap fan-out. `modifies` (which files changed) rides along
# but doesn't drive expansion; `supersedes` (same-file lineage) is left out of
# the walk entirely — it's noise for a "why" question.
_SPINE_EDGES = {"closes", "part_of", "raised_by", "assigned_to", "opened_by", "authored_by", "reviewed_by"}
_WALK_EDGES = _SPINE_EDGES | {"modifies"}

# The SOURCE node type for each walk edge. The scoped subgraph query is
# undirected and returns every edge in both orientations, so we canonicalize by
# which endpoint is the source. Keyed on source-type (not a fixed src/tgt pair)
# because `modifies` targets BOTH File and Symbol -- the code layer must survive.
_EDGE_SOURCE_TYPE = {
    "modifies": "Commit",       # Commit -> File | Symbol
    "part_of": "Commit",        # Commit -> PullRequest
    "closes": "PullRequest",    # PullRequest -> Issue
    "opened_by": "PullRequest",  # PullRequest -> Person
    "raised_by": "Issue",       # Issue -> Person
    "assigned_to": "Issue",     # Issue -> Person
    "authored_by": "Commit",    # Commit -> Person
    "reviewed_by": "PullRequest",  # PullRequest -> Person
}

_SYSTEM_PROMPT = (
    "You are Relic. You explain WHY code is the way it is, using only a provenance "
    "subgraph extracted from a repository's history (commits, pull requests, issues, "
    "and people). Answer the question strictly from the provided facts. Do not invent "
    "PRs, issues, commits, or names. If the facts are insufficient, say so plainly. "
    "Reference specifics (PR numbers, issue numbers, short commit SHAs, handles)."
)


# --------------------------------------------------------------------------- #
# Graph loading / normalization
# --------------------------------------------------------------------------- #
async def _load_graph() -> tuple[dict[str, dict], list[tuple[str, str, str]], dict[str, str]]:
    """Whole-DB load. Only the flat-RAG baseline (naive.py) uses this now; the
    scoped query path below avoids it so per-query cost doesn't grow with the DB."""
    engine = await get_graph_engine()
    nodes, edges = await engine.get_graph_data()

    props_by_id = {str(nid): (props or {}) for nid, props in nodes}
    nodeset_ids = {
        props.get("name"): str(nid)
        for nid, props in nodes
        if (props or {}).get("type") == "NodeSet" and (props or {}).get("name")
    }
    norm = [e for e in (_normalize_edge(edge) for edge in edges) if e]
    return props_by_id, norm, nodeset_ids


async def _list_nodeset_names() -> dict[str, str]:
    """{NodeSet name -> id}, read cheaply (only NodeSet nodes, not the whole DB)."""
    engine = await get_graph_engine()
    nodes, _edges = await engine.get_filtered_graph_data([{"type": ["NodeSet"]}])
    names: dict[str, str] = {}
    for nid, props in nodes:
        name = (props or {}).get("name")
        if name:
            names[name] = str(nid)
    return names


async def _load_repo_graph(nodeset_name: str) -> tuple[dict[str, dict], list[tuple[str, str, str]]]:
    """Load ONLY one repo's NodeSet subgraph (scoped in the DB) -> (props_by_id, edges).

    Replaces the whole-DB get_graph_data() load on the query path, so cost scales
    with the repo, not the entire database. The scoped query is undirected and
    returns each edge in both orientations, so we canonicalize to a single correct
    direction (via _EDGE_SOURCE_TYPE) and drop non-walk edges (belongs_to_set etc.).
    """
    engine = await get_graph_engine()
    nodes, raw_edges = await engine.get_nodeset_subgraph(NodeSet, [nodeset_name])
    props_by_id = {str(nid): (props or {}) for nid, props in nodes}

    edges: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for edge in raw_edges:
        norm = _normalize_edge(edge)
        if norm is None:
            continue
        s, t, r = norm
        src_type = _EDGE_SOURCE_TYPE.get(r)
        if src_type is None:
            continue  # non-walk edge (belongs_to_set / supersedes) — not needed here
        st, tt = props_by_id.get(s, {}).get("type"), props_by_id.get(t, {}).get("type")
        if st == src_type:
            key = (s, t, r)
        elif tt == src_type:
            key = (t, s, r)
        else:
            continue  # neither endpoint is this edge's source type
        if key not in seen:
            seen.add(key)
            edges.append(key)
    return props_by_id, edges


def _normalize_edge(edge: Any) -> Optional[tuple[str, str, str]]:
    if not isinstance(edge, (tuple, list)) or len(edge) < 3:
        return None
    src, tgt = str(edge[0]), str(edge[1])
    rel = edge[2] if isinstance(edge[2], str) else None
    if len(edge) >= 4 and isinstance(edge[3], dict):
        rel = edge[3].get("relationship_name", rel)
    return (src, tgt, rel) if rel else None


def _node_id(node: Any) -> Optional[str]:
    nid = getattr(node, "id", None)
    if nid is None and hasattr(node, "attributes"):
        nid = (node.attributes or {}).get("id")
    return str(nid) if nid is not None else None


# --------------------------------------------------------------------------- #
# Retrieval + traversal
# --------------------------------------------------------------------------- #
def _reference_seeds(question: str, props_by_id: dict[str, dict]) -> list[str]:
    """Exact-match seeds for explicit references in the question — issue/PR
    numbers, commit SHAs, and people (by @handle OR bare handle). Vector search
    misses these (embeddings don't match exact numbers/handles), so we resolve
    them directly against the graph and seed the walk from the real nodes."""
    q = question
    numbers = {int(n) for n in re.findall(r"#(\d+)", q)}
    numbers |= {int(n) for n in re.findall(r"(?:issue|pr|pull request)s?\s*#?(\d+)", q, re.I)}
    numbers |= {int(n) for n in re.findall(r"\b(\d{3,7})\b", q)}   # bare 3-7 digit refs
    shas = [s.lower() for s in re.findall(r"\b([0-9a-f]{7,40})\b", q, re.I)]
    # A handle written as @x, or any word that exactly matches a known handle.
    at_handles = {h.lower() for h in re.findall(r"@([A-Za-z0-9-]+)", q)}
    tokens = {w.lower() for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]{2,}", q)}

    seeds: list[str] = []
    for nid, p in props_by_id.items():
        t = p.get("type")
        if t in ("Issue", "PullRequest") and p.get("number") in numbers:
            seeds.append(nid)
        elif t == "Commit" and shas and any((p.get("sha") or "").lower().startswith(s) for s in shas):
            seeds.append(nid)
        elif t == "Person":
            h = (p.get("handle") or "").lower()
            if h and (h in at_handles or h in tokens):
                seeds.append(nid)
    return seeds


async def _entry_node_ids(question: str, top_k: int) -> list[str]:
    """Vector search over Relic's own node collections -> ranked seed ids.

    Searches our per-field collections (commit messages, PR discussions, issue
    text, file paths, symbol names) directly, so entry seeds are real Commit / PR
    / Issue / File / Symbol nodes -- not Cognee's cognify entities.
    """
    engine = get_vector_engine()
    best: dict[str, float] = {}
    for collection in _ENTRY_COLLECTIONS:
        try:
            hits = await engine.search(collection, query_text=question, limit=top_k)
        except Exception:
            continue  # collection may not exist if that field is never populated
        for hit in hits:
            nid = str(getattr(hit, "id", None))
            score = getattr(hit, "score", 1.0)  # cosine distance: lower = closer
            if nid and (nid not in best or score < best[nid]):
                best[nid] = score
    return [nid for nid, _ in sorted(best.items(), key=lambda kv: kv[1])]


def _walk(
    seeds: list[str],
    edges: list[tuple[str, str, str]],
    props_by_id: dict[str, dict],
    members: Optional[set[str]],
) -> tuple[set[str], list[tuple[str, str, str]]]:
    """BFS outward from seeds along meaningful edges -> (subgraph nodes, chain edges).

    File/Person nodes are included but never expanded through (see _EXPANDABLE),
    so the walk follows the decision chain (commit -> PR -> issue) instead of
    flooding the whole repo via shared-file hubs.
    """
    walkable = [
        (s, t, r)
        for s, t, r in edges
        if r in _WALK_EDGES
        and s in props_by_id
        and t in props_by_id
        and (members is None or (s in members and t in members))
    ]
    # Typed adjacency (undirected) so we can prefer spine edges when capping.
    adj: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for s, t, r in walkable:
        adj[s].append((t, r))
        adj[t].append((s, r))

    def in_scope(n: str) -> bool:
        return n in props_by_id and (members is None or n in members)

    seed_list = [
        s for s in seeds
        if in_scope(s) and props_by_id[s].get("type") != "NodeSet"
    ][:_MAX_SEEDS]
    seed_set = set(seed_list)
    visited = set(seed_list)
    frontier = list(seed_list)
    for _ in range(_MAX_HOPS):
        nxt: list[str] = []
        for node in frontier:
            ntype = props_by_id.get(node, {}).get("type")
            # A referenced *person* seed expands to their contributions (commits,
            # PRs, issues via reverse edges); otherwise File/Person/Symbol are
            # terminal leaves so the walk doesn't flood through shared hubs.
            person_seed = node in seed_set and ntype == "Person"
            if ntype not in _EXPANDABLE and not person_seed:
                continue
            neighbors = sorted(adj.get(node, []), key=lambda nr: 0 if nr[1] in _SPINE_EDGES else 1)
            cap = _SEED_FANOUT if person_seed else _FANOUT
            added = 0
            for nb, _rel in neighbors:
                if nb not in visited:
                    visited.add(nb)
                    nxt.append(nb)
                    added += 1
                    if added >= cap or len(visited) >= _MAX_SUBGRAPH_NODES:
                        break
            if len(visited) >= _MAX_SUBGRAPH_NODES:
                break
        frontier = nxt
        if not frontier or len(visited) >= _MAX_SUBGRAPH_NODES:
            break

    chain = [(s, t, r) for s, t, r in walkable if s in visited and t in visited]
    return visited, chain


def _build_chain_and_subgraph(
    chain_edges: list[tuple[str, str, str]],
    subgraph_nodes: set[str],
    props_by_id: dict[str, dict],
    slug: str,
) -> tuple[list[dict], dict, str]:
    """Render the walked subgraph as structured chain, viz subgraph, and LLM text."""
    chain: list[dict] = []
    text_lines: list[str] = []
    for s, t, rel in chain_edges:
        src = describe_node(props_by_id[s], slug)
        tgt = describe_node(props_by_id[t], slug)
        chain.append({"source": src, "relation": rel, "target": tgt})
        text_lines.append(f"{src['label']} --{rel}--> {tgt['label']}")

    subgraph = {
        "nodes": [
            {"id": nid, **describe_node(props_by_id[nid], slug)} for nid in subgraph_nodes
        ],
        "edges": [{"source": s, "target": t, "relation": r} for s, t, r in chain_edges],
    }
    return chain, subgraph, "\n".join(text_lines)


# --------------------------------------------------------------------------- #
# Answer composition (Groq, grounded in the subgraph)
# --------------------------------------------------------------------------- #
def _node_facts(node_ids, props_by_id: dict[str, dict], limit: int = 500) -> str:
    """Text for each subgraph node (titles, bodies, PR/issue discussions, commit
    messages) so the LLM sees the actual content -- not just edge labels. Without
    this, a referenced-but-isolated node (e.g. a PR whose links weren't ingested)
    is invisible to the LLM even though it's in the graph."""
    lines: list[str] = []
    for nid in node_ids:
        p = props_by_id.get(nid, {})
        t = p.get("type")
        if t == "Issue":
            disc = (p.get("discussion") or "").strip()
            extra = f" | comments: {disc[:limit]}" if disc and disc != (p.get("title") or "") else ""
            lines.append(f"Issue #{p.get('number')} [{p.get('state')}]: {p.get('title')}. "
                         f"{(p.get('body') or '').strip()[:limit]}{extra}")
        elif t == "PullRequest":
            lines.append(f"PR #{p.get('number')}: {p.get('title')}. "
                         f"{(p.get('discussion') or '').strip()[:limit]}")
        elif t == "Commit":
            lines.append(f"Commit {(p.get('sha') or '')[:7]}: {(p.get('message') or '').strip()[:200]}")
        elif t == "Symbol":
            lines.append(f"Symbol: {p.get('kind')} {p.get('name')} in {p.get('path')}")
        elif t == "Person":
            lines.append(f"Person: @{p.get('handle')}")
        elif t == "File":
            lines.append(f"File: {p.get('path')}")
    return "\n".join(lines)


async def _compose_answer(question: str, context: str) -> str:
    if not context.strip():
        return ("I couldn't find anything in the graph for that question — "
                "no matching commits, PRs, issues, or symbols.")
    cfg = get_llm_config()
    user = (
        f"Question: {question}\n\n"
        f"Provenance subgraph (the only facts you may use):\n{context}\n\n"
        "Answer using only these facts, citing the specific PRs / issues / commits / "
        "people. If a detail isn't present, say so."
    )
    resp = await litellm.acompletion(
        model=cfg.llm_model,
        api_key=cfg.llm_api_key,
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ],
        temperature=0,
    )
    return resp.choices[0].message.content.strip()


def _resolve_repo(repo: Optional[str], nodeset_names: dict[str, str]) -> tuple[str, Optional[str]]:
    """Pick the target repo -> (slug, NodeSet name). repo may be 'owner/name'.

    Returns nodeset_name=None when the repo isn't ingested (or nothing is).
    """
    if repo:
        want = f"repo:{repo}"
        return repo, (want if want in nodeset_names else None)
    repo_sets = [k for k in nodeset_names if k.startswith("repo:")]
    if len(repo_sets) == 1:
        return repo_sets[0][len("repo:"):], repo_sets[0]
    if not repo_sets:
        return "unknown/repo", None
    raise ValueError(
        f"Multiple repos in the graph; pass --repo one of: "
        f"{[k[len('repo:'):] for k in repo_sets]}"
    )


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #
async def answer_question(question: str, repo: Optional[str] = None, top_k: int = 10) -> dict[str, Any]:
    # Load only the target repo's subgraph (scoped in the DB), not the whole DB.
    nodeset_names = await _list_nodeset_names()
    slug, nodeset_name = _resolve_repo(repo, nodeset_names)
    props_by_id, edges = await _load_repo_graph(nodeset_name) if nodeset_name else ({}, [])

    # Exact references (issue/PR #, SHA, @handle) seed first — vector search can't
    # match them; then semantic seeds. props_by_id is already repo-scoped, so
    # cross-repo vector seeds are dropped by the walk's in_scope check.
    ref_seeds = _reference_seeds(question, props_by_id)
    vec_seeds = await _entry_node_ids(question, top_k)
    seen = set(ref_seeds)
    seeds = ref_seeds + [s for s in vec_seeds if s not in seen]
    subgraph_nodes, chain_edges = _walk(seeds, edges, props_by_id, None)
    chain, subgraph, chain_text = _build_chain_and_subgraph(
        chain_edges, subgraph_nodes, props_by_id, slug
    )
    context = _node_facts(subgraph_nodes, props_by_id)
    if chain_text.strip():
        context += "\n\nRelationships:\n" + chain_text
    answer = await _compose_answer(question, context)
    citations = build_citations([props_by_id[n] for n in subgraph_nodes], slug)

    return {
        "question": question,
        "repo": slug,
        "answer": answer,
        "chain": chain,
        "citations": citations,
        "subgraph": subgraph,
    }


# --------------------------------------------------------------------------- #
# Anchored retrieval: seed from a code location (Symbol), not text similarity
# --------------------------------------------------------------------------- #
def _find_symbol(
    props_by_id: dict[str, dict], file: str, symbol: Optional[str], line: Optional[int]
) -> Optional[str]:
    """Locate the Symbol node for (file, symbol name) or (file, line). For a line,
    pick the most specific (smallest) enclosing symbol."""
    cands = [
        (nid, p) for nid, p in props_by_id.items()
        if p.get("type") == "Symbol" and p.get("path") == file
    ]
    if not cands:
        return None
    if symbol:
        named = [(nid, p) for nid, p in cands if p.get("name") == symbol]
        if line is not None:
            in_line = [(nid, p) for nid, p in named
                       if p.get("start_line", 1) <= line <= p.get("end_line", 1)]
            named = in_line or named
        if not named:
            return None
        return min(named, key=lambda ip: ip[1].get("end_line", 0) - ip[1].get("start_line", 0))[0]
    if line is not None:
        containing = [(nid, p) for nid, p in cands
                      if p.get("start_line", 1) <= line <= p.get("end_line", 1)]
        if not containing:
            return None
        return min(containing, key=lambda ip: ip[1].get("end_line", 0) - ip[1].get("start_line", 0))[0]
    return None


def _anchored_walk(
    symbol_id: str, edges: list[tuple[str, str, str]], props_by_id: dict[str, dict]
) -> tuple[set[str], list[tuple[str, str, str]], list[str]]:
    """Walk the decision chain outward from ONE symbol:
    Symbol <-modifies- Commit -part_of-> PR -closes-> Issue, plus the people.
    Returns (subgraph nodes, chain edges, commit ids touching the symbol)."""
    src_map: dict[tuple, list[str]] = defaultdict(list)   # (rel, source) -> [targets]
    tgt_map: dict[tuple, list[str]] = defaultdict(list)   # (rel, target) -> [sources]
    for s, t, r in edges:
        src_map[(r, s)].append(t)
        tgt_map[(r, t)].append(s)

    nodes: set[str] = {symbol_id}
    chain: list[tuple[str, str, str]] = []

    # commits that modify THIS symbol (reverse of Commit -modifies-> Symbol)
    commits = [c for c in dict.fromkeys(tgt_map[("modifies", symbol_id)])
               if props_by_id.get(c, {}).get("type") == "Commit"]
    for c in commits:
        nodes.add(c)
        chain.append((c, symbol_id, "modifies"))

    prs: list[str] = []
    for c in commits:
        for person in src_map[("authored_by", c)]:
            nodes.add(person); chain.append((c, person, "authored_by"))
        for pr in src_map[("part_of", c)]:
            nodes.add(pr); chain.append((c, pr, "part_of")); prs.append(pr)

    issues: list[str] = []
    for pr in dict.fromkeys(prs):
        for iss in src_map[("closes", pr)]:
            nodes.add(iss); chain.append((pr, iss, "closes")); issues.append(iss)
        for opener in src_map[("opened_by", pr)]:
            nodes.add(opener); chain.append((pr, opener, "opened_by"))
        for rev in src_map[("reviewed_by", pr)]:
            nodes.add(rev); chain.append((pr, rev, "reviewed_by"))

    for iss in dict.fromkeys(issues):
        for raiser in src_map[("raised_by", iss)]:
            nodes.add(raiser); chain.append((iss, raiser, "raised_by"))

    return nodes, chain, commits


async def answer_symbol(
    repo: Optional[str],
    file: str,
    symbol: Optional[str] = None,
    line: Optional[int] = None,
    question: Optional[str] = None,
) -> dict[str, Any]:
    """Anchored 'why' for a specific code location. Seeds the walk from the Symbol
    node (accurate, not text-similarity), so the chain is exactly that symbol's."""
    nodeset_names = await _list_nodeset_names()
    slug, nodeset_name = _resolve_repo(repo, nodeset_names)
    if repo and nodeset_name is None:
        raise ValueError(f"Repo '{repo}' has not been ingested.")
    if nodeset_name is None:
        return {"repo": slug, "file": file, "found": False, "error": "No repo ingested."}

    props_by_id, edges = await _load_repo_graph(nodeset_name)
    sym_id = _find_symbol(props_by_id, file, symbol, line)
    if sym_id is None:
        target = symbol or (f"line {line}" if line else "?")
        return {"repo": slug, "file": file, "found": False,
                "error": f"No symbol matching {target} in {file}."}

    nodes, chain_edges, commit_ids = _anchored_walk(sym_id, edges, props_by_id)
    # rank the commits most-recent first (decision recency)
    commit_ids = sorted(commit_ids, key=lambda c: props_by_id[c].get("committed_at", ""), reverse=True)

    chain, subgraph, chain_text = _build_chain_and_subgraph(chain_edges, nodes, props_by_id, slug)

    sp = props_by_id[sym_id]
    structure = describe_node(sp, slug)
    structure.update({
        "path": sp.get("path"), "name": sp.get("name"), "kind": sp.get("kind"),
        "start_line": sp.get("start_line"), "end_line": sp.get("end_line"),
        "language": sp.get("language"),
    })
    q = question or f"Why is the {sp.get('kind', 'symbol')} `{sp.get('name')}` in {file} the way it is?"
    context = _node_facts(nodes, props_by_id)
    if chain_text.strip():
        context += "\n\nRelationships:\n" + chain_text
    answer = await _compose_answer(q, context)
    citations = build_citations([props_by_id[n] for n in nodes], slug)

    # Ranked decision chain: each commit (most-recent first) with its linked PR/issue/author.
    commit_pr = {s: t for s, t, r in chain_edges if r == "part_of"}
    pr_issue = {s: t for s, t, r in chain_edges if r == "closes"}
    commit_author = {s: t for s, t, r in chain_edges if r == "authored_by"}
    ranked_commits = []
    for c in commit_ids:
        pr = commit_pr.get(c)
        iss = pr_issue.get(pr) if pr else None
        ranked_commits.append({
            "commit": describe_node(props_by_id[c], slug),
            "committed_at": props_by_id[c].get("committed_at"),
            "author": describe_node(props_by_id[commit_author[c]], slug) if c in commit_author else None,
            "pull_request": describe_node(props_by_id[pr], slug) if pr else None,
            "issue": describe_node(props_by_id[iss], slug) if iss else None,
        })

    return {
        "repo": slug, "file": file, "found": True, "question": q,
        "symbol": structure, "answer": answer, "chain": chain, "commits": ranked_commits,
        "citations": citations, "subgraph": subgraph, "commit_count": len(commit_ids),
    }


async def repo_subgraph(repo: Optional[str] = None, include_files: bool = False) -> dict[str, Any]:
    """The whole ingested structure for a repo (not a query slice) — for GET /graph.

    File nodes are dropped by default (they're the bulk and least interesting for
    the decision structure); pass include_files=True to keep them.
    """
    nodeset_names = await _list_nodeset_names()
    slug, nodeset_name = _resolve_repo(repo, nodeset_names)
    if repo and nodeset_name is None:
        raise ValueError(f"Repo '{repo}' has not been ingested.")
    if nodeset_name is None:
        return {"repo": slug, "subgraph": {"nodes": [], "edges": []}}

    # Scoped load — only this repo's subgraph (edges already canonicalized to
    # the walk edges, single direction).
    props_by_id, edges = await _load_repo_graph(nodeset_name)
    node_ids = {
        nid for nid, p in props_by_id.items()
        if p.get("type") != "NodeSet" and (include_files or p.get("type") != "File")
    }
    chain_edges = [(s, t, r) for s, t, r in edges if s in node_ids and t in node_ids]
    subgraph = {
        "nodes": [{"id": nid, **describe_node(props_by_id[nid], slug)} for nid in node_ids],
        "edges": [{"source": s, "target": t, "relation": r} for s, t, r in chain_edges],
    }
    return {"repo": slug, "subgraph": subgraph}


def _print(result: dict[str, Any]) -> None:
    print(f"\nQ: {result['question']}  [repo: {result['repo']}]\n")
    print("ANSWER:\n" + result["answer"] + "\n")
    if result["chain"]:
        print(f"PROVENANCE CHAIN ({len(result['chain'])} edges):")
        for link in result["chain"]:
            print(f"  • {link['source']['label']}  --{link['relation']}-->  {link['target']['label']}")
    print(f"\nCITATIONS ({len(result['citations'])}):")
    for c in result["citations"]:
        print(f"  [{c['type']}] {c['label']}" + (f"  {c['url']}" if c["url"] else ""))


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask Relic why code is the way it is.")
    parser.add_argument("question", help="Plain-English 'why' question")
    parser.add_argument("--repo", help="owner/name (needed if multiple repos are ingested)")
    parser.add_argument("--top-k", type=int, default=10, help="entry nodes from vector search")
    args = parser.parse_args()
    result = asyncio.run(answer_question(args.question, repo=args.repo, top_k=args.top_k))
    _print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
