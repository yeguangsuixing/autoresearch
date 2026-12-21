import type { GraphData, GraphEdge, GraphNode } from '../api/types'

export interface PositionedGraph {
  positions: Record<string, { x: number; y: number }>
  nodes: GraphNode[]
  edges: (GraphEdge & { path: string; sx: number; sy: number; tx: number; ty: number })[]
  width: number
  height: number
  maxDepth: number
}

const COL_W = 164
const ROW_H = 68
const PAD_X = 48
const PAD_Y = 54

export function edgePath(sx: number, sy: number, tx: number, ty: number): string {
  const x1 = sx + 22
  const x2 = tx - 22
  const mx = (x1 + x2) / 2
  return `M${x1} ${sy} C${mx} ${sy} ${mx} ${ty} ${x2} ${ty}`
}

export function layoutGraph(data: GraphData): PositionedGraph {
  const nodes = data.nodes || []
  const edges = data.edges || []
  const byKey: Record<string, GraphNode> = {}
  nodes.forEach((n) => (byKey[n.key] = n))
  const children: Record<string, string[]> = {}
  const parentOf: Record<string, string> = {}
  nodes.forEach((n) => (children[n.key] = []))
  edges.filter((e) => e.type === 'inherit').forEach((e) => {
    if (!byKey[e.source] || !byKey[e.target]) return
    if (parentOf[e.target]) return
    parentOf[e.target] = e.source
    children[e.source].push(e.target)
  })
  Object.values(children).forEach((arr) => arr.sort((a, b) => (byKey[a]?.serial ?? 0) - (byKey[b]?.serial ?? 0)))
  const roots = nodes.filter((n) => !parentOf[n.key])
  roots.sort((a, b) => {
    const rank = (n: GraphNode) => (n.type === 'base' ? 0 : n.type === 'ghost' ? 1 : 2)
    return rank(a) - rank(b) || a.serial - b.serial
  })
  const depth: Record<string, number> = {}
  const visit = (key: string, d: number) => {
    if (depth[key] !== undefined) return
    depth[key] = d
    ;(children[key] || []).forEach((k) => visit(k, d + 1))
  }
  roots.forEach((r) => visit(r.key, 0))
  nodes.forEach((n) => {
    if (depth[n.key] === undefined) depth[n.key] = 0
  })
  let maxDepth = 0
  nodes.forEach((n) => (maxDepth = Math.max(maxDepth, depth[n.key])))
  const levels: string[][] = Array.from({ length: maxDepth + 1 }, () => [])
  nodes.forEach((n) => levels[depth[n.key]].push(n.key))
  const order: Record<string, number> = {}
  levels[0].forEach((k, i) => (order[k] = i))
  for (let d = 1; d <= maxDepth; d++) {
    levels[d].sort((a, b) => {
      const pa = order[parentOf[a]] ?? 999
      const pb = order[parentOf[b]] ?? 999
      return pa - pb || (byKey[a]?.serial ?? 0) - (byKey[b]?.serial ?? 0)
    })
    levels[d].forEach((k, i) => (order[k] = i))
  }
  const positions: Record<string, { x: number; y: number }> = {}
  let maxRows = 1
  levels.forEach((arr, d) => {
    maxRows = Math.max(maxRows, arr.length)
    arr.forEach((key, i) => {
      positions[key] = { x: PAD_X + d * COL_W, y: PAD_Y + i * ROW_H }
    })
  })
  const laidEdges = edges
    .filter((e) => positions[e.source] && positions[e.target])
    .map((e) => {
      const a = positions[e.source]
      const b = positions[e.target]
      return { ...e, sx: a.x, sy: a.y, tx: b.x, ty: b.y, path: edgePath(a.x, a.y, b.x, b.y) }
    })
  const width = Math.max(560, PAD_X + maxDepth * COL_W + 150)
  const height = Math.max(180, PAD_Y + (maxRows - 1) * ROW_H + 78)
  const orderedNodes = nodes.slice().sort((a, b) => depth[a.key] - depth[b.key] || (order[a.key] ?? 0) - (order[b.key] ?? 0))
  return { positions, nodes: orderedNodes, edges: laidEdges, width, height, maxDepth }
}
