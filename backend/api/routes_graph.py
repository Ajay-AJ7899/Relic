"""GET /graph/{repo_id} — the full ingested subgraph for a repo (PRD /graph).

Unlike /query (which returns only the slice a question walks), this returns the
whole decision structure for the repo's NodeSet, for a full-graph view.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from backend import config  # noqa: F401  (sets Cognee env before cognee import)
from backend.api.schemas import GraphResponse
from backend.retrieval.query import repo_subgraph

router = APIRouter()


@router.get("/graph/{repo_id:path}", response_model=GraphResponse)
async def graph(repo_id: str, files: bool = False) -> GraphResponse:
    """Full subgraph for `owner/name`. Pass ?files=true to include File nodes."""
    try:
        result = await repo_subgraph(repo_id, include_files=files)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return GraphResponse(repo=result["repo"], subgraph=result["subgraph"])
