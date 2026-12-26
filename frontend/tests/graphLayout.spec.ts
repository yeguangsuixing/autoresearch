import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', () => ({
  interveneGoal: vi.fn(),
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  exportExperimentAgent: vi.fn(),
  exportSubagent: vi.fn(),
  getSubagentLlmRequests: vi.fn(),
  exportExperimentReport: vi.fn(),
  cancelExperimentAgentMessage: vi.fn(),
  requestExperimentAgentCompact: vi.fn(),
  streamGet: vi.fn(),
  streamRequest: vi.fn(),
  steerCoordinatorMessage: vi.fn(),
  compactCoordinator: vi.fn(),
  compactDirector: vi.fn(),
  getCoordinatorSummary: vi.fn(),
  getCoordinatorLlmRequests: vi.fn(),
  getDirectorSummary: vi.fn(),
  getDirectorLlmRequests: vi.fn(),
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
  getGoalHypotheses: vi.fn().mockResolvedValue({ hypotheses: [], counts: { total: 0, open: 0, testing: 0, supported: 0, refuted: 0, inconclusive: 0, dropped: 0 } }),
  concludeGoalHypothesis: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))
vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

const route = reactive({ params: { id: '4' } })
vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn() }),
}))

import { api } from '../src/api/client'
import ResearchView from '../src/views/ResearchView.vue'

const stubs = {
  GraphView: true,
  ReportDrawer: true,
  ReviewDialog: true,
  TargetDialog: true,
  GoalSlotPanel: true,
  SlotTimeline: true,
  TrendChart: true,
  GoalEditDialog: true,
  DatasetEditorDialog: true,
  ExperimentAgentDialog: true,
  DirectorChatPanel: true,
  teleport: true,
  'el-dialog': defineComponent({
    name: 'ElDialog',
    props: { modelValue: Boolean, title: String },
    setup(props, { slots }) {
      return () => (props.modelValue ? h('div', { class: 'dialog-stub' }, [h('h3', props.title || ''), slots.default?.()]) : null)
    },
  }),
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
}

function goalDetail(overrides: Record<string, any> = {}): any {
  return {
    id: 4, project_id: 7, project_name: '测试项目', name: '测试目标', domain: 0,
    metric_names: ['唤醒率 %'], labels: [], target: [95], desc: '', state: '研究中',
    n: 2, slots: null, tests: [['唤醒测试集A', '/data/a', '', '']], dataset: { ver: 1, rows: [] },
    dataset_version: 1, best: [96.2], top: 1, top_exp_id: null, serial: 1, guide: '',
    held: [], from_goal_id: null, brief: '', version: 1, config_version: 1, config_version_id: 1,
    owner_name: '测试用户', mine: false, share: false, live_count: 0, hist_count: 12, refresh_count: 4,
    max_concurrency: 2, device_usage: [{ device: 'GPU-1', running: 1, slots: 2 }],
    live: [], trend: [], log: [], can_revise: false, prompt_snapshot: '',
    metric_defs: [], base_metrics: [null],
    condition_results: [
      { id: 'c1', text: '唤醒测试集A 唤醒率 ≥ 95%', metric: 'wake_rate', op: 'ge', value: 95, unit: '%', actual: 96.2, missing: false, satisfied: true },
    ],
    ...overrides,
  }
}

function graphFixture() {
  return {
    goal_id: 4,
    mode: 'focus',
    nodes: [],
    edges: [],
    node_count: 3,
    hidden_count: 0,
    hist_count: 12,
    live_count: 0,
    ghost_count: 1,
    condition_overview: [
      { id: 'c1', text: '唤醒测试集A 唤醒率 ≥ 95%', metric: 'wake_rate', scope: 'single', tests: ['唤醒测试集A'], op: 'ge', value: 95, unit: '%', best_actual: 96.2, best_serial: 1, satisfied: true },
    ],
  }
}

