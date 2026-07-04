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

import asyncio
import re
import time
from typing import Any, Callable, Optional

import httpx

from backend import config

_PAGE_SIZE = 100  # GitHub GraphQL hard cap on `first:` per connection
_REST_BASE = "https://api.github.com"
_COMMIT_FILE_CONCURRENCY = 4  # parallel calls (gentle enough to avoid GitHub's secondary limit)
_MAX_RATE_RETRIES = 6         # retries on 403/429 rate-limit responses
_MAX_WAIT = 75                # cap a single backoff wait (seconds)


async def _request_with_retry(
    client: httpx.AsyncClient, method: str, url: str, *, headers: dict, json: dict | None = None
) -> httpx.Response:
    """Issue a GitHub request, backing off + retrying on primary/secondary rate
    limits (403/429). Respects Retry-After and X-RateLimit-Reset when present."""
    for attempt in range(_MAX_RATE_RETRIES + 1):
        resp = await client.request(method, url, headers=headers, json=json)
        if resp.status_code not in (403, 429) or attempt == _MAX_RATE_RETRIES:
            return resp
        # Figure out how long to wait.
        retry_after = resp.headers.get("Retry-After")
        remaining = resp.headers.get("X-RateLimit-Remaining")
        reset = resp.headers.get("X-RateLimit-Reset")
        body = (resp.text or "").lower()
        if retry_after and retry_after.isdigit():
            wait = float(retry_after)
        elif remaining == "0" and reset:
            wait = max(0.0, float(reset) - time.time()) + 1
        elif "rate limit" in body or "abuse" in body:  # secondary limit, no header
            wait = min(_MAX_WAIT, 2 ** attempt + 5)
        else:
            return resp  # a real 403 (auth/permission), not a rate limit
        await asyncio.sleep(min(wait, _MAX_WAIT))
    return resp

