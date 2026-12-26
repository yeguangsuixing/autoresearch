import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick, reactive } from 'vue'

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
import { useWindowsStore } from '../src/stores/windows'

function goalDetail(overrides: Record<string, any> = {}): any {
  return {
    id: 4,
    project_id: 7,
    project_name: '测试项目',
    name: '测试目标',
    domain: 0,
    metric_names: ['准确率 %'],
    labels: [],
    target: [90],
    desc: '',
    state: '研究中',
    n: 2,
    slots: null,
    tests: [['测试集', '/data/a', '', '']],
    dataset: { ver: 1, rows: [] },
    dataset_version: 1,
    best: [80],
    top: 1,
    top_exp_id: null,
    serial: 1,
    guide: '',
    held: [],
    from_goal_id: null,
    brief: '',
    version: 1,
    config_version: 1,
    config_version_id: 1,
    owner_name: '测试用户',
    mine: false,
    share: false,
    live_count: 0,
    hist_count: 0,
    refresh_count: 0,
    max_concurrency: 2,
    device_usage: [],
    live: [],
    trend: [],
    log: [],
    can_revise: false,
    prompt_snapshot: '',
    metric_defs: [],
    conditions: [],
    base_metrics: [null],
    ...overrides,
  }
}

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
  teleport: true,
  'el-dialog': true,
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
}

function mockApi() {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph')) {
      return Promise.resolve({ goal_id: 4, mode: 'focus', hist_count: 0, live_count: 0, ghost_count: 0, node_count: 0, hidden_count: 0, nodes: [], edges: [] })
    }
    if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [], notices: [], agent_ready: true })
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    if (url.startsWith('/projects/7/director/messages')) {
      return Promise.resolve({
        messages: [{ id: 1, role: 'user', content: '历史问题', tools: [], created_at: '2026-12-23 10:00:00' }],
        generating: false,
        available_tools: [],
        system_prompt: '',
        agent_ready: true,
        can_send: true,
      })
    }
    return Promise.reject(new Error('unexpected ' + url))
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ResearchView 模型训练专家对话浮动窗口', () => {
  it('默认关闭；点击入口打开并渲染面板，最小化卸载，恢复后重新挂载，离开页面注销', async () => {
    mockApi()

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const store = useWindowsStore()
    const meta = () => store.items['goal-director']

    // 注册了当前目标的窗口，但默认关闭，面板不挂载
    expect(meta()).toBeTruthy()
    expect(meta()?.open).toBe(false)
    expect(meta()?.title).toContain('与模型训练专家对话')
    expect(meta()?.title).toContain('测试目标')
    expect(meta()?.path).toBe('/goals/4')
    expect(wrapper.find('[data-window-id="goal-director"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="director-chat"]').exists()).toBe(false)

    await wrapper.find('[data-testid="goal-director-open"]').trigger('click')
    await flushPromises()

    expect(meta()?.open).toBe(true)
    const win = wrapper.find('[data-window-id="goal-director"]')
    expect(win.exists()).toBe(true)
    expect(win.text()).toContain('与模型训练专家对话')
    expect(wrapper.findAll('[data-testid="director-chat-msg"]').length).toBe(1)
    expect(api.get).toHaveBeenCalledWith('/projects/7/director/messages?goal_id=4')

    // 最小化：窗口与面板 DOM 一起消失
    store.minimize('goal-director')
    await nextTick()
    expect(meta()?.minimized).toBe(true)
    expect(wrapper.find('[data-window-id="goal-director"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="director-chat"]').exists()).toBe(false)

    // 顶栏图标恢复：restoreSeq 自增，窗口与面板重新出现并重新拉取历史
    const seqBefore = store.restoreSeq
    store.restore('goal-director')
    expect(store.restoreSeq).toBe(seqBefore + 1)
    await nextTick()
    await flushPromises()
    expect(meta()?.minimized).toBe(false)
    expect(meta()?.open).toBe(true)
    expect(wrapper.find('[data-testid="director-chat"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid="director-chat-msg"]').length).toBe(1)

    wrapper.unmount()
    expect(store.items['goal-director']).toBeUndefined()
  })
})
