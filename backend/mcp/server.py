"""Relic MCP server (PRD F7).

Exposes the provenance graph as an MCP tool a coding assistant calls mid-task:
`get_decision_context(file, symbol_or_line, repo)` returns, for a code location,
(a) the symbol's structure (where it is) and (b) its ranked decision chain
(commits -> PRs -> issues, why it's like this) with citations.

Run as an MCP server (stdio):  python -m backend.mcp.server
"""

from __future__ import annotations

from typing import Any, Optional

from backend import config  # noqa: F401  (sets Cognee env before cognee import)

from mcp.server.fastmcp import FastMCP

from backend.retrieval.query import answer_symbol

mcp = FastMCP("relic")


@mcp.tool()
async def get_decision_context(
    file: str, symbol_or_line: str, repo: Optional[str] = None
) -> dict[str, Any]:
    """Why is this code the way it is? Walk the decision chain behind a symbol.

    Call this before editing a function to understand the history and constraints
    that shaped it.

    Args:
        file: repo-relative path, e.g. "index.js".
        symbol_or_line: a function/method/class name (e.g. "run") OR a line
            number (e.g. "42") to resolve to the enclosing symbol.
        repo: "owner/name" (optional if only one repo is ingested).

    Returns:
        { found, symbol: {name, kind, path, start_line, end_line, url},
          why: <grounded explanation>,
          decision_chain: [ {commit, committed_at, author, pull_request, issue} ]
            ranked most-recent first,
          citations: [ {type, label, url} ] }
    """
    symbol = symbol_or_line if not symbol_or_line.isdigit() else None
    line = int(symbol_or_line) if symbol_or_line.isdigit() else None

    result = await answer_symbol(repo, file, symbol=symbol, line=line)
    if not result.get("found"):
        return {"found": False, "error": result.get("error", "Symbol not found.")}

    return {
        "found": True,
        "repo": result["repo"],
        "symbol": result["symbol"],          # structure: where the code is
        "why": result["answer"],             # grounded explanation
        "decision_chain": result["commits"],  # ranked commits -> PR -> issue
        "citations": result["citations"],    # every claim linkable to GitHub
    }


if __name__ == "__main__":
    mcp.run()  # stdio transport
