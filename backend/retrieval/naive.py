"""Flat vector-RAG baseline — the honest foil for the demo (PRD §15).

This is deliberately *normal RAG*: embed the question, pull the top-k most
similar node texts by cosine distance, stuff them into the prompt, and let the
LLM answer. No graph traversal, no typed edges, no provenance chain.

Crucially it runs over the *same* embedded data Relic's graph uses (the per-field
node collections: Issue_title, PullRequest_discussion, Commit_message, ...), so a
side-by-side is fair: identical data + embeddings, the only difference is that
Relic walks the graph and this does not. Flat RAG returns lookalike text and
misses the issue -> PR -> commit chain that actually explains *why*.
"""

from __future__ import annotations

from typing import Any

import litellm
from cognee.infrastructure.databases.vector import get_vector_engine
from cognee.infrastructure.llm.config import get_llm_config

from backend import config  # noqa: F401
from backend.retrieval.citations import describe_node
from backend.retrieval.query import _load_graph

# The same node text collections Relic's graph is built from.
# Same collections the graph path searches (import to keep the comparison fair:
# both sides see identical data — the only difference is graph traversal).
from backend.retrieval.query import _ENTRY_COLLECTIONS as _COLLECTIONS

_FLAT_SYSTEM = (
    "You are a helpful coding assistant. Answer the user's question using the "
    "retrieved snippets below. Be concise."
)


def _node_text(props: dict[str, Any]) -> str:
    t = props.get("type")
    if t == "Issue":
        disc = (props.get("discussion") or "").strip()
        tail = f" Comments: {disc}" if disc and disc != (props.get("title") or "") else ""
        return f"Issue #{props.get('number')}: {props.get('title')}. {props.get('body') or ''}{tail}".strip()
    if t == "PullRequest":
        return f"PR #{props.get('number')}: {props.get('title')}. {props.get('discussion') or ''}".strip()
    if t == "Commit":
        return f"Commit {(props.get('sha') or '')[:7]}: {props.get('message')}".strip()
    if t == "Symbol":
        return f"Symbol {props.get('kind')} {props.get('name')} in {props.get('path')}"
    if t == "File":
        return f"File {props.get('path')}"
    if t == "Person":
        return f"Person @{props.get('handle')}"
    return props.get("name") or ""


async def naive_answer(question: str, top_k: int = 8) -> dict[str, Any]:
    """Flat vector RAG over the node collections — no graph walk."""
    props_by_id, _edges, _ns = await _load_graph()
    engine = get_vector_engine()

    # Retrieve top hits per collection, keep the best (smallest) distance per node.
    best: dict[str, float] = {}
    for collection in _COLLECTIONS:
        try:
            hits = await engine.search(collection, query_text=question, limit=top_k)
        except Exception:
            continue  # collection may not exist for an empty field
        for h in hits:
            nid = str(getattr(h, "id", None))
            score = getattr(h, "score", 1.0)
            if nid in props_by_id and (nid not in best or score < best[nid]):
                best[nid] = score

    ranked = sorted(best.items(), key=lambda kv: kv[1])[:top_k]

    sources: list[dict[str, Any]] = []
    context_lines: list[str] = []
    for nid, _score in ranked:
        props = props_by_id[nid]
        text = _node_text(props)
        context_lines.append(f"- {text}")
        desc = describe_node(props, "")  # label only; flat RAG has no real provenance
        sources.append({"type": desc["type"], "label": desc["label"], "snippet": text[:200]})

    context = "\n".join(context_lines) if context_lines else "(no relevant snippets found)"

    cfg = get_llm_config()
    resp = await litellm.acompletion(
        model=cfg.llm_model,
        api_key=cfg.llm_api_key,
        messages=[
            {"role": "system", "content": _FLAT_SYSTEM},
            {"role": "user", "content": f"Snippets:\n{context}\n\nQuestion: {question}"},
        ],
        temperature=0,
    )
    answer = resp.choices[0].message.content.strip()

    # Deliberately no chain / no linked citations / no subgraph — that's the point.
    return {"question": question, "mode": "flat", "answer": answer, "sources": sources}
