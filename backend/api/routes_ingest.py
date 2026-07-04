"""Ingest routes — async wrapper over backend.graph.builder.build_graph.

Ingestion (fetch + embed) is slow, so POST /ingest kicks it off in the
background and returns immediately with a repo_id; the client polls
GET /ingest/{repo_id}/status for progress and the final counts. Jobs are held
in a simple in-memory store (fine for a single-process demo).
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException

from backend import config  # noqa: F401  (sets Cognee env before cognee import)
from backend.api.schemas import IngestRequest, IngestStartResponse, IngestStatusResponse
from backend.graph.builder import build_graph
from backend.ingestion.github_client import GitHubError, parse_repo_url

router = APIRouter()

# repo_id ("owner/name") -> job dict. In-memory; resets on restart.
_JOBS: dict[str, dict[str, Any]] = {}


async def _run_ingest(repo_id: str, repo_url: str, depth: str) -> None:
    limits = config.INGEST_DEPTHS.get(depth, config.INGEST_DEPTHS["standard"])
    try:
        summary = await build_graph(repo_url, **limits)
        _JOBS[repo_id] = {"status": "done", **summary}
    except Exception as exc:  # GitHub / Cognee / mapping failure
        _JOBS[repo_id] = {"status": "error", "error": str(exc)}


@router.post("/ingest", response_model=IngestStartResponse)
async def ingest(req: IngestRequest) -> IngestStartResponse:
    try:
        owner, name = parse_repo_url(req.repo_url)
    except GitHubError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    repo_id = f"{owner}/{name}"

    _JOBS[repo_id] = {"status": "processing"}
    asyncio.create_task(_run_ingest(repo_id, req.repo_url, req.depth))
    return IngestStartResponse(repo_id=repo_id, status="processing")


@router.get("/ingest/{repo_id:path}/status", response_model=IngestStatusResponse)
async def ingest_status(repo_id: str) -> IngestStatusResponse:
    job = _JOBS.get(repo_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"No ingest found for {repo_id}")
    return IngestStatusResponse(
        status=job["status"],
        repo=job.get("repo"),
        node_count=job.get("node_count"),
        node_types=job.get("node_types", {}),
        repo_totals=job.get("repo_totals", {}),
        edge_labels=job.get("edge_labels", {}),
        error=job.get("error"),
    )
