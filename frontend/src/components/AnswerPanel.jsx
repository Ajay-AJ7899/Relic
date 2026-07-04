import { colorFor } from '../entities'

// Highlight PR/issue refs (#123), commit SHAs, and @handles inside the answer.
const TOKEN = /(#\d+|@[A-Za-z0-9-]+|\b[0-9a-f]{7,40}\b)/g

function Highlighted({ text }) {
  const parts = String(text).split(TOKEN)
  return parts.map((p, i) =>
    TOKEN.test(p) ? <span key={i} className="hl">{p}</span> : <span key={i}>{p}</span>,
  )
}

function NodeRef({ node }) {
  const inner = <span className="node-ref" style={{ color: colorFor(node.type) }}>{node.label}</span>
  return node.url ? (
    <a href={node.url} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }}>{inner}</a>
  ) : inner
}

export default function AnswerPanel({ result, showAnswer = true }) {
  const { question, answer, chain } = result
  return (
    <div className="card answer fade-in">
      {showAnswer && <div className="q">Why · {question}</div>}
      {showAnswer && <div className="body"><Highlighted text={answer} /></div>}

      {chain?.length > 0 && (
        <div className="chain">
          <div className="section-label">Provenance chain · {chain.length} links</div>
          {chain.slice(0, 14).map((link, i) => (
            <div className="chain-item" key={i}>
              <NodeRef node={link.source} />
              <span className="rel">{link.relation}</span>
              <NodeRef node={link.target} />
            </div>
          ))}
          {chain.length > 14 && (
            <div className="chain-item" style={{ color: 'var(--faint)' }}>
              +{chain.length - 14} more links in the graph →
            </div>
          )}
        </div>
      )}
    </div>
  )
}