function mockApi(goal: any, graph: any = graphFixture()) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goal)
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graph)
    if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [], notices: [], agent_ready: true })
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  ;(Element.prototype as any).scrollIntoView = vi.fn()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('训练图谱两栏布局', () => {
  it('图谱标签页渲染左图谱栏与右信息栏', async () => {
    mockApi(goalDetail())
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const layout = wrapper.find('.graph-layout')
    expect(layout.exists()).toBe(true)
    const main = layout.find('.graph-main')
    const side = layout.find('.graph-side')
    expect(main.exists()).toBe(true)
    expect(side.exists()).toBe(true)
    // 左栏在前、右栏在后
    expect(main.element.compareDocumentPosition(side.element)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
    wrapper.unmount()
  })

  it('图谱与统计在左栏，条件详情面板独立在整行（不在两栏内），图谱侧栏不再重复条件概览', async () => {
    mockApi(goalDetail())
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const layout = wrapper.find('.graph-layout')
    const main = wrapper.find('.graph-main')
    const side = wrapper.find('.graph-side')

    // GraphView 与统计行仍在左栏
    expect(main.find('graph-view-stub').exists()).toBe(true)
    expect(main.find('[data-testid="graph-stats"]').exists()).toBe(true)

    // 条件达成概览只在页面顶部保留一份；图谱侧栏与左栏都不再重复展示
    expect(wrapper.find('[data-testid="goal-cond-overview"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="graph-condition-overview"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="graph-condition-chip-0"]').exists()).toBe(false)

    // 条件详情面板已从窄右栏移出：不在右栏、不在左栏，作为整行块紧跟 .graph-layout 之后
    const detail = wrapper.find('[data-testid="condition-detail-panel"]')
    expect(detail.exists()).toBe(true)
    expect(side.find('[data-testid="condition-detail-panel"]').exists()).toBe(false)
    expect(main.find('[data-testid="condition-detail-panel"]').exists()).toBe(false)
    expect(layout.find('[data-testid="condition-detail-panel"]').exists()).toBe(false)
    // DOM 顺序：.graph-layout → cond-detail-panel
    expect(layout.element.compareDocumentPosition(detail.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    // 两者同为图谱标签页容器的直接子节点
    expect(detail.element.parentElement).toBe(layout.element.parentElement)

    // 面板内部两张表仍在
    expect(detail.find('[data-testid="condition-results-table"]').exists()).toBe(true)
    expect(detail.find('[data-testid="test-metrics-table"]').exists()).toBe(true)
    expect(detail.text()).toContain('目标条件核对')
    expect(detail.text()).toContain('当前最佳实验 EXP-1')

    // 右栏只保留条件概览与运行中 chips，不承载图谱
    expect(side.find('graph-view-stub').exists()).toBe(false)
    expect(side.find('[data-testid="graph-stats"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('条件详情面板是图谱标签页容器的直接子节点（不是右栏的子节点）', async () => {
    mockApi(goalDetail())
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const detail = wrapper.find('[data-testid="condition-detail-panel"]')
    const parent = detail.element.parentElement as HTMLElement
    // 父容器直接承载 .graph-layout，说明面板位于图谱 tab 根节点下
    const children = Array.from(parent.children)
    expect(children.some((c) => c.classList.contains('graph-layout'))).toBe(true)
    expect(children.some((c) => c === detail.element)).toBe(true)
    expect(children.some((c) => c.classList.contains('graph-side'))).toBe(false)
    wrapper.unmount()
  })

  it('既无条件也无测试集指标时不渲染条件详情面板，图谱侧栏不再重复条件概览', async () => {
    mockApi(
      goalDetail({ condition_results: [], conditions: [], best_test_metrics: {} }),
      { ...graphFixture(), condition_overview: [] },
    )
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    expect(wrapper.find('[data-testid="condition-detail-panel"]').exists()).toBe(false)
    const side = wrapper.find('.graph-side')
    expect(side.exists()).toBe(true)
    expect(side.find('[data-testid="graph-condition-overview"]').exists()).toBe(false)
    // 顶部保留的条件概览仍显示空态
    expect(wrapper.find('[data-testid="goal-cond-overview-empty"]').text()).toContain('本目标未设置按测试集条件')
    wrapper.unmount()
  })

  it('选中带条件的节点时，已选节点条件核对仍渲染在详情面板内', async () => {
    mockApi(goalDetail())
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const graphView = wrapper.findComponent({ name: 'GraphView' })
    expect(graphView.exists()).toBe(true)
    graphView.vm.$emit('select', {
      key: 'exp-2', type: 'exp', serial: 2, label: '2', status: 'same', status_text: '未超越',
      kind_name: '唤醒词优化', primary_value: '95.00%', exp_id: null, title: 'e2',
      conditions: [{ text: '唤醒测试集A 唤醒率 ≥ 95%', actual: 95, op: 'ge', value: 95, unit: '%', satisfied: true, missing: false }],
    })
    await flushPromises()

    const detail = wrapper.find('[data-testid="condition-detail-panel"]')
    const selected = detail.find('[data-testid="selected-node-conditions"]')
    expect(selected.exists()).toBe(true)
    expect(selected.text()).toContain('已选节点 EXP-2 条件核对')
    expect(selected.text()).toContain('唤醒测试集A 唤醒率 ≥ 95%')
    expect(wrapper.find('.graph-side [data-testid="selected-node-conditions"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
