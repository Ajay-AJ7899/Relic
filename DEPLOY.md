# Deploying Relic

Relic has two deployable pieces: the **FastAPI backend** (Docker) and the **React
frontend** (static). Below: a hosted demo on Render + Vercel, plus the **Cognee
Cloud** integration for the cloud track.

---

## 1. Backend → Render (Docker)

The repo ships a [`backend/Dockerfile`](backend/Dockerfile) and a
[`render.yaml`](render.yaml) blueprint.

**Blueprint (easiest):** Render dashboard → **New → Blueprint** → pick this repo.
It reads `render.yaml`. Then set the `sync: false` secrets in the dashboard:

| Env var | Value |
| --- | --- |
| `LLM_API_KEY` | your Groq key (`gsk_...`) |
| `GITHUB_TOKEN` | GitHub PAT (`ghp_...`, `public_repo` scope) |
| `COGNEE_SERVICE_URL` | *(cloud track)* your Cognee Cloud URL |
| `COGNEE_API_KEY` | *(cloud track)* your Cognee Cloud API key |

The rest (provider names, fastembed, flags) are baked into `render.yaml`.
Health check: `GET /health`. Note the deployed URL, e.g.
`https://relic-backend.onrender.com`.

> **Manual Docker** (any host — Railway/Fly/VM):
> ```bash
> docker build -f backend/Dockerfile -t relic-backend .
> docker run -p 8000:8000 --env-file .env relic-backend
> ```

**Storage note:** self-hosted Cognee keeps its graph on **local disk**, which is
ephemeral on most PaaS. For a demo that's fine — re-ingest after a restart. For
persistence, either mount a disk at Cognee's data dir **or** enable **Cognee
Cloud** (below), which stores the graph in your managed tenant.

---

## 2. Frontend → Vercel / Netlify (static)

The frontend reads its API base from `VITE_API_BASE` (see
[`frontend/src/api/client.js`](frontend/src/api/client.js)).

**Vercel:** New Project → this repo → Root Directory `frontend` → framework
**Vite**. Add an env var:

```
VITE_API_BASE = https://relic-backend.onrender.com
```

Build `npm run build`, output `dist`. (Netlify is the same: base `frontend`,
build `npm run build`, publish `frontend/dist`.)

Locally, dev needs no `VITE_API_BASE` — Vite proxies `/query`, `/ingest`, `/graph`,
`/health` to `127.0.0.1:8000` (see `vite.config.js`).

---

## 3. Cognee Cloud (cloud track)

Relic builds the graph locally, then **pushes it to your Cognee Cloud tenant**
when credentials are present. Set on the backend:

```
COGNEE_SERVICE_URL = https://<your-tenant>.cognee.ai
COGNEE_API_KEY     = <your cognee cloud api key>
```

With both set, every `/ingest` runs `cognee.push()` to sync the knowledge graph
to your managed tenant (best-effort — a sync failure never breaks a local
ingest). Without them, Relic runs fully self-hosted (the open-source track).
The `/ingest` status includes a `cloud_sync` field reporting the result.

---

## Quick checklist
- [ ] Backend deployed, `/health` returns `{"status":"ok"}`
- [ ] `LLM_API_KEY` + `GITHUB_TOKEN` set on the backend
- [ ] Frontend deployed with `VITE_API_BASE` → backend URL
- [ ] *(cloud track)* `COGNEE_SERVICE_URL` + `COGNEE_API_KEY` set → graphs sync
