import { describe, expect, it } from 'vitest'
import { allMetricsBlank, deltaClass, fmtDateTime, fmtDelta, metricText, ratioOf, shortVal, stateClass, statusClass } from '../src/utils/format'
import { layoutGraph } from '../src/utils/graphLayout'
import type { GraphData } from '../src/api/types'

const data: GraphData = {
  goal_id: 1,
  mode: 'focus',
  hist_count: 3,
  live_count: 1,
  ghost_count: 1,
  node_count: 6,
  hidden_count: 0,
  nodes: [
    { key: 'ghost-1', type: 'ghost', serial: 1, label: '#1', status: 'ghost', status_text: '历史来源', kind_name: 'x', primary_value: '90%', exp_id: 1, title: 'g' },
    { key: 'exp-2', type: 'exp', serial: 2, label: '2', status: 'best', status_text: '刷新最佳', kind_name: 'x', primary_value: '91%', exp_id: 2, title: 'e2' },
    { key: 'exp-3', type: 'exp', serial: 3, label: '3', status: 'same', status_text: '未超越', kind_name: 'x', primary_value: '90.5%', exp_id: 3, title: 'e3' },
    { key: 'exp-4', type: 'exp', serial: 4, label: '4', status: 'live', status_text: '训练中 20%', kind_name: 'x', primary_value: '训练中 20%', exp_id: 4, title: 'e4', progress: 20 },
    { key: 'exp-5', type: 'exp', serial: 5, label: '5', status: 'fail', status_text: '失败', kind_name: 'x', primary_value: '无有效指标', exp_id: 5, title: 'e5' },
    { key: 'base', type: 'base', serial: 0, label: '基线', status: 'base', status_text: '基线', kind_name: 'x', primary_value: '90%', title: 'base' },
  ],
  edges: [
    { source: 'ghost-1', target: 'exp-2', type: 'inherit', best: true },
    { source: 'exp-2', target: 'exp-3', type: 'inherit', best: false },
    { source: 'exp-2', target: 'exp-4', type: 'inherit', best: false },
    { source: 'exp-2', target: 'exp-5', type: 'inherit', best: false },
    { source: 'exp-3', target: 'exp-4', type: 'ref', best: false },
    { source: 'base', target: 'exp-5', type: 'inherit', best: false },
  ],
}

describe('graphLayout', () => {
  it('assigns depth columns and keeps ghost/base roots', () => {
    const out = layoutGraph(data)
    expect(out.nodes.length).toBe(6)
    expect(out.maxDepth).toBe(2)
    expect(out.positions['ghost-1'].x).toBeLessThan(out.positions['exp-2'].x)
    expect(out.positions['exp-2'].x).toBeLessThan(out.positions['exp-3'].x)
    expect(out.positions['base'].x).toBeLessThan(out.positions['exp-5'].x)
    expect(out.width).toBeGreaterThanOrEqual(560)
    expect(out.height).toBeGreaterThanOrEqual(180)
  })

  it('builds edge paths for known endpoints and skips unknown edges', () => {
    const withDangling: GraphData = {
      ...data,
      edges: [...data.edges, { source: 'missing', target: 'exp-2', type: 'inherit', best: false }],
    }
    const out = layoutGraph(withDangling)
    expect(out.edges.length).toBe(data.edges.length)
    for (const e of out.edges) {
      expect(e.path.startsWith('M')).toBe(true)
      expect(e.path).toContain(' C')
    }
    expect(out.edges.find((e) => e.type === 'inherit' && e.best)?.best).toBe(true)
  })

  it('is deterministic and handles empty graph', () => {
    const a = layoutGraph(data)
    const b = layoutGraph(data)
    expect(a.positions).toEqual(b.positions)
    const empty = layoutGraph({ ...data, nodes: [], edges: [] })
    expect(empty.nodes).toEqual([])
    expect(empty.width).toBe(560)
  })
})

