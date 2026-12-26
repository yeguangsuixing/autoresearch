import { flushPromises, mount } from '@vue/test-utils'
import { openCoordinatorWindow } from './coordinatorWindow'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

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
  exportCoordinatorChat: vi.fn(),
  exportDirectorChat: vi.fn(),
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

function goalDetail(overrides: Record<string, any> = {}): any {
  return {
    id: 4, project_id: 7, project_name: '测试项目', name: '测试目标', domain: 0,
    metric_names: ['准确率 %'], labels: [], target: [90], desc: '', state: '研究中',
    n: 2, slots: null, tests: [['测试集A', '/data/a', '', '']], dataset: { ver: 1, rows: [] },
    dataset_version: 1, best: [80], top: 1, top_exp_id: null, serial: 1, guide: '',
    held: [], from_goal_id: null, brief: '', version: 1, config_version: 1, config_version_id: 1,
    owner_name: '测试用户', mine: true, share: false, live_count: 0, hist_count: 0, refresh_count: 0,
    max_concurrency: 2, device_usage: [], live: [], trend: [], log: [], can_revise: false,
    prompt_snapshot: '', metric_defs: [], conditions: [], base_metrics: [null],
    ...overrides,
  }
}

function graphData(): any {
  return { goal_id: 4, mode: 'focus', hist_count: 0, live_count: 0, ghost_count: 0, node_count: 0, hidden_count: 0, nodes: [], edges: [] }
}

function todoFixture(): any[] {
  return [
    { id: 1, content: '等待 #5732 训练完成后再复盘', status: 'pending', created_at: '2026-12-26 10:00:00', updated_at: '2026-12-26 10:00:00' },
    { id: 2, content: '提醒用户确认测试集', status: 'done', created_at: '2026-12-26 09:00:00', updated_at: '2026-12-26 09:30:00' },
    { id: 3, content: '整理失败实验的原因', status: 'cancelled', created_at: '2026-12-26 08:00:00', updated_at: '2026-12-26 08:10:00' },
  ]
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
  DirectorChatPanel: true,
  teleport: true,
  'el-dialog': true,
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
}

function mockResearchApi(opts: { todos?: () => Promise<any>; history?: () => Promise<any> } = {}) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
    if (url === '/goals/4/coordinator/messages') {
      return opts.history
        ? opts.history()
        : Promise.resolve({ messages: [], notices: [], agent_ready: true, system_prompt: '', available_tools: [{ name: 'add_todo', description: '添加待办' }] })
    }
    if (url.startsWith('/goals/4/coordinator/todos')) {
      return opts.todos
        ? opts.todos()
        : Promise.resolve({ todos: todoFixture(), pending_count: 1, done_count: 1 })
    }
    if (url.startsWith('/goals/4/audit')) return Promise.resolve({ items: [], total: 0, limit: 20, offset: 0 })
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
}

async function mountResearch() {
  const wrapper = mount(ResearchView, { global: { stubs } })
  await flushPromises()
  await openCoordinatorWindow(wrapper)
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  ;(Element.prototype as any).scrollIntoView = vi.fn()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('协调者待办移入会话窗口', () => {
  it('目标详情页不再展示「协调者待办」卡片，也不在页面加载时请求待办接口', async () => {
    mockResearchApi()
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    expect(wrapper.find('[data-testid="goal-todo-card"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-todo-list"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('协调者待办')
    const todoCalls = vi.mocked(api.get).mock.calls.filter(([url]) => String(url).includes('/coordinator/todos'))
    expect(todoCalls.length).toBe(0)
    wrapper.unmount()
  })

  it('会话窗口标题栏提供「待办」按钮，点击后拉取待办并在窗口内渲染清单与进度', async () => {
    mockResearchApi()
    const wrapper = await mountResearch()
    await flushPromises()

    const btn = wrapper.find('[data-testid="goal-chat-todos-toggle"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toBe('待办')
    expect(btn.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-testid="goal-chat-todos"]').exists()).toBe(false)

    await btn.trigger('click')
    await flushPromises()

    const panel = wrapper.find('[data-testid="goal-chat-todos"]')
    expect(panel.exists()).toBe(true)
    expect(btn.attributes('aria-expanded')).toBe('true')
    const calls = vi.mocked(api.get).mock.calls.filter(([url]) => String(url).includes('/coordinator/todos'))
    expect(calls.length).toBe(1)
    expect(String(calls[0][0])).toBe('/goals/4/coordinator/todos?status=all')
    expect(wrapper.find('[data-testid="goal-chat-todos-progress"]').text()).toBe('待办 1 · 完成 1/3')
    const items = wrapper.findAll('[data-testid^="goal-chat-todo-item-"]')
    expect(items.length).toBe(3)
    // pending 排在前面，已完成/已取消带对应样式类与标记
    expect(items[0].classes()).toContain('is-pending')
    expect(items[0].text()).toContain('等待 #5732 训练完成后再复盘')
    expect(items[1].classes()).toContain('is-done')
    expect(items[1].text()).toContain('[✓]')
    expect(items[2].classes()).toContain('is-cancelled')
    expect(items[2].text()).toContain('[×]')
    wrapper.unmount()
  })

  it('待办为空时显示空态；面板与工具/摘要面板互斥', async () => {
    mockResearchApi({ todos: () => Promise.resolve({ todos: [], pending_count: 0, done_count: 0 }) })
    const wrapper = await mountResearch()
    await flushPromises()

    await wrapper.find('[data-testid="goal-chat-todos-toggle"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-todos-empty"]').text()).toBe('协调者暂无待办事项')
    expect(wrapper.find('[data-testid="goal-chat-todos-progress"]').text()).toBe('暂无待办')

    // 打开工具面板时待办面板收起（顶部面板互斥）
    await wrapper.find('[data-testid="goal-chat-tools-toggle"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-todo-list"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-tools"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-todos"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-todos-toggle"]').attributes('aria-expanded')).toBe('false')
    wrapper.unmount()
  })

  it('待办接口失败时显示错误与重试按钮，重试成功后渲染清单', async () => {
    let failed = false
    mockResearchApi({
      todos: () => {
        if (!failed) {
          failed = true
          return Promise.reject(new Error('待办服务暂时不可用'))
        }
        return Promise.resolve({ todos: [todoFixture()[0]], pending_count: 1, done_count: 0 })
      },
    })
    const wrapper = await mountResearch()
    await flushPromises()

    await wrapper.find('[data-testid="goal-chat-todos-toggle"]').trigger('click')
    await flushPromises()
    const err = wrapper.find('[data-testid="goal-chat-todos-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('待办服务暂时不可用')

    await wrapper.find('[data-testid="goal-chat-todos-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-todos-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid^="goal-chat-todo-item-"]').length).toBe(1)
    expect(wrapper.find('[data-testid="goal-chat-todos-progress"]').text()).toBe('待办 1 · 完成 0/1')
    wrapper.unmount()
  })
})
