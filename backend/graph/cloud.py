"""Optional Cognee Cloud sync (cloud track).

Relic's primary graph is built locally with the low-level `add_data_points()`
path. That path writes DataPoints straight into the graph engine and never
registers a Cognee *dataset*, so `cognee.push()` (which exports a dataset) has
nothing to export -- it 404s on a missing dataset.

So instead of pushing the raw graph, we mirror the repo's **decision chains**
into the managed tenant with `cognee.remember()`: each pull request (with the
issue it closes, who opened/reviewed it, and its discussion) and each
standalone issue becomes a provenance memory. `cognee.recall()` can then answer
"why" questions against the cloud tenant -- the same questions Relic answers
locally, now served by Cognee Cloud.

Routing: `cognee.serve(url=..., api_key=...)` connects the SDK to the remote
tenant; subsequent `remember()`/`recall()` calls hit the cloud. We always
`disconnect()` afterward so the long-running backend returns to its local store.

Best-effort and non-fatal: any cloud failure is caught and reported in the
ingest summary; it never breaks local ingestion or retrieval.
"""

from __future__ import annotations

from typing import Any

from backend import config

# Cap how many memories we send per ingest. remember() runs the cloud's
# extraction pipeline per document, so this bounds cloud time/cost per repo.
_MAX_DOCS = 60


def _cloud_dataset(slug: str) -> str:
    """A per-repo dataset name in the tenant (keeps repos separate in the cloud)."""
    return "relic-" + slug.replace("/", "-")


def _handle(node: Any) -> str | None:
    return getattr(node, "handle", None)


def _handles(value: Any) -> list[str]:
    if not value:
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    return [h for h in (_handle(x) for x in items) if h]


def decision_documents(points: list, slug: str) -> list[str]:
    """Turn the mapped graph into readable provenance docs for cloud memory.

    One doc per PR (the richest provenance unit -- it ties an issue, the people,
    and the discussion together) plus one per issue that no ingested PR closed.
    """
    docs: list[str] = []
    issues_closed_by_pr: set[int] = set()

    for p in points:
        if type(p).__name__ != "PullRequest":
            continue
        parts = [f'In repository {slug}, pull request #{p.number}: "{p.title}".']
        opener = _handle(getattr(p, "opened_by", None))
        if opener:
            parts.append(f"Opened by @{opener}.")
        reviewers = _handles(getattr(p, "reviewed_by", None))
        if reviewers:
            parts.append("Reviewed by " + ", ".join("@" + r for r in reviewers) + ".")
        issue = getattr(p, "closes", None)
        if issue is not None and getattr(issue, "number", None) is not None:
            issues_closed_by_pr.add(issue.number)
            parts.append(
                f'It resolves issue #{issue.number}: "{issue.title}". '
                f"{(getattr(issue, 'body', '') or '')[:400]}"
            )
        discussion = getattr(p, "discussion", "") or ""
        if discussion:
            parts.append("Discussion: " + discussion[:500])
        docs.append(" ".join(parts).strip())

    for p in points:
        if type(p).__name__ != "Issue":
            continue
        if getattr(p, "number", None) in issues_closed_by_pr:
            continue  # already narrated inside its PR doc
        raiser = _handle(getattr(p, "raised_by", None))
        prefix = f"Raised by @{raiser}. " if raiser else ""
        body = (getattr(p, "body", "") or "")[:500]
        docs.append(
            f'In repository {slug}, issue #{p.number}: "{p.title}". {prefix}{body}'.strip()
        )

    return docs[:_MAX_DOCS]


async def sync_to_cloud(points: list, slug: str, *, background: bool = True) -> dict[str, Any]:
    """Mirror this repo's decision chains into Cognee Cloud via remember().

    No-op (with a reason) when cloud credentials aren't configured.
    """
    if not config.COGNEE_CLOUD_ENABLED:
        return {"synced": False, "reason": "COGNEE_SERVICE_URL / COGNEE_API_KEY not set"}

    docs = decision_documents(points, slug)
    if not docs:
        return {"synced": False, "reason": "no provenance documents to sync"}

    dataset = _cloud_dataset(slug)
    import cognee  # env (SERVICE_URL/API_KEY) already set via backend.config

    try:
        await cognee.serve(url=config.COGNEE_SERVICE_URL, api_key=config.COGNEE_API_KEY)
        result = await cognee.remember(docs, dataset_name=dataset, run_in_background=background)
        run_id = getattr(result, "pipeline_run_id", None) or getattr(result, "run_id", None)
        return {
            "synced": True,
            "mode": "remember",
            "dataset": dataset,
            "documents": len(docs),
            "background": background,
            "run_id": str(run_id) if run_id else None,
        }
    except Exception as exc:  # network / auth — never fail the local ingest
        return {"synced": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        try:
            await cognee.disconnect()  # restore local store for the running backend
        except Exception:
            pass


def _recall_text(r: Any) -> str | None:
    """Pull the answer text out of a recall result (dict or typed entry)."""
    if isinstance(r, dict):
        return r.get("text") or r.get("answer") or r.get("content")
    return getattr(r, "text", None) or getattr(r, "answer", None)


async def recall_from_cloud(question: str, slug: str, *, top_k: int = 15) -> dict[str, Any] | None:
    """Answer a 'why' question from the Cognee Cloud tenant via recall().

    Returns None when cloud isn't configured, so callers can fall back to the
    local graph walk.
    """
    if not config.COGNEE_CLOUD_ENABLED:
        return None

    dataset = _cloud_dataset(slug)
    import cognee

    try:
        await cognee.serve(url=config.COGNEE_SERVICE_URL, api_key=config.COGNEE_API_KEY)
        results = await cognee.recall(question, datasets=[dataset], top_k=top_k)
        answers = [_recall_text(r) for r in (results or [])]
        answers = [a for a in answers if a]
        return {"source": "cognee-cloud", "dataset": dataset, "answers": answers}
    except Exception as exc:
        return {"source": "cognee-cloud", "error": f"{type(exc).__name__}: {exc}"}
    finally:
        try:
            await cognee.disconnect()
        except Exception:
            pass
