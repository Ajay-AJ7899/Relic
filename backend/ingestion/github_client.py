"""GitHub GraphQL ingestion (PRD F1).

Fetches the linked history Relic needs -- commits, pull requests (with review
comments + changed files + linked issues), and issues -- paginating each
connection with cursors so a repo's history can exceed GitHub's 100-per-page
cap. GraphQL is the point: it returns the relationships (commit->PR via
associatedPullRequests, PR->issue via closingIssuesReferences) that flat REST
would make us stitch together client-side.

The three connections are fetched independently and assembled into the same
`repository` dict shape mappers.py expects. Nested connections inside a PR
(reviews, comments, files) are not paginated -- first:100 covers real repos.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Optional

import httpx

from backend import config

_PAGE_SIZE = 100  # GitHub GraphQL hard cap on `first:` per connection

# Recent commits on the default branch. associatedPullRequests links each commit
# back to the PR it landed in (-> part_of / modifies in the mapper).
_COMMITS_QUERY = """
query Commits($owner: String!, $name: String!, $first: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    nameWithOwner
    defaultBranchRef {
      target {
        ... on Commit {
          history(first: $first, after: $after) {
            pageInfo { hasNextPage endCursor }
            nodes {
              oid
              message
              committedDate
              author { name user { login } }
              associatedPullRequests(first: 5) { nodes { number } }
            }
          }
        }
      }
    }
  }
}
"""

_PRS_QUERY = """
query PRs($owner: String!, $name: String!, $first: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(first: $first, after: $after, orderBy: { field: UPDATED_AT, direction: DESC }) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        title
        body
        state
        author { login }
        reviews(first: 50) { nodes { author { login } body state } }
        comments(first: 50) { nodes { author { login } body } }
        files(first: 100) { nodes { path } }
        closingIssuesReferences(first: 10) { nodes { number } }
      }
    }
  }
}
"""

_ISSUES_QUERY = """
query Issues($owner: String!, $name: String!, $first: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    issues(first: $first, after: $after, orderBy: { field: UPDATED_AT, direction: DESC }) {
      pageInfo { hasNextPage endCursor }
      nodes { number title body state author { login } }
    }
  }
}
"""

# Cheap repo-wide counts (one request, no pagination) so the UI can show how
# many of the repo's real total we actually ingested.
_TOTALS_QUERY = """
query Totals($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    issues { totalCount }
    pullRequests { totalCount }
    defaultBranchRef { target { ... on Commit { history { totalCount } } } }
  }
}
"""

_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.)?github\.com[/:]([^/]+)/([^/#?]+?)(?:\.git)?/?$"
)


class GitHubError(RuntimeError):
    """Raised when the GitHub GraphQL API returns an error or no token is set."""


def parse_repo_url(repo_url: str) -> tuple[str, str]:
    """'https://github.com/owner/name' (or 'owner/name') -> ('owner', 'name')."""
    repo_url = repo_url.strip()
    match = _URL_RE.match(repo_url)
    if match:
        return match.group(1), match.group(2)
    if "/" in repo_url and " " not in repo_url:  # bare "owner/name"
        owner, _, name = repo_url.partition("/")
        if owner and name:
            return owner, name.rstrip("/")
    raise GitHubError(f"Could not parse a GitHub owner/name from: {repo_url!r}")


async def _run(client: httpx.AsyncClient, headers: dict, query: str, variables: dict) -> dict:
    resp = await client.post(
        config.GITHUB_GRAPHQL_URL, json={"query": query, "variables": variables}, headers=headers
    )
    if resp.status_code == 401:
        raise GitHubError("GitHub rejected the token (401). Check GITHUB_TOKEN.")
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("errors"):
        raise GitHubError(f"GraphQL errors: {payload['errors']}")
    data = payload.get("data") or {}
    if data.get("repository") is None:
        raise GitHubError("Repository not found or not accessible with this token.")
    return data


async def _paginate(
    client: httpx.AsyncClient,
    headers: dict,
    query: str,
    owner: str,
    name: str,
    extract: Callable[[dict], Optional[dict]],
    limit: int,
) -> list[dict]:
    """Page through one connection with cursors until `limit` nodes or no more."""
    collected: list[dict] = []
    cursor: Optional[str] = None
    while len(collected) < limit:
        page = min(_PAGE_SIZE, limit - len(collected))
        data = await _run(
            client, headers, query,
            {"owner": owner, "name": name, "first": page, "after": cursor},
        )
        connection = extract(data)
        if not connection:  # e.g. an empty repo has no defaultBranchRef
            break
        collected.extend(n for n in connection.get("nodes", []) if n)
        info = connection.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            break
        cursor = info.get("endCursor")
    return collected[:limit]


async def fetch_repo_totals(owner: str, name: str, token: str | None = None) -> dict[str, int]:
    """The repo's real totals (issues / PRs / commits) — one cheap request."""
    token = token or config.GITHUB_TOKEN
    if not token:
        return {}
    headers = {"Authorization": f"Bearer {token}", "User-Agent": "relic-ingestion"}
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            data = await _run(client, headers, _TOTALS_QUERY, {"owner": owner, "name": name})
        except GitHubError:
            return {}
    repo = data["repository"]
    history = ((repo.get("defaultBranchRef") or {}).get("target") or {}).get("history") or {}
    return {
        "Issue": repo["issues"]["totalCount"],
        "PullRequest": repo["pullRequests"]["totalCount"],
        "Commit": history.get("totalCount", 0),
    }


async def fetch_repo(
    owner: str,
    name: str,
    *,
    commit_limit: int = config.DEFAULT_COMMIT_LIMIT,
    pr_limit: int = config.DEFAULT_PR_LIMIT,
    issue_limit: int = config.DEFAULT_ISSUE_LIMIT,
    token: str | None = None,
) -> dict[str, Any]:
    """Fetch commits, PRs, and issues (paginated) and assemble the repository object."""
    token = token or config.GITHUB_TOKEN
    if not token:
        raise GitHubError(
            "No GitHub token. Set GITHUB_TOKEN in .env -- the GraphQL API "
            "rejects unauthenticated requests."
        )
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "relic-ingestion",
    }

    def commits_conn(data: dict) -> Optional[dict]:
        target = (data["repository"].get("defaultBranchRef") or {}).get("target") or {}
        return target.get("history")

    async with httpx.AsyncClient(timeout=60) as client:
        commits = await _paginate(client, headers, _COMMITS_QUERY, owner, name, commits_conn, commit_limit)
        prs = await _paginate(client, headers, _PRS_QUERY, owner, name,
                              lambda d: d["repository"].get("pullRequests"), pr_limit)
        issues = await _paginate(client, headers, _ISSUES_QUERY, owner, name,
                                 lambda d: d["repository"].get("issues"), issue_limit)

    return {
        "nameWithOwner": f"{owner}/{name}",
        "defaultBranchRef": {"target": {"history": {"nodes": commits}}},
        "pullRequests": {"nodes": prs},
        "issues": {"nodes": issues},
    }
