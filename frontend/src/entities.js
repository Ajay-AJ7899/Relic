// Shared entity colors + helpers so the graph and citations read as one system.
export const ENTITY_COLOR = {
  Issue: '#f87171',        // red
  PullRequest: '#60a5fa',  // blue
  Commit: '#fbbf24',       // amber
  File: '#9ca3af',         // slate grey
  Person: '#86efac',       // light green
}

export const ENTITY_ORDER = ['Issue', 'PullRequest', 'Commit', 'File', 'Person']

export const colorFor = (type) => ENTITY_COLOR[type] || '#9aa0b0'

// Convert a hex to an rgba() string with the given alpha.
export function tint(hex, alpha) {
  const h = hex.replace('#', '')
  const r = parseInt(h.slice(0, 2), 16)
  const g = parseInt(h.slice(2, 4), 16)
  const b = parseInt(h.slice(4, 6), 16)
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}
