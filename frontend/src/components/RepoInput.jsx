import { useState } from 'react'

const EXAMPLES = ['sindresorhus/slugify', 'expressjs/cors', 'tj/commander.js']

export default function RepoInput({ onIngest, busy }) {
  const [value, setValue] = useState('')
  const [depth, setDepth] = useState('standard')

  const submit = (repo) => {
    const v = (repo ?? value).trim()
    if (v && !busy) onIngest(v, depth)
  }

  return (
    <div className="fade-in">
      <div className="input-row">
        <div className="input-wrap">
          <span className="icon">⎇</span>
          <input
            className="field"
            placeholder="owner/name  or  https://github.com/owner/name"
            value={value}
            disabled={busy}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && submit()}
          />
        </div>
        <button className="btn" onClick={() => submit()} disabled={busy || !value.trim()}>
          {busy ? <><span className="spinner" /> Building graph…</> : 'Build graph →'}
        </button>
      </div>

      <div className="depth-row">
        <span className="depth-label">Depth</span>
        <div className="segmented">
          <button className={`seg ${depth === 'standard' ? 'on' : ''}`} disabled={busy} onClick={() => setDepth('standard')}>
            Standard
          </button>
          <button className={`seg ${depth === 'deep' ? 'on' : ''}`} disabled={busy} onClick={() => setDepth('deep')}>
            Deep
          </button>
        </div>
        <span className="depth-hint">
          {depth === 'standard' ? '~40 PRs · faster' : 'up to 100 commits / PRs / issues · slower, richer'}
        </span>
      </div>

      <div className="chips">
        {EXAMPLES.map((r) => (
          <button key={r} className="chip" disabled={busy} onClick={() => { setValue(r); submit(r) }}>
            {r}
          </button>
        ))}
      </div>
      <p className="hint">Small public repos work best — Relic ingests recent commits, PRs & issues.</p>
    </div>
  )
}
