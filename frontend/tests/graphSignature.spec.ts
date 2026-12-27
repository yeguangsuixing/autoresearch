import { describe, expect, it } from 'vitest'
import type { GraphData } from '../src/api/types'
import { graphDataSignature } from '../src/utils/graphSignature'

function sample(): GraphData {
  return {
    goal_id: 4,
    mode: 'focus',
    hist_count: 2,
    live_count: 1,
    ghost_count: 0,
    node_count: 3,
    hidden_count: 0,
    nodes: [
      { key: 'base', type: 'base', serial: 0, label: '基线', status: 'base', status_text: '基线', kind_name: '基线', primary_value: '91.00%', title: 'base' },
      { key: 'exp-1', type: 'exp', serial: 1, label: '1', status: 'top', status_text: '刷新最佳', kind_name: '几何增强', primary_value: '92.10%', exp_id: 11, title: 'e1' },
      { key: 'exp-2', type: 'exp', serial: 2, label: '2', status: 'live', status_text: '训练中 30%', kind_name: '通道剪枝', primary_value: '训练中 30%', exp_id: 12, title: 'e2', progress: 30 },
    ],
    edges: [
      { source: 'base', target: 'exp-1', type: 'inherit', best: true },
      { source: 'exp-1', target: 'exp-2', type: 'inherit', best: false },
    ],
  } as GraphData
}

describe('graphDataSignature', () => {
  it('同一内容的新对象签名相同（与键序、undefined 字段无关）', () => {
    const a = sample()
    const b = {
      edges: sample().edges.map((e) => ({ best: e.best, type: e.type, target: e.target, source: e.source })),
      nodes: sample().nodes.map((n) => Object.fromEntries(Object.entries(n).reverse())),
      hidden_count: 0,
      node_count: 3,
      ghost_count: 0,
      live_count: 1,
      hist_count: 2,
      mode: 'focus',
      goal_id: 4,
      extra_undefined: undefined,
    }
    expect(graphDataSignature(a)).toBe(graphDataSignature(b as unknown as GraphData))
  })

  it('节点字段变化 / 边变化 / 模式变化 / 计数变化 时签名不同', () => {
    const base = sample()
    const baseSig = graphDataSignature(base)

    const progress = sample()
    progress.nodes[2].progress = 60
    expect(graphDataSignature(progress)).not.toBe(baseSig)

    const edge = sample()
    edge.edges[1].best = true
    expect(graphDataSignature(edge)).not.toBe(baseSig)

    const mode = sample()
    mode.mode = 'recent'
    expect(graphDataSignature(mode)).not.toBe(baseSig)

    const count = sample()
    count.hist_count = 3
    expect(graphDataSignature(count)).not.toBe(baseSig)

    const added = sample()
    added.nodes.push({ ...added.nodes[2], key: 'exp-3', serial: 3, exp_id: 13 })
    expect(graphDataSignature(added)).not.toBe(baseSig)
  })

  it('null / undefined 映射为空签名，与任何实际数据都不同', () => {
    expect(graphDataSignature(null)).toBe('')
    expect(graphDataSignature(undefined)).toBe('')
    expect(graphDataSignature(sample())).not.toBe('')
  })
})
