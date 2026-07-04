import { useMemo, useCallback } from 'react'
import ReactFlow, { Background, Controls, Handle, Position } from 'reactflow'
import 'reactflow/dist/style.css'
import { colorFor, tint, ENTITY_ORDER } from '../entities'

const COL_GAP = 340
const ROW_GAP = 96

// Custom node: colored by entity type, click to open its GitHub source.
function EntityNode({ data }) {
  const color = colorFor(data.type)
  return (
    <div className="rf-node" style={{ borderColor: tint(color, 0.55), boxShadow: `0 0 0 1px ${tint(color, 0.15)}, 0 4px 14px -6px rgba(0,0,0,0.8)` }}>
      <Handle type="target" position={Position.Left} style={{ opacity: 0 }} />
      <span className="nt" style={{ color }}>{data.type}</span>
      <span className="nl">{data.label}</span>
      <Handle type="source" position={Position.Right} style={{ opacity: 0 }} />
    </div>
  )
}

const nodeTypes = { entity: EntityNode }

// Layer nodes into columns by type (Issue → PR → Commit → File → Person),
// vertically centering each column: the decision chain reads left to right.
function layout(subgraph) {
  const present = ENTITY_ORDER.filter((t) => subgraph.nodes.some((n) => n.type === t))
  const byType = Object.fromEntries(present.map((t) => [t, subgraph.nodes.filter((n) => n.type === t)]))
  const maxRows = Math.max(1, ...present.map((t) => byType[t].length))
  const midY = ((maxRows - 1) * ROW_GAP) / 2

  const nodes = []
  present.forEach((type, col) => {
    const list = byType[type]
    const startY = midY - ((list.length - 1) * ROW_GAP) / 2
    list.forEach((n, row) => {
      nodes.push({
        id: n.id,
        type: 'entity',
        position: { x: col * COL_GAP, y: startY + row * ROW_GAP },
        data: { label: n.label, type: n.type, url: n.url },
      })
    })
  })

  const edges = subgraph.edges.map((e, i) => ({
    id: `e${i}`,
    source: e.source,
    target: e.target,
    animated: true,
    style: { stroke: 'rgba(255,255,255,0.16)', strokeWidth: 1.2 },
  }))
  return { nodes, edges }
}

export default function ProvenanceGraph({ subgraph, tall = false }) {
  const { nodes, edges } = useMemo(() => layout(subgraph), [subgraph])
  const onNodeClick = useCallback((_, node) => {
    if (node.data?.url) window.open(node.data.url, '_blank', 'noopener')
  }, [])

  const present = ENTITY_ORDER.filter((t) => subgraph.nodes.some((n) => n.type === t))

  return (
    <div className={`card graph-card fade-in${tall ? ' graph-tall' : ''}`}>
      <div className="graph-head">
        <span className="t">Provenance graph</span>
        <div className="graph-legend">
          {present.map((t) => (
            <span className="leg" key={t}>
              <span className="swatch" style={{ background: colorFor(t) }} />{t}
            </span>
          ))}
        </div>
      </div>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodeClick={onNodeClick}
        fitView
        fitViewOptions={{ padding: 0.12 }}
        minZoom={0.06}
        maxZoom={2.5}
        proOptions={{ hideAttribution: true }}
      >
        <Background color="rgba(255,255,255,0.06)" gap={22} size={1} />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  )
}