describe('format utils', () => {
  it('formats metric values and deltas', () => {
    expect(shortVal(0, 0, 97.123)).toBe('97.12%')
    expect(shortVal(0, 2, 11.5)).toBe('11.50 ms')
    expect(shortVal(1, 0, 3.348)).toBe('3.348')
    expect(shortVal(0, 0, null)).toBe('—')
    expect(fmtDelta(0, 0, 0.123)).toBe('+0.12 pp')
    expect(fmtDelta(1, 2, -0.04)).toBe('-0.040')
    // 通用领域（domain=2）：前两个指标按 3 位小数，第 3 个按毫秒
    expect(shortVal(2, 0, 0.9123)).toBe('0.912')
    expect(shortVal(2, 2, 18.5)).toBe('18.50 ms')
    expect(fmtDelta(2, 0, 0.0123)).toBe('+0.012')
    expect(fmtDelta(2, 2, -1.5)).toBe('-1.50 ms')
    expect(deltaClass(0, 0, 0.2)).toBe('delta up')
    expect(deltaClass(0, 2, 0.2)).toBe('delta down')
  })

  it('computes ratios from array rows and object rows', () => {
    const rows = [['a', '', '', 3, 0, ''], ['b', '', '', 1, 0, '']]
    expect(ratioOf(rows, rows[0])).toBe('75.0%')
    expect(ratioOf(rows, rows[1])).toBe('25.0%')
    expect(ratioOf([{ weight: 2 }, { weight: 6 }], { weight: 6 })).toBe('75.0%')
    expect(ratioOf([], {})).toBe('0.0%')
  })

  it('maps state and status classes', () => {
    expect(stateClass('研究中')).toBe('state-run')
    expect(stateClass('干预中')).toBe('state-warn')
    // 异步控制操作的过渡状态
    expect(stateClass('暂停中')).toBe('state-warn')
    expect(stateClass('恢复中')).toBe('state-run')
    expect(stateClass('终止中')).toBe('state-stop')
    expect(statusClass('刷新最佳')).toBe('tag best')
    expect(statusClass('失败')).toBe('tag fail')
    expect(statusClass('未超越')).toBe('tag gray')
  })

  it('shows 未测量 for blank metrics without changing 0 formatting', () => {
    expect(metricText(null)).toBe('未测量')
    expect(metricText(undefined)).toBe('未测量')
    expect(metricText(Number.NaN)).toBe('未测量')
    expect(metricText(0)).toBe('0.00')
    expect(metricText(0, 0, '%')).toBe('0%')
    expect(metricText(96.2, 2, '%')).toBe('96.20%')
    expect(metricText(3, 0, '次')).toBe('3次')
    expect(metricText(14, 2, 'ms')).toBe('14.00 ms')
    expect(metricText(0.9123, 3)).toBe('0.912')
  })

  it('detects all-blank metric arrays', () => {
    expect(allMetricsBlank(null)).toBe(true)
    expect(allMetricsBlank([])).toBe(true)
    expect(allMetricsBlank([null, undefined])).toBe(true)
    expect(allMetricsBlank([null, Number.NaN])).toBe(true)
    expect(allMetricsBlank([null, 0])).toBe(false)
  })
})

describe('fmtDateTime', () => {
  it('统一输出带日期的时间，兼容 T 分隔与毫秒', () => {
    expect(fmtDateTime('2026-12-23 17:20:26')).toBe('2026-12-23 17:20:26')
    expect(fmtDateTime('2026-12-23T17:20:26')).toBe('2026-12-23 17:20:26')
    expect(fmtDateTime('2026-12-23T17:20:26.789')).toBe('2026-12-23 17:20:26')
    expect(fmtDateTime('2026-12-23 17:20')).toBe('2026-12-23 17:20:00')
  })

  it('short 模式给消息列表用：月-日 时:分:秒', () => {
    expect(fmtDateTime('2026-12-23 17:20:26', { short: true })).toBe('12-23 17:20:26')
  })

  it('空值与无法识别的内容原样返回，不抛错', () => {
    expect(fmtDateTime('')).toBe('')
    expect(fmtDateTime(null)).toBe('')
    expect(fmtDateTime(undefined)).toBe('')
    expect(fmtDateTime('17:20:26')).toBe('17:20:26')
  })
})

describe('identityAccounts', () => {
  it('有演示账号列表时原样返回', async () => {
    const { identityAccounts } = await import('../src/utils/identity')
    const accounts = [{ id: 1, name: '林澈', firm_name: '星河智能' } as any]
    expect(identityAccounts(accounts, { id: 1, name: '林澈' })).toBe(accounts)
  })

  it('列表为空时兜底为当前登录人，不再显示裸 id', async () => {
    const { identityAccounts } = await import('../src/utils/identity')
    const out = identityAccounts([], { id: 7, name: '宋宁', email: 'song@x.com', firm_name: '星河智能', role: 'member', firm_id: 1 })
    expect(out).toHaveLength(1)
    expect(out[0]).toMatchObject({ id: 7, name: '宋宁', firm_name: '星河智能', email: 'song@x.com' })
  })

  it('没有用户时返回空数组', async () => {
    const { identityAccounts } = await import('../src/utils/identity')
    expect(identityAccounts([], null)).toEqual([])
    expect(identityAccounts([], undefined)).toEqual([])
  })
})
