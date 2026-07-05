"""Optional Cognee Cloud sync (cloud track).

When COGNEE_SERVICE_URL + COGNEE_API_KEY are set, an ingested graph is pushed to
your managed Cognee Cloud tenant via cognee.push(). Best-effort and non-fatal:
a failure here never breaks local ingestion or retrieval.
"""

from __future__ import annotations

from typing import Any

from backend import config


async def sync_to_cloud(dataset: str = "main_dataset") -> dict[str, Any]:
    """Push the local knowledge graph to Cognee Cloud. No-op without credentials."""
    if not config.COGNEE_CLOUD_ENABLED:
        return {"synced": False, "reason": "COGNEE_SERVICE_URL / COGNEE_API_KEY not set"}
    try:
        import cognee  # reads COGNEE_SERVICE_URL + COGNEE_API_KEY from env
        result = await cognee.push(dataset)
        return {"synced": True, "detail": str(result)}
    except Exception as exc:  # network / auth / dataset issue — don't fail ingest
        return {"synced": False, "error": str(exc)}
