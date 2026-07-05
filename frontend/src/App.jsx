import { useState, useEffect } from 'react'
import { checkHealth, waitForHealth, ingestRepo, getIngestStatus, getGraph, askQuestion, askNaive, askSymbol, askCloud } from './api/client'
import { colorFor, ENTITY_ORDER } from './entities'
import RepoInput from './components/RepoInput'
import AnswerPanel from './components/AnswerPanel'
import CitationList from './components/CitationList'
import ProvenanceGraph from './components/ProvenanceGraph'
import ComparePanel from './components/ComparePanel'
import LandingVisual from './components/LandingVisual'

const STEPS = [
  { n: '01', t: 'Point at a repo', d: 'Paste any public GitHub repo. Relic pulls its commits, PRs, issues and people into a typed knowledge graph — down to the function.' },
  { n: '02', t: 'Walk the chain', d: 'Ask why a file or function is the way it is. Relic traverses the real relationships — commit → PR → issue → person — not keyword lookalikes.' },
  { n: '03', t: 'Get cited answers', d: 'Every claim links back to the exact PR, issue, commit or person on GitHub. Grounded in the graph, never invented.' },
]

const SAMPLE_QUESTIONS = [
  'Why is this project built the way it is?',
  'Why was the most contested change made?',
  'What decisions shaped the core file?',
]

