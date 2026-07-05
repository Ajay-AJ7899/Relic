// Thin fetch wrappers over the Relic FastAPI backend.
// In dev, Vite proxies /health, /ingest, /query to the backend (see vite.config.js).
// Override the base for a deployed backend with VITE_API_BASE.

const BASE = import.meta.env.VITE_API_BASE ?? ''

async function post(path, body, { retryOnNetworkError = true } = {}) {
  let res
  try {
    res = await fetch(`${BASE}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
  } catch (err) {
    // A network-level failure (TypeError: Failed to fetch) usually means the
    // free-tier backend was asleep. Wait a beat and retry once — our requests
    // are idempotent (deterministic node IDs), so a retry is safe.
    if (retryOnNetworkError && err instanceof TypeError) {
      await new Promise((r) => setTimeout(r, 4000))
      return post(path, body, { retryOnNetworkError: false })
    }
    throw err
  }
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    throw new Error(data?.detail || `Request failed (${res.status})`)
  }
  return data
}

export async function checkHealth() {
  try {
    const res = await fetch(`${BASE}/health`)
    return res.ok
  } catch {
    return false
  }
}

// Poll /health until it responds or attempts run out. Handles the free-tier
// cold start, where the backend can take ~50s to wake (and returns a
// header-less 502 in the meantime, which the browser reports as a fetch error).
export async function waitForHealth(isActive = () => true, attempts = 22, interval = 3000) {
  for (let i = 0; i < attempts; i++) {
    if (!isActive()) return false
    if (await checkHealth()) return true
    await new Promise((r) => setTimeout(r, interval))
  }
  return false
}

// Kicks off ingestion (async) -> { repo_id, status: "processing" }
export function ingestRepo(repoUrl, depth = 'standard') {
  return post('/ingest', { repo_url: repoUrl, depth })
}

// Poll ingest progress -> { status, repo, node_types, repo_totals, ... }
export async function getIngestStatus(repoId) {
  const res = await fetch(`${BASE}/ingest/${repoId}/status`)
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data?.detail || `Status check failed (${res.status})`)
  return data
}

// Full ingested subgraph for a repo -> { repo, subgraph }
export async function getGraph(repoId, files = false) {
  const res = await fetch(`${BASE}/graph/${repoId}${files ? '?files=true' : ''}`)
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data?.detail || `Graph load failed (${res.status})`)
  return data
}

// -> { answer, chain, citations, subgraph }
export function askQuestion(question, repoUrl) {
  return post('/query', { question, repo_url: repoUrl || null })
}

// Flat vector-RAG baseline (the side-by-side foil) -> { answer, sources }
export function askNaive(question, repoUrl) {
  return post('/query/naive', { question, repo_url: repoUrl || null })
}

// Answer via Cognee Cloud — recall over the managed tenant -> { source, dataset, answers }
export function askCloud(question, repoUrl) {
  return post('/query/cloud', { question, repo_url: repoUrl || null })
}

// Anchored, symbol-level "why" -> { found, symbol, answer, chain, citations, subgraph, commits }
export function askSymbol({ file, symbol, repoUrl }) {
  return post('/query/symbol', { file, symbol: symbol || null, repo_url: repoUrl || null })
}
