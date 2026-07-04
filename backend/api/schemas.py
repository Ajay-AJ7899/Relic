"""Request/response models for the Relic HTTP API.

These only describe the wire shape. The response bodies mirror exactly what
backend.graph.builder and backend.retrieval.query already return — the routes
do not reshape that data.
"""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


# --- /ingest ----------------------------------------------------------------
class IngestRequest(BaseModel):
    repo_url: str = Field(..., description="GitHub repo as 'owner/name' or a full URL")
    depth: str = Field("standard", description="'standard' (fast) or 'deep' (up to 100 each, slower)")


class IngestStartResponse(BaseModel):
    # POST /ingest returns immediately; poll /ingest/{repo_id}/status for progress.
    repo_id: str
    status: str  # "processing"


class IngestStatusResponse(BaseModel):
    status: str  # "processing" | "done" | "error"
    repo: Optional[str] = None
    node_count: Optional[int] = None
    node_types: dict[str, int] = {}      # how many of each we ingested
    repo_totals: dict[str, int] = {}     # the repo's real totals (issues/PRs/commits)
    edge_labels: dict[str, int] = {}
    error: Optional[str] = None


class GraphResponse(BaseModel):
    repo: str
    subgraph: dict[str, Any]


# --- /query -----------------------------------------------------------------
class QueryRequest(BaseModel):
    question: str = Field(..., description="Plain-English 'why' question")
    repo_url: Optional[str] = Field(
        None, description="Optional 'owner/name' or URL to scope the query to one repo"
    )


class QueryResponse(BaseModel):
    # Exact shape produced by backend.retrieval.query.answer_question.
    answer: str
    chain: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    subgraph: dict[str, Any]


class NaiveQueryResponse(BaseModel):
    # Flat vector-RAG baseline: an answer + the raw snippets it retrieved.
    # No chain, no linked citations, no subgraph — that absence is the point.
    answer: str
    sources: list[dict[str, Any]]


class SymbolQueryRequest(BaseModel):
    file: str = Field(..., description="repo-relative path, e.g. 'index.js'")
    symbol: Optional[str] = Field(None, description="function/method/class name, e.g. 'run'")
    line: Optional[int] = Field(None, description="line number (resolved to the enclosing symbol)")
    repo_url: Optional[str] = Field(None, description="'owner/name' or URL")
    question: Optional[str] = Field(None, description="optional explicit question")


class SymbolQueryResponse(BaseModel):
    # Anchored, symbol-level "why": that function's own decision chain.
    found: bool
    repo: Optional[str] = None
    file: Optional[str] = None
    question: Optional[str] = None
    symbol: dict[str, Any] = {}
    answer: Optional[str] = None
    chain: list[dict[str, Any]] = []
    commits: list[dict[str, Any]] = []   # ranked commit -> PR -> issue
    citations: list[dict[str, Any]] = []
    subgraph: dict[str, Any] = {}
    commit_count: int = 0
    error: Optional[str] = None


# --- /health ----------------------------------------------------------------
class HealthResponse(BaseModel):
    status: str