export default function App() {
  const [health, setHealth] = useState(null)
  const [summary, setSummary] = useState(null)   // ingest response
  const [ingesting, setIngesting] = useState(false)
  const [question, setQuestion] = useState('')
  const [asking, setAsking] = useState(false)
  const [result, setResult] = useState(null)
  const [naive, setNaive] = useState(null)
  const [compareMode, setCompareMode] = useState(false)
  const [cloudMode, setCloudMode] = useState(false)
  const [cloudResult, setCloudResult] = useState(null)   // Cognee Cloud recall
  const [fullGraph, setFullGraph] = useState(null)
  const [error, setError] = useState(null)
  const [mode, setMode] = useState('repo')       // 'repo' | 'symbol'
  const [symFile, setSymFile] = useState('')
  const [symName, setSymName] = useState('')
  const [symbolInfo, setSymbolInfo] = useState(null)

  // On load, check health once. If the (free-tier) backend is asleep, show a
  // "waking…" state and keep polling instead of flashing "API offline".
  useEffect(() => {
    let active = true
    ;(async () => {
      if (await checkHealth()) { if (active) setHealth(true); return }
      if (active) setHealth('waking')
      const ok = await waitForHealth(() => active)
      if (active) setHealth(ok)
    })()
    return () => { active = false }
  }, [])

  async function handleIngest(repoUrl, depth) {
    setError(null); setResult(null); setNaive(null); setFullGraph(null); setCloudResult(null); setIngesting(true)
    try {
      // The free-tier backend may be asleep — wake it before ingesting so the
      // first request doesn't fail on a cold start.
      if (health !== true) {
        setHealth('waking')
        const awake = await waitForHealth(() => true)
        setHealth(awake)
        if (!awake) throw new Error('Backend is still waking up — give it a few seconds and try again.')
      }
      const { repo_id } = await ingestRepo(repoUrl, depth)
      // Ingestion runs in the background; poll until it's done.
      for (;;) {
        await new Promise((r) => setTimeout(r, 2000))
        const s = await getIngestStatus(repo_id)
        if (s.status === 'done') { setSummary(s); break }
        if (s.status === 'error') throw new Error(s.error || 'Ingestion failed')
      }
    } catch (e) {
      setError(e.message || 'Ingestion failed')
    } finally {
      setIngesting(false)
    }
  }

  async function loadFullGraph() {
    if (!summary) return
    setError(null); setResult(null); setNaive(null)
    try {
      setFullGraph(await getGraph(summary.repo))
    } catch (e) {
      setError(e.message || 'Failed to load full graph')
    }
  }

  async function handleAsk(q) {
    const query = (q ?? question).trim()
    if (!query || asking) return
    setQuestion(query); setError(null); setAsking(true); setResult(null); setNaive(null); setCloudResult(null)
    // Cognee Cloud recall runs in parallel and is best-effort — it never blocks
    // or fails the local graph-walk answer.
    if (cloudMode) {
      setCloudResult({ loading: true })
      askCloud(query, summary.repo)
        .then(setCloudResult)
        .catch((e) => setCloudResult({ error: e.message || 'Cloud recall failed' }))
    }
    try {
      if (compareMode) {
        const [relic, flat] = await Promise.all([
          askQuestion(query, summary.repo),
          askNaive(query, summary.repo),
        ])
        setResult(relic); setNaive(flat)
      } else {
        setResult(await askQuestion(query, summary.repo))
      }
    } catch (e) {
      setError(e.message || 'Query failed')
    } finally {
      setAsking(false)
    }
  }

  async function handleAskSymbol() {
    const file = symFile.trim(); const symbol = symName.trim()
    if (!file || !symbol || asking) return
    setError(null); setAsking(true); setResult(null); setNaive(null); setSymbolInfo(null); setFullGraph(null)
    try {
      const r = await askSymbol({ file, symbol, repoUrl: summary.repo })
      if (!r.found) { setError(r.error || 'Symbol not found'); return }
      setSymbolInfo(r.symbol)
      setResult({ answer: r.answer, chain: r.chain, citations: r.citations, subgraph: r.subgraph, question: r.question })
    } catch (e) {
      setError(e.message || 'Symbol query failed')
    } finally {
      setAsking(false)
    }
  }

  function reset() {
    setSummary(null); setResult(null); setNaive(null); setFullGraph(null); setCloudResult(null)
    setQuestion(''); setSymbolInfo(null); setSymFile(''); setSymName(''); setError(null)
  }

  return (
    <>
      <div className="shell">
        <nav className="nav">
          <div className="brand">
            <img className="brand-mark" src="/relic-icon-green.svg" alt="Relic logo" /> Relic
          </div>
          <div className="nav-right">
            <a className="nav-link" href="https://github.com/Photon079/Relic" target="_blank" rel="noreferrer">GitHub</a>
            <span className="health">
              <span
                className={`dot ${health === true ? 'ok' : health === false ? 'bad' : ''}`}
                style={health === 'waking' ? { background: '#fbbf24' } : undefined}
              />
              {health === true ? 'API online'
                : health === 'waking' ? 'waking backend…'
                : health === false ? 'API offline'
                : 'connecting…'}
            </span>
          </div>
        </nav>
      </div>

      <main className="shell">
        {!summary ? (
          <>
            <section className="hero">
              <div className="hero-grid">
                <div className="hero-copy">
                  <span className="eyebrow">Context layer for codebases · <b>not vector RAG</b></span>
                  <h1 className="title">
                    Why is this code<br />the way it is? <span className="grad">Walk the chain.</span>
                  </h1>
                  <p className="subtitle">
                    Point Relic at a public GitHub repo and it reconstructs the decision trail behind any
                    file — code → commit → PR debate → the issue that forced it → the people who decided.
                  </p>
                  <RepoInput onIngest={handleIngest} busy={ingesting} />
                  {error && <div className="banner" style={{ marginTop: 22 }}>⚠ {error}</div>}
                </div>
                <div className="hero-visual-wrap fade-in"><LandingVisual /></div>
              </div>
            </section>

            <section className="lp-section">
              <div className="lp-kicker">How it works</div>
              <h2 className="lp-h2">From repo to cited answer in three steps.</h2>
              <div className="steps">
                {STEPS.map((s) => (
                  <div className="step card" key={s.n}>
                    <div className="step-n">{s.n}</div>
                    <div className="step-t">{s.t}</div>
                    <div className="step-d">{s.d}</div>
                  </div>
                ))}
              </div>
            </section>

            <section className="lp-section">
              <div className="lp-kicker">Why it's different</div>
              <h2 className="lp-h2">Flat RAG matches words. Relic walks relationships.</h2>
              <div className="vs2">
                <div className="vs2-card">
                  <div className="vs2-tag muted">Flat vector RAG</div>
                  <p>Chops history into chunks and returns whatever <em>sounds</em> similar. It matches words,
                    not relationships — so it can't connect a commit to the issue that forced it, and nothing
                    it says links back to a source.</p>
                  <div className="vs2-foot bad">✕ No provenance · no chain · trust it or don't</div>
                </div>
                <div className="vs2-card accent">
                  <div className="vs2-tag grad-tag">Relic · graph walk</div>
                  <p>Stores typed entities — File, Symbol, Commit, PR, Issue, Person — and traverses the edges
                    between them. Reconstructs the real decision chain, down to the function, and cites every
                    claim back to GitHub.</p>
                  <div className="vs2-foot good">✓ Cited chain · symbol-level · grounded, never invented</div>
                </div>
              </div>
            </section>

            <section className="lp-section">
              <div className="cap-grid">
                {[
                  ['◈', 'Symbol-level history', 'Ask why a single function is the way it is — not the whole file.'],
                  ['⌘', 'MCP for coding agents', 'Claude Code & Cursor call get_decision_context before editing.'],
                  ['⟐', 'Provenance graph', 'See the walked subgraph, every node clickable to GitHub.'],
                  ['⚖', 'Flat-RAG side-by-side', 'Prove the difference live, on the same repo.'],
                ].map(([ic, t, d]) => (
                  <div className="cap card" key={t}>
                    <span className="cap-ic">{ic}</span>
                    <div><div className="cap-t">{t}</div><div className="cap-d">{d}</div></div>
                  </div>
                ))}
              </div>
            </section>
          </>
        ) : (
          <section style={{ padding: '18px 0 40px' }}>
            {/* repo bar with graph stats */}
            <div className="card repo-bar fade-in">
              <div className="repo-id">
                <img className="brand-mark" src="/relic-icon-green.svg" alt="Relic" style={{ width: 24, height: 24 }} />
                <span className="gh">github.com/</span>{summary.repo}
              </div>
              <div className="stats">
                {ENTITY_ORDER.map((t) => summary.node_types?.[t] ? (
                  <span className="stat" key={t} title="ingested / repo total">
                    <span className="swatch" style={{ background: colorFor(t) }} />
                    <b>{summary.node_types[t]}{summary.repo_totals?.[t] ? ` / ${summary.repo_totals[t]}` : ''}</b>
                    {' '}{t.toLowerCase()}s
                  </span>
                ) : null)}
                <button className="btn ghost" style={{ minHeight: 34, padding: '0 14px', fontSize: 13 }} onClick={loadFullGraph}>
                  🕸 Full graph
                </button>
                <button className="btn ghost" style={{ minHeight: 34, padding: '0 14px', fontSize: 13 }} onClick={reset}>
                  ↺ New repo
                </button>
              </div>
            </div>

            {/* question bar */}
            <div className="card card-pad fade-in" style={{ marginBottom: 22 }}>
              <div className="segmented" style={{ marginBottom: 16 }}>
                <button className={`seg ${mode === 'repo' ? 'on' : ''}`} onClick={() => setMode('repo')}>Repo question</button>
                <button className={`seg ${mode === 'symbol' ? 'on' : ''}`} onClick={() => setMode('symbol')}>Symbol (function)</button>
              </div>

              {mode === 'repo' ? (
                <>
                  <div className="input-row" style={{ maxWidth: '100%' }}>
                    <div className="input-wrap">
                      <span className="icon">?</span>
                      <input
                        className="field"
                        placeholder="Ask why… e.g. why does this handle X the way it does?"
                        value={question}
                        disabled={asking}
                        onChange={(e) => setQuestion(e.target.value)}
                        onKeyDown={(e) => e.key === 'Enter' && handleAsk()}
                      />
                    </div>
                    <button className="btn" onClick={() => handleAsk()} disabled={asking || !question.trim()}>
                      {asking ? <><span className="spinner" /> Walking…</> : 'Ask →'}
                    </button>
                  </div>
                  <div className="chips" style={{ justifyContent: 'flex-start', marginTop: 14 }}>
                    {SAMPLE_QUESTIONS.map((q) => (
                      <button key={q} className="chip" disabled={asking} onClick={() => handleAsk(q)}>{q}</button>
                    ))}
                  </div>
                  <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap', marginTop: 16 }}>
                    <label className="toggle">
                      <input type="checkbox" checked={compareMode} onChange={(e) => setCompareMode(e.target.checked)} />
                      <span className="track"><span className="thumb" /></span>
                      ⚖ Compare against flat vector RAG
                    </label>
                    {summary.cloud_sync && (
                      <label className="toggle" title="Answer the same question from your Cognee Cloud tenant (recall)">
                        <input type="checkbox" checked={cloudMode} onChange={(e) => setCloudMode(e.target.checked)} />
                        <span className="track"><span className="thumb" /></span>
                        ☁ Also answer via Cognee Cloud
                      </label>
                    )}
                  </div>
                </>
              ) : (
                <>
                  <div className="input-row" style={{ maxWidth: '100%' }}>
                    <input
                      className="field" style={{ paddingLeft: 16, flex: 1 }}
                      placeholder="file path — e.g. index.js"
                      value={symFile} disabled={asking}
                      onChange={(e) => setSymFile(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && handleAskSymbol()}
                    />
                    <input
                      className="field" style={{ paddingLeft: 16, flex: 1 }}
                      placeholder="function / class — e.g. run"
                      value={symName} disabled={asking}
                      onChange={(e) => setSymName(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && handleAskSymbol()}
                    />
                    <button className="btn" onClick={handleAskSymbol} disabled={asking || !symFile.trim() || !symName.trim()}>
                      {asking ? <><span className="spinner" /> Walking…</> : 'Why? →'}
                    </button>
                  </div>
                  <p className="hint" style={{ textAlign: 'left', marginTop: 12 }}>
                    Anchored on the symbol — returns only the commits that touched <b>that function</b>, not the whole file.
                  </p>
                </>
              )}
            </div>

            {symbolInfo && result && (
              <div className="card card-pad fade-in" style={{ marginBottom: 22, display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                <span className="cite-badge" style={{ color: '#6ee7a8', background: 'rgba(110,231,168,0.14)', border: '1px solid rgba(110,231,168,0.3)' }}>
                  {symbolInfo.kind}
                </span>
                <b style={{ fontFamily: 'var(--mono)', fontSize: 14 }}>{symbolInfo.name}()</b>
                <span style={{ color: 'var(--faint)', fontSize: 13 }}>
                  {symbolInfo.path}:{symbolInfo.start_line}-{symbolInfo.end_line} · {symbolInfo.language}
                </span>
                {symbolInfo.url && (
                  <a className="nav-link" href={symbolInfo.url} target="_blank" rel="noreferrer" style={{ marginLeft: 'auto', fontSize: 13 }}>
                    view on GitHub ↗
                  </a>
                )}
              </div>
            )}

            {error && <div className="banner" style={{ marginBottom: 22 }}>⚠ {error}</div>}

            {/* results */}
            {asking ? (
              <div className="card loading-panel fade-in">
                <span className="ring" />
                <div>Walking the decision chain…</div>
                <div style={{ fontSize: 12.5, color: 'var(--faint)' }}>
                  Vector entry → graph traversal → grounded answer
                </div>
              </div>
            ) : result ? (
              <>
                {naive && <ComparePanel flat={naive} relic={{ ...result, question }} />}
                <div className="workspace">
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
                    <AnswerPanel result={{ ...result, question }} showAnswer={!naive} />
                    <CitationList citations={result.citations} />
                  </div>
                  <ProvenanceGraph subgraph={result.subgraph} />
                </div>
                {cloudResult && (
                  <div className="card card-pad fade-in" style={{ marginTop: 20, borderColor: 'rgba(96,165,250,0.35)' }}>
                    <div className="section-label" style={{ marginBottom: 10, display: 'flex', alignItems: 'center', gap: 8 }}>
                      ☁ Cognee Cloud · recall
                      <span style={{ color: 'var(--faint)', fontWeight: 400, textTransform: 'none', letterSpacing: 0 }}>
                        answered by your managed tenant{cloudResult.dataset ? ` · ${cloudResult.dataset}` : ''}
                      </span>
                    </div>
                    {cloudResult.loading ? (
                      <div style={{ display: 'flex', alignItems: 'center', gap: 10, color: 'var(--muted)' }}>
                        <span className="spinner" /> Recalling from Cognee Cloud…
                      </div>
                    ) : cloudResult.error ? (
                      <div style={{ color: 'var(--faint)', fontSize: 13.5 }}>
                        Cloud recall unavailable — {cloudResult.error}
                      </div>
                    ) : cloudResult.answers?.length ? (
                      <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.6, color: 'var(--text)' }}>
                        {cloudResult.answers[0]}
                      </div>
                    ) : (
                      <div style={{ color: 'var(--faint)', fontSize: 13.5 }}>
                        The tenant returned no memory for this question yet (cloud sync may still be indexing).
                      </div>
                    )}
                  </div>
                )}
              </>
            ) : fullGraph ? (
              <div className="fade-in">
                <div className="section-label" style={{ marginBottom: 10 }}>
                  Full repo graph · {fullGraph.subgraph.nodes.length} nodes / {fullGraph.subgraph.edges.length} edges
                  <span style={{ color: 'var(--faint)', fontWeight: 400, textTransform: 'none', letterSpacing: 0, marginLeft: 8 }}>
                    (files hidden · pan & zoom to explore)
                  </span>
                </div>
                <ProvenanceGraph subgraph={fullGraph.subgraph} tall />
              </div>
            ) : (
              <div className="card loading-panel">
                <div style={{ fontSize: 15, color: 'var(--muted)' }}>Ask a question to walk the graph.</div>
                <div style={{ fontSize: 12.5, color: 'var(--faint)' }}>
                  Every answer is grounded only in the traversed subgraph — or hit <b>🕸 Full graph</b> to see the whole repo.
                </div>
              </div>
            )}
          </section>
        )}
      </main>

      <footer className="foot shell">
        Relic · a context layer for codebases · answers grounded in a typed knowledge graph, never invented.
      </footer>
    </>
  )
}
