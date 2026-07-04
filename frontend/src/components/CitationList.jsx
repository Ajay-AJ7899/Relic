import { colorFor, tint, ENTITY_ORDER } from '../entities'

export default function CitationList({ citations }) {
  if (!citations?.length) return null

  // Group counts for the header, keep the flat ordered list for display.
  const counts = citations.reduce((acc, c) => ((acc[c.type] = (acc[c.type] || 0) + 1), acc), {})

  return (
    <div className="card cite fade-in">
      <div className="section-label">
        Sources · {citations.length}
        <span style={{ float: 'right', fontWeight: 400, textTransform: 'none', letterSpacing: 0 }}>
          {ENTITY_ORDER.filter((t) => counts[t]).map((t) => `${counts[t]} ${t.toLowerCase()}`).join(' · ')}
        </span>
      </div>
      <div className="cite-list">
        {citations.map((c, i) => {
          const color = colorFor(c.type)
          const Row = c.url ? 'a' : 'div'
          return (
            <Row
              key={i}
              className="cite-item"
              {...(c.url ? { href: c.url, target: '_blank', rel: 'noreferrer' } : {})}
            >
              <span
                className="cite-badge"
                style={{ color, background: tint(color, 0.14), border: `1px solid ${tint(color, 0.3)}` }}
              >
                {c.type}
              </span>
              <span className="cite-label">{c.label}</span>
              {c.url && <span className="cite-arrow">↗</span>}
            </Row>
          )
        })}
      </div>
    </div>
  )
}