# Diff hunk header: @@ -old_start,old_count +new_start,new_count @@
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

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
        closingIssuesReferences(first: 10) { nodes { number } }
      }
    }
  }
}
"""

_BLOB_QUERY = """
query Blob($owner: String!, $name: String!, $expr: String!) {
  repository(owner: $owner, name: $name) {
    object(expression: $expr) { ... on Blob { text isBinary byteSize } }
  }
}
"""

_ISSUES_QUERY = """
query Issues($owner: String!, $name: String!, $first: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    issues(first: $first, after: $after, orderBy: { field: UPDATED_AT, direction: DESC }) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number title body state
        author { login }
        assignees(first: 10) { nodes { login } }
        comments(first: 50) { nodes { author { login } body } }
      }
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
    resp = await _request_with_retry(
        client, "POST", config.GITHUB_GRAPHQL_URL, headers=headers,
        json={"query": query, "variables": variables},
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


def _parse_hunks(patch: Optional[str]) -> tuple[list[list[int]], list[list[int]]]:
    """Diff patch -> (added_ranges, deleted_ranges) as inclusive [start, end] lines.

    added_ranges are on the NEW file (where lines were added/modified); deleted
    are on the OLD file. A missing count in the header means 1 line; a 0 count
    (pure insertion/deletion on the other side) contributes no range.
    """
    added: list[list[int]] = []
    deleted: list[list[int]] = []
    for line in (patch or "").splitlines():
        m = _HUNK_RE.match(line)
        if not m:
            continue
        old_start, old_count, new_start, new_count = m.groups()
        os_, ns = int(old_start), int(new_start)
        oc = int(old_count) if old_count is not None else 1
        nc = int(new_count) if new_count is not None else 1
        if nc > 0:
            added.append([ns, ns + nc - 1])
        if oc > 0:
            deleted.append([os_, os_ + oc - 1])
    return added, deleted


async def _fetch_commit_files(
    client: httpx.AsyncClient, owner: str, name: str, oid: str, headers: dict
) -> list[dict[str, Any]]:
    """REST: the files a single commit ACTUALLY changed, with per-file line ranges."""
    resp = await _request_with_retry(
        client, "GET", f"{_REST_BASE}/repos/{owner}/{name}/commits/{oid}", headers=headers
    )
    if resp.status_code != 200:
        return []
    changed: list[dict[str, Any]] = []
    for f in resp.json().get("files") or []:
        path = f.get("filename")
        if not path:
            continue
        added, deleted = _parse_hunks(f.get("patch"))
        changed.append({
            "path": path,
            "status": f.get("status"),
            "additions": f.get("additions", 0),
            "deletions": f.get("deletions", 0),
            "added_ranges": added,
            "deleted_ranges": deleted,
        })
    return changed


async def fetch_file_contents(
    owner: str, name: str, paths: list[str], token: str | None = None, ref: str = "HEAD"
) -> dict[str, str]:
    """Fetch each path's text at `ref` (default HEAD) via GraphQL blobs -> {path: text}.

    Paths missing at HEAD (deleted/renamed) or binary are skipped.
    """
    token = token or config.GITHUB_TOKEN
    if not token or not paths:
        return {}
    headers = {"Authorization": f"Bearer {token}", "User-Agent": "relic-ingestion"}
    result: dict[str, str] = {}
    sem = asyncio.Semaphore(_COMMIT_FILE_CONCURRENCY)

    async with httpx.AsyncClient(timeout=60) as client:
        async def one(path: str) -> None:
            async with sem:
                try:
                    data = await _run(client, headers, _BLOB_QUERY,
                                      {"owner": owner, "name": name, "expr": f"{ref}:{path}"})
                except GitHubError:
                    return
                obj = data["repository"].get("object")
                if obj and not obj.get("isBinary") and obj.get("text") is not None:
                    result[path] = obj["text"]

        await asyncio.gather(*(one(p) for p in paths))
    return result


async def fetch_file_contents_at(
    owner: str, name: str, pairs: list[tuple[str, str]], token: str | None = None
) -> dict[tuple[str, str], str]:
    """Fetch each (commit_sha, path)'s text at that revision -> {(sha, path): text}.

    Used for blame-accurate symbol mapping: parse a file as it was AT the commit,
    so a commit's changed lines map to the symbol that contained them then.
    """
    token = token or config.GITHUB_TOKEN
    if not token or not pairs:
        return {}
    headers = {"Authorization": f"Bearer {token}", "User-Agent": "relic-ingestion"}
    result: dict[tuple[str, str], str] = {}
    sem = asyncio.Semaphore(_COMMIT_FILE_CONCURRENCY)

    async with httpx.AsyncClient(timeout=60) as client:
        async def one(sha: str, path: str) -> None:
            async with sem:
                try:
                    data = await _run(client, headers, _BLOB_QUERY,
                                      {"owner": owner, "name": name, "expr": f"{sha}:{path}"})
                except GitHubError:
                    return
                obj = data["repository"].get("object")
                if obj and not obj.get("isBinary") and obj.get("text") is not None:
                    result[(sha, path)] = obj["text"]

        await asyncio.gather(*(one(sha, path) for sha, path in pairs))
    return result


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

    rest_headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "relic-ingestion",
    }

    async with httpx.AsyncClient(timeout=60) as client:
        commits = await _paginate(client, headers, _COMMITS_QUERY, owner, name, commits_conn, commit_limit)
        prs = await _paginate(client, headers, _PRS_QUERY, owner, name,
                              lambda d: d["repository"].get("pullRequests"), pr_limit)
        issues = await _paginate(client, headers, _ISSUES_QUERY, owner, name,
                                 lambda d: d["repository"].get("issues"), issue_limit)

        # Enrich each commit with the files IT actually changed (+ line ranges),
        # which GraphQL can't provide -- one REST call per commit, bounded.
        sem = asyncio.Semaphore(_COMMIT_FILE_CONCURRENCY)

        async def _enrich(node: dict) -> None:
            async with sem:
                node["changedFiles"] = await _fetch_commit_files(
                    client, owner, name, node["oid"], rest_headers
                )

        await asyncio.gather(*(_enrich(n) for n in commits))

    return {
        "nameWithOwner": f"{owner}/{name}",
        "defaultBranchRef": {"target": {"history": {"nodes": commits}}},
        "pullRequests": {"nodes": prs},
        "issues": {"nodes": issues},
    }
