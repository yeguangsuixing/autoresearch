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

const data: GraphData = {
  goal_id: 1, mode: 'focus', hist_count: 2, live_count: 1, ghost_count: 0, node_count: 4, hidden_count: 0,
  nodes: [
    { key: 'base', type: 'base', serial: 0, label: '基线', status: 'base', status_text: '基线', kind_name: '基线', primary_value: '91.00%', title: 'base' },
    { key: 'exp-1', type: 'exp', serial: 1, label: '1', status: 'top', status_text: '刷新最佳', kind_name: '几何增强', primary_value: '92.10%', exp_id: 11, title: 'e1' },
    { key: 'exp-2', type: 'exp', serial: 2, label: '2', status: 'live', status_text: '训练中 30%', kind_name: '通道剪枝', primary_value: '训练中 30%', exp_id: 12, title: 'e2', progress: 30 },
    { key: 'exp-3', type: 'exp', serial: 3, label: '3', status: 'fail', status_text: '失败', kind_name: '学习率衰减', primary_value: '无有效指标', exp_id: 13, title: 'e3' },
  ],
  edges: [
    { source: 'base', target: 'exp-1', type: 'inherit', best: true },
    { source: 'exp-1', target: 'exp-2', type: 'inherit', best: false },
    { source: 'exp-1', target: 'exp-3', type: 'inherit', best: false },
  ],
}

describe('GraphView', () => {
  it('renders nodes/edges and emits select on node click', async () => {
    const wrapper = mount(GraphView, { props: { data }, attachTo: document.body })
    expect(wrapper.findAll('g.gnode').length).toBe(4)
    expect(wrapper.findAll('path.gedge').length).toBe(3)
    expect(wrapper.find('[data-testid="graph-node-exp-2"]').classes()).toContain('st-live')
    await wrapper.find('[data-testid="graph-node-exp-1"]').trigger('click')
    const emitted = wrapper.emitted('select')
    expect(emitted).toBeTruthy()
    expect((emitted![0][0] as any).exp_id).toBe(11)
    wrapper.unmount()
  })

  it('keeps transform when data updates (poll refresh does not reset pan/zoom)', async () => {
    const wrapper = mount(GraphView, { props: { data }, attachTo: document.body })
    const g = wrapper.find('svg > g')
    const before = g.attributes('transform')
    await wrapper.setProps({ data: { ...data, live_count: 1, nodes: data.nodes.map((n) => (n.key === 'exp-2' ? { ...n, primary_value: '训练中 60%', progress: 60 } : n)) } })
    expect(wrapper.find('svg > g').attributes('transform')).toBe(before)
    expect(wrapper.find('[data-testid="graph-node-exp-2"]').text()).toContain('训练中 60%')
    wrapper.unmount()
  })
})

describe('GraphView 空图谱尺寸', () => {
  const empty: GraphData = {
    goal_id: 1, mode: 'focus', hist_count: 0, live_count: 0, ghost_count: 0, node_count: 0, hidden_count: 0,
    nodes: [], edges: [],
  }

  it('尚无实验记录时使用紧凑高度（compact），不再占满 62vh 大区域', () => {
    const wrapper = mount(GraphView, { props: { data: empty }, attachTo: document.body })
    const wrap = wrapper.find('.graph-wrap')
    expect(wrap.classes()).toContain('compact')
    expect(wrap.classes()).not.toContain('tall')
    expect(wrapper.find('.graph-empty').text()).toContain('尚无实验记录')
    wrapper.unmount()
  })

  it('有实验节点后恢复 tall 高度（开始研究后图谱区域放大）', async () => {
    const wrapper = mount(GraphView, { props: { data: empty }, attachTo: document.body })
    expect(wrapper.find('.graph-wrap').classes()).toContain('compact')
    await wrapper.setProps({ data })
    const wrap = wrapper.find('.graph-wrap')
    expect(wrap.classes()).toContain('tall')
    expect(wrap.classes()).not.toContain('compact')
    wrapper.unmount()
  })
})
