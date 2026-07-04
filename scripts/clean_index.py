"""Remove stray Cognee cognify nodes from the local index.

Earlier CHUNKS/RAG_COMPLETION experiments left Entity / EntityType / DocumentChunk
/ TextDocument / TextSummary nodes in the graph + their vectors in Cognee's default
collections. Relic's retrieval no longer reads those collections, but this scrubs
them so full-graph reads and any future cognify-based search stay clean.

Run:  python scripts/clean_index.py
"""

import asyncio
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import config  # noqa: F401,E402  (Cognee env before cognee import)

from cognee.infrastructure.databases.graph import get_graph_engine
from cognee.infrastructure.databases.vector import get_vector_engine

# Node types Relic owns; everything else is cognify pollution.
_RELIC_TYPES = {"File", "Commit", "PullRequest", "Issue", "Person", "Symbol", "NodeSet"}

# Cognee's default collections that may hold pollution vectors.
_COGNIFY_COLLECTIONS = [
    "Entity_name", "EntityType_name", "DocumentChunk_text",
    "TextDocument_name", "TextSummary_text", "Document_name",
]


async def clean_pollution() -> int:
    engine = await get_graph_engine()
    nodes, _ = await engine.get_graph_data()

    pollution = [str(nid) for nid, p in nodes if (p or {}).get("type") not in _RELIC_TYPES]
    if not pollution:
        print("Index is clean — no non-Relic nodes found.")
        return 0
    print(f"Removing {len(pollution)} non-Relic (cognify) nodes...")

    # 1. Drop their vectors from the cognify collections.
    ids_uuid = []
    for i in pollution:
        try:
            ids_uuid.append(uuid.UUID(i))
        except ValueError:
            pass
    vector = get_vector_engine()
    for collection in _COGNIFY_COLLECTIONS:
        try:
            await vector.delete_data_points(collection, ids_uuid)
        except Exception:
            pass  # collection may not exist

    # 2. Delete the nodes from the graph.
    await engine.delete_nodes(pollution)
    print(f"Removed {len(pollution)} pollution nodes + their vector entries.")
    return len(pollution)


if __name__ == "__main__":
    asyncio.run(clean_pollution())
