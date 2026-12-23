import { beforeAll, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import GraphView from '../src/components/GraphView.vue'
import type { GraphData } from '../src/api/types'

beforeAll(() => {
  class RO {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  ;(globalThis as any).ResizeObserver = RO
})

const condOk = { id: 'c1', text: '唤醒测试集A 唤醒率 ≥ 95%', satisfied: true, missing: false, actual: 96.2, value: 95, op: '≥', unit: '%' }
const condFail = { id: 'c2', text: '误唤醒测试集B 误唤醒次数 ≤ 3', satisfied: false, missing: false, actual: 5, value: 3, op: '≤', unit: '次' }
const condMissing = { id: 'c3', text: '唤醒测试集C 唤醒率 ≥ 90%', satisfied: false, missing: true, actual: null, value: 90, op: '≥', unit: '%' }

const data: any = {
  goal_id: 1, mode: 'focus', hist_count: 3, live_count: 0, ghost_count: 0, node_count: 4, hidden_count: 0,
  nodes: [
    { key: 'base', type: 'base', serial: 0, label: '基线', status: 'base', status_text: '基线', kind_name: '基线', primary_value: '91.00%', title: 'base' },
    {
      key: 'exp-1', type: 'exp', serial: 1, label: '1', status: 'top', status_text: '刷新最佳', kind_name: '唤醒词优化',
      primary_value: '96.20%', exp_id: 11, title: 'e1',
      condition_passed: 2, condition_total: 3, conditions: [condOk, condFail, condMissing],
      test_metrics: { 唤醒测试集A: { wake_rate: 96.2 }, 误唤醒测试集B: { false_wake_count: 5 } },
    },
    {
      key: 'exp-2', type: 'exp', serial: 2, label: '2', status: 'same', status_text: '未超越', kind_name: '唤醒词优化',
      primary_value: '95.10%', exp_id: 12, title: 'e2',
      condition_passed: 3, condition_total: 3, conditions: [condOk, condOk, condOk],
    },
    {
      key: 'exp-3', type: 'exp', serial: 3, label: '3', status: 'fail', status_text: '失败', kind_name: '唤醒词优化',
      primary_value: '无有效指标', exp_id: 13, title: 'e3',
      condition_passed: 0, condition_total: 2, conditions: [condFail, condFail],
    },
    { key: 'exp-4', type: 'exp', serial: 4, label: '4', status: 'same', status_text: '未超越', kind_name: '旧实验', primary_value: '90.00%', exp_id: 14, title: 'e4' },
  ],
  edges: [
    { source: 'base', target: 'exp-1', type: 'inherit', best: true },
    { source: 'exp-1', target: 'exp-2', type: 'inherit', best: false },
    { source: 'exp-1', target: 'exp-3', type: 'inherit', best: false },
    { source: 'exp-1', target: 'exp-4', type: 'inherit', best: false },
  ],
  condition_overview: [
    { id: 'c1', text: '唤醒测试集A 唤醒率 ≥ 95%', metric: 'wake_rate', scope: 'single', tests: ['唤醒测试集A'], op: 'ge', value: 95, unit: '%', best_actual: 96.2, best_serial: 1, satisfied: true },
  ],
} as GraphData

describe('GraphView condition badges', () => {
  it('renders k/n badge with color class and per-condition dots', () => {
    const wrapper = mount(GraphView, { props: { data }, attachTo: document.body })
    const badge = wrapper.find('[data-testid="graph-node-cond-exp-1"]')
    expect(badge.exists()).toBe(true)
    expect(badge.text()).toBe('2/3')
    expect(badge.classes()).toContain('ncond-warn')

    const ok = wrapper.find('[data-testid="graph-node-cond-exp-2"]')
    expect(ok.text()).toBe('3/3')
    expect(ok.classes()).toContain('ncond-ok')

    const fail = wrapper.find('[data-testid="graph-node-cond-exp-3"]')
    expect(fail.text()).toBe('0/2')
    expect(fail.classes()).toContain('ncond-fail')

    // 无 conditions 字段 / base 节点不渲染徽标
    expect(wrapper.find('[data-testid="graph-node-cond-exp-4"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="graph-node-cond-base"]').exists()).toBe(false)

    const dots = wrapper.findAll('[data-testid="graph-node-cond-dots-exp-1"] circle.cond-dot')
    expect(dots.length).toBe(3)
    expect(dots[0].classes()).toContain('satisfied')
    expect(dots[1].classes()).toContain('unsatisfied')
    expect(dots[2].classes()).toContain('missing')
    expect(dots[0].find('title').text()).toContain('唤醒测试集A 唤醒率 ≥ 95%')
    wrapper.unmount()
  })

  it('extends node title with condition results and test metrics, keeps select payload', async () => {
    const wrapper = mount(GraphView, { props: { data }, attachTo: document.body })
    const title = wrapper.find('[data-testid="graph-node-exp-1"] > title').text()
    expect(title).toContain('e1')
    expect(title).toContain('唤醒测试集A 唤醒率 ≥ 95%：96.2% / 要求 ≥ 95% ✓')
    expect(title).toContain('误唤醒测试集B 误唤醒次数 ≤ 3：5次 / 要求 ≤ 3次 ✗')
    expect(title).toContain('测试集指标')
    expect(title).toContain('唤醒测试集A: wake_rate=96.2')

    await wrapper.find('[data-testid="graph-node-exp-1"]').trigger('click')
    const emitted = wrapper.emitted('select')
    expect(emitted).toBeTruthy()
    const payload: any = emitted![0][0]
    expect(payload.exp_id).toBe(11)
    expect(payload.condition_passed).toBe(2)
    expect(payload.condition_total).toBe(3)
    expect(payload.conditions.length).toBe(3)
    wrapper.unmount()
  })

  it('legacy graph without condition fields renders unchanged', () => {
    const legacy: any = {
      ...data,
      nodes: data.nodes.map((n: any) => {
        const { condition_passed, condition_total, conditions, test_metrics, ...rest } = n
        return rest
      }),
    }
    const wrapper = mount(GraphView, { props: { data: legacy }, attachTo: document.body })
    expect(wrapper.findAll('g.gnode').length).toBe(5)
    expect(wrapper.findAll('.ncond').length).toBe(0)
    expect(wrapper.findAll('circle.cond-dot').length).toBe(0)
    wrapper.unmount()
  })
})
