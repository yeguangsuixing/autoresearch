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
  teleport: true,
  'el-dialog': true,
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
}

function goalDetail(): any {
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
    tests: [],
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
    mine: true,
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
  }
}

function chatHistory(): any {
  return {
    messages: [
      { id: 1, role: 'user', content: '现在进展如何？', tools: [], created_at: '2026-12-23 10:00:00' },
      { id: 2, role: 'assistant', content: '进展顺利，准确率提升到 91%。', tools: [], created_at: '2026-12-23 10:01:00' },
    ],
    notices: [],
    agent_ready: true,
    system_prompt: '你是协调者。',
    available_tools: [{ name: 'read_plan', description: '读取当前目标的研究计划' }],
    context: {
      configured: true,
      total: 1000,
      used: 620,
      percent: 62,
      parts: [{ key: 'messages', label: '对话消息', tokens: 620, percent: 62 }],
    },
    compression: {
      compacted: true,
      dropped_messages: 3,
      kept_messages: 4,
      summary_tokens: 120,
      total_messages: 7,
      summary: '早期讨论压缩摘要',
    },
  }
}

function mockApi() {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph'))
      return Promise.resolve({ goal_id: 4, mode: 'focus', nodes: [], edges: [], node_count: 0, hidden_count: 0, hist_count: 0, live_count: 0, ghost_count: 0 })
    if (url === '/goals/4/coordinator/messages') return Promise.resolve(chatHistory())
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
}

async function mountView() {
  mockApi()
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
})

afterEach(() => {
  vi.useRealTimers()
})

describe('协调者浮动窗口空间收纳', () => {
  it('默认收起搜索、工具、提示词、压缩与上下文明细', async () => {
    const wrapper = await mountView()

    expect(wrapper.find('[data-testid="goal-chat-search"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-tools"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-system-prompt"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-compression"]').exists()).toBe(false)

    const collapsed = wrapper.find('[data-testid="chat-context-collapsed"]')
    expect(collapsed.exists()).toBe(true)
    expect(collapsed.attributes('role')).toBe('button')
    expect(collapsed.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-testid="chat-context-bar"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-context-summary"]').exists()).toBe(false)

    for (const key of ['search', 'tools', 'prompt', 'compression']) {
      expect(wrapper.find('[data-testid="goal-chat-' + key + '-toggle"]').attributes('aria-expanded')).toBe('false')
    }
    wrapper.unmount()
  })

  it('搜索按钮切换面板、同步 aria-expanded，收起后保留输入，重开恢复匹配', async () => {
    const wrapper = await mountView()
    const toggle = wrapper.find('[data-testid="goal-chat-search-toggle"]')

    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    const input = wrapper.find('[data-testid="goal-chat-search-input"]')
    expect(input.exists()).toBe(true)
    await input.setValue('进展')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toBe('第 1 / 2 条')

    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-testid="goal-chat-search-input"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]').filter((m) => m.classes().includes('chat-search-hit'))).toHaveLength(0)

    await toggle.trigger('click')
    const reopened = wrapper.find('[data-testid="goal-chat-search-input"]')
    expect((reopened.element as HTMLInputElement).value).toBe('进展')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toBe('第 1 / 2 条')
    wrapper.unmount()
  })

  it('工具与提示词按钮互斥展开，再点收起', async () => {
    const wrapper = await mountView()

    const toolsToggle = wrapper.find('[data-testid="goal-chat-tools-toggle"]')
    await toolsToggle.trigger('click')
    expect(wrapper.find('[data-testid="goal-chat-tools"]').text()).toContain('可用工具（1）')
    expect(toolsToggle.attributes('aria-expanded')).toBe('true')

    await toolsToggle.trigger('click')
    expect(toolsToggle.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-testid="goal-chat-tools"]').exists()).toBe(false)

    await toolsToggle.trigger('click')
    await wrapper.find('[data-testid="goal-chat-prompt-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="goal-chat-system-prompt"]').text()).toContain('你是协调者。')
    expect(wrapper.find('[data-testid="goal-chat-tools"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-tools-toggle"]').attributes('aria-expanded')).toBe('false')

    await wrapper.find('[data-testid="goal-chat-prompt-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="goal-chat-system-prompt"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('压缩按钮在顶部展示压缩状态、摘要与立即压缩', async () => {
    const wrapper = await mountView()
    const toggle = wrapper.find('[data-testid="goal-chat-compression-toggle"]')
    expect(toggle.attributes('disabled')).toBeUndefined()

    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    const panel = wrapper.find('[data-testid="goal-chat-compression"]')
    expect(panel.exists()).toBe(true)
    expect(panel.find('[data-testid="goal-chat-compression-status"]').text()).toContain('精简 3 条')
    expect(panel.find('[data-testid="goal-chat-compression-summary"]').exists()).toBe(true)
    expect(panel.find('[data-testid="goal-chat-compact-btn"]').text()).toBe('立即压缩')
    expect(wrapper.find('[data-testid="chat-context-collapsed"]').exists()).toBe(true)

    await toggle.trigger('click')
    expect(wrapper.find('[data-testid="goal-chat-compression"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('上下文明细点击颜色条展开与收起', async () => {
    const wrapper = await mountView()

    await wrapper.find('[data-testid="chat-context-collapsed"]').trigger('click')
    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toContain('已用 620 / 1000')
    expect(wrapper.find('[data-testid="chat-context-legend-messages"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-context-collapsed"]').exists()).toBe(false)

    await wrapper.find('[data-testid="chat-context-bar"]').trigger('click')
    expect(wrapper.find('[data-testid="chat-context-collapsed"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-context-summary"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('输入提示移入 placeholder，不再显示独立提示行', async () => {
    const wrapper = await mountView()
    expect(wrapper.find('[data-testid="goal-chat-queue-hint"]').exists()).toBe(false)
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    const placeholder = input.attributes('placeholder') || ''
    expect(placeholder).toContain('生成中发送会立即插队：中止当前生成并马上带上你的新消息开始新一轮')
    expect(placeholder).not.toContain('下一次模型请求前')
    expect(placeholder).toContain('Enter 发送 / Shift+Enter 换行')
    expect(input.text()).toBe('')
    wrapper.unmount()
  })
})
