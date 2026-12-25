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
  compactCoordinator: vi.fn(),
  compactDirector: vi.fn(),
  getCoordinatorSummary: vi.fn(),
  getCoordinatorLlmRequests: vi.fn(),
  getDirectorSummary: vi.fn(),
  getDirectorLlmRequests: vi.fn(),
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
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

function mockApi(goal: any) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goal)
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphFixture())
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

  it('图谱与统计在左栏，条件概览与条件详情在右栏', async () => {
    mockApi(goalDetail())
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const main = wrapper.find('.graph-main')
    const side = wrapper.find('.graph-side')

    // GraphView 与统计行仍在左栏
    expect(main.find('graph-view-stub').exists()).toBe(true)
    expect(main.find('[data-testid="graph-stats"]').exists()).toBe(true)

    // 条件概览 chips 在右栏，且不在左栏
    const overview = side.find('[data-testid="graph-condition-overview"]')
    expect(overview.exists()).toBe(true)
    expect(overview.find('[data-testid="graph-condition-chip-0"]').exists()).toBe(true)
    expect(main.find('[data-testid="graph-condition-overview"]').exists()).toBe(false)
    expect(main.find('[data-testid="graph-condition-chip-0"]').exists()).toBe(false)

    // 条件详情面板及内部各表都在右栏
    const detail = side.find('[data-testid="condition-detail-panel"]')
    expect(detail.exists()).toBe(true)
    expect(detail.find('[data-testid="condition-results-table"]').exists()).toBe(true)
    expect(detail.find('[data-testid="test-metrics-table"]').exists()).toBe(true)
    expect(main.find('[data-testid="condition-detail-panel"]').exists()).toBe(false)

    // 右栏不承载图谱
    expect(side.find('graph-view-stub').exists()).toBe(false)
    expect(side.find('[data-testid="graph-stats"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
