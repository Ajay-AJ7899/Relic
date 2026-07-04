// The demo money-shot: same question, flat vector RAG vs Relic's graph walk.
export default function ComparePanel({ flat, relic }) {
  return (
    <div className="compare fade-in">
      <div className="cmp-card flat">
        <div className="cmp-head">
          <span className="cmp-tag flat">Flat vector RAG</span>
          <span className="cmp-sub">keyword-similar text → summarize</span>
        </div>
        <div className="cmp-body">{flat.answer}</div>
        <div className="cmp-foot bad">
          ✕ No provenance · {flat.sources?.length || 0} text snippets, nothing links back
        </div>
      </div>

      <div className="cmp-vs">vs</div>

      <div className="cmp-card relic">
        <div className="cmp-head">
          <span className="cmp-tag relic">Relic · graph walk</span>
          <span className="cmp-sub">traverses the decision chain</span>
        </div>
        <div className="cmp-body">{relic.answer}</div>
        <div className="cmp-foot good">
          ✓ {relic.citations?.length || 0} cited sources · {relic.chain?.length || 0}-link chain, every claim clickable
        </div>
      </div>
    </div>
  )
}
