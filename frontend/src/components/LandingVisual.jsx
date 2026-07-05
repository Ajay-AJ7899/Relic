import { colorFor } from '../entities'

// A self-contained "decision chain" — the actual product, shown as a connected
// provenance walk. No external 3D runtime; it *is* what Relic produces.
const CHAIN = [
  { type: 'Issue', label: 'Issue #52', title: 'Allow empty replacement', rel: 'raised by @abdonrd' },
  { type: 'PullRequest', label: 'PR #53', title: 'Add support for empty separator', rel: 'reviewed by @sindresorhus' },
  { type: 'Commit', label: 'd7bf7cc', title: 'implement empty separator', rel: 'authored by @Arnovsky' },
  { type: 'File', label: 'index.js', title: 'the code that changed', rel: 'lines 57–65' },
]

export default function LandingVisual() {
  return (
    <div className="lv card">
      <div className="lv-head">
        <span className="lv-dot" /><span className="lv-dot" /><span className="lv-dot" />
        <span className="lv-q">why does slugify allow an empty separator?</span>
      </div>
      <div className="lv-chain">
        {CHAIN.map((n, i) => {
          const c = colorFor(n.type)
          return (
            <div className="lv-node" key={n.label} style={{ animationDelay: `${i * 0.12}s` }}>
              <span className="lv-rail" style={{ background: c }} />
              <span className="lv-badge" style={{ color: c, borderColor: c, background: `${c}1a` }}>
                {n.type}
              </span>
              <div className="lv-body">
                <div className="lv-label">{n.label} · <span className="lv-title">{n.title}</span></div>
                <div className="lv-rel">{n.rel}</div>
              </div>
              {i < CHAIN.length - 1 && <span className="lv-arrow">↓</span>}
            </div>
          )
        })}
      </div>
      <div className="lv-foot">4 cited sources · every claim links to GitHub</div>
    </div>
  )
}
