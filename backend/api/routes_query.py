"""POST /query — thin HTTP wrapper over backend.retrieval.query.answer_question.

No retrieval logic here. It optionally normalizes a repo URL to 'owner/name'
(reusing the ingestion parser) and returns the retrieval output unchanged:
{answer, chain, citations, subgraph}.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from backend import config  # noqa: F401  (sets Cognee env before cognee import)
from backend.api.schemas import (
    NaiveQueryResponse,
    QueryRequest,
    QueryResponse,
    SymbolQueryRequest,
    SymbolQueryResponse,
)
from backend.ingestion.github_client import GitHubError, parse_repo_url
from backend.retrieval.naive import naive_answer
from backend.retrieval.query import answer_question, answer_symbol

router = APIRouter()


@router.post("/query", response_model=QueryResponse)
async def query(req: QueryRequest) -> QueryResponse:
    repo = None
    if req.repo_url:
        try:
            owner, name = parse_repo_url(req.repo_url)
            repo = f"{owner}/{name}"
        except GitHubError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    try:
        result = await answer_question(req.question, repo=repo)
    except ValueError as exc:  # e.g. multiple repos ingested, none specified
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    return QueryResponse(
        answer=result["answer"],
        chain=result["chain"],
        citations=result["citations"],
        subgraph=result["subgraph"],
    )


@router.post("/query/naive", response_model=NaiveQueryResponse)
async def query_naive(req: QueryRequest) -> NaiveQueryResponse:
    """Flat vector-RAG baseline over the same data — the side-by-side foil."""
    try:
        result = await naive_answer(req.question)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return NaiveQueryResponse(answer=result["answer"], sources=result["sources"])


@router.post("/query/cloud")
async def query_cloud(req: QueryRequest) -> dict:
    """Answer via Cognee Cloud (recall over the managed tenant) — cloud track.

    Proves the same 'why' question served by the managed Cognee Cloud instance,
    not the local graph. 400 if cloud credentials aren't configured.
    """
    if not config.COGNEE_CLOUD_ENABLED:
        raise HTTPException(status_code=400, detail="Cognee Cloud is not configured on this backend.")
    if not req.repo_url:
        raise HTTPException(status_code=400, detail="repo_url is required for a cloud query.")
    try:
        owner, name = parse_repo_url(req.repo_url)
    except GitHubError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    from backend.graph.cloud import recall_from_cloud

    result = await recall_from_cloud(req.question, f"{owner}/{name}")
    if result is None:
        raise HTTPException(status_code=400, detail="Cognee Cloud is not configured on this backend.")
    if result.get("error"):
        raise HTTPException(status_code=502, detail=f"Cognee Cloud recall failed: {result['error']}")
    return result


@router.post("/query/symbol", response_model=SymbolQueryResponse)
async def query_symbol(req: SymbolQueryRequest) -> SymbolQueryResponse:
    """Anchored, symbol-level 'why' — the decision chain behind one function."""
    repo = None
    if req.repo_url:
        try:
            owner, name = parse_repo_url(req.repo_url)
            repo = f"{owner}/{name}"
        except GitHubError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    try:
        r = await answer_symbol(repo, req.file, symbol=req.symbol, line=req.line, question=req.question)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    return SymbolQueryResponse(
        found=r.get("found", False),
        repo=r.get("repo"), file=r.get("file"), question=r.get("question"),
        symbol=r.get("symbol", {}), answer=r.get("answer"),
        chain=r.get("chain", []), commits=r.get("commits", []),
        citations=r.get("citations", []), subgraph=r.get("subgraph", {}),
        commit_count=r.get("commit_count", 0), error=r.get("error"),
    )
