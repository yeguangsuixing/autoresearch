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
  ApiError: class ApiError extends Error {
    status: number
    detail: any
    constructor(status: number, detail: any) {
      super(typeof detail === 'string' ? detail : JSON.stringify(detail))
      this.status = status
      this.detail = detail
    }
  },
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

import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import { ApiError, api, compactDirector, getCoordinatorSummary, getDirectorSummary, streamRequest } from '../src/api/client'
import ResearchView from '../src/views/ResearchView.vue'
import DirectorChatPanel from '../src/components/DirectorChatPanel.vue'

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function summaryInfo(overrides: Record<string, any> = {}): any {
  return {
    has_summary: true,
    summary: '较早对话摘要：\n- 目标：提升准确率\n- 已完成 3 次实验',
    covered_id: 2,
    model: 'gpt-4o-mini',
    updated_at: '2026-12-23 10:05:00',
    summary_tokens: 120,
    ...overrides,
  }
}

function usage(overrides: Record<string, any> = {}) {
  return {
    configured: true,
    total: 1000,
    used: 500,
    percent: 50,
    free: 500,
    over: false,
    budget: 800,
    compact_ratio: 0.75,
    compact_trigger: 600,
    parts: [
      { key: 'system', label: 'System Prompt', tokens: 200, percent: 20 },
      { key: 'messages', label: '对话消息', tokens: 300, percent: 30 },
    ],
    ...overrides,
  }
}

function compression(overrides: Record<string, any> = {}) {
  return {
    compacted: false,
    dropped_messages: 0,
    kept_messages: 10,
    summary_tokens: 0,
    total_messages: 10,
    summary: '',
    ...overrides,
  }
}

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
    tests: [['测试集A', '/data/a', '', '']],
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
    ...overrides,
  }
}

function graphData(id = 4): any {
  return { goal_id: id, mode: 'focus', hist_count: 0, live_count: 0, ghost_count: 0, node_count: 0, hidden_count: 0, nodes: [], edges: [] }
}

function coordinatorMessages(): any[] {
  return [
    { id: 1, role: 'user', content: '现在进展如何？', tools: [], created_at: '2026-12-23 10:00:00' },
    { id: 2, role: 'assistant', content: '进展顺利，准确率提升到 91%。', tools: [], created_at: '2026-12-23 10:01:00' },
  ]
}

function chatHistory(overrides: Record<string, any> = {}): any {
  return { messages: coordinatorMessages(), notices: [], agent_ready: true, ...overrides }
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

function mockResearchApi(historyHandler: () => Promise<any> = () => Promise.resolve(chatHistory())) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData(4))
    if (url === '/goals/4/coordinator/messages') return historyHandler()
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

function directorHistory(overrides: Record<string, any> = {}): any {
  return {
    messages: [
      { id: 1, role: 'user', content: '项目为什么连续停滞？', tools: [], created_at: '2026-12-23 10:00:00' },
      { id: 2, role: 'assistant', content: '我查看了最近十次实验与当前战略。', tools: [], created_at: '2026-12-23 10:01:00' },
    ],
    generating: false,
    available_tools: [],
    system_prompt: '',
    agent_ready: true,
    can_send: true,
    ...overrides,
  }
}

function mountPanel(projectId = 7) {
  return mount(DirectorChatPanel, {
    props: { projectId },
    global: { stubs: { teleport: true } },
  })
}

beforeEach(() => {
  vi.resetAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  ;(Element.prototype as any).scrollIntoView = vi.fn()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ResearchView 协调者滚动摘要', () => {
  it('初始显示「查看摘要」按钮且面板未展开（对话区域可见）', async () => {
    mockResearchApi()
    const wrapper = await mountResearch()
    await flushPromises()

    const btn = wrapper.find('[data-testid="goal-chat-summary-btn"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toBe('查看摘要')
    expect(btn.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-testid="goal-chat-summary-panel"]').exists()).toBe(false)
    expect(getCoordinatorSummary).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('点击后以 goalId 调用 API，先显示加载态，成功后渲染摘要正文与元信息', async () => {
    mockResearchApi()
    const pending = deferred<any>()
    vi.mocked(getCoordinatorSummary).mockReturnValue(pending.promise)
    const wrapper = await mountResearch()
    await flushPromises()

    const btn = wrapper.find('[data-testid="goal-chat-summary-btn"]')
    await btn.trigger('click')
    await flushPromises()

    expect(getCoordinatorSummary).toHaveBeenCalledTimes(1)
    expect(getCoordinatorSummary).toHaveBeenCalledWith(4)
    expect(btn.text()).toBe('收起摘要')
    expect(btn.attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-testid="goal-chat-summary-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-summary-loading"]').text()).toBe('加载摘要中…')

    pending.resolve(summaryInfo())
    await flushPromises()

    expect(wrapper.find('[data-testid="goal-chat-summary-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-summary-text"]').text()).toBe('较早对话摘要：\n- 目标：提升准确率\n- 已完成 3 次实验')
    const meta = wrapper.find('[data-testid="goal-chat-summary-meta"]').text()
    expect(meta).toContain('模型 gpt-4o-mini')
    expect(meta).toContain('更新于 2026-12-23 10:05:00')
    expect(meta).toContain('覆盖消息 #2')
    expect(meta).toContain('约 120 tokens')
    wrapper.unmount()
  })

  it('has_summary=false 时显示空态文案，不显示正文与元信息', async () => {
    mockResearchApi()
    vi.mocked(getCoordinatorSummary).mockResolvedValue(
      summaryInfo({ has_summary: false, summary: '', covered_id: null, model: '', updated_at: null, summary_tokens: 0 }),
    )
    const wrapper = await mountResearch()
    await flushPromises()
    await wrapper.find('[data-testid="goal-chat-summary-btn"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="goal-chat-summary-empty"]').text()).toBe('暂无压缩摘要（对话尚未压缩）')
    expect(wrapper.find('[data-testid="goal-chat-summary-text"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-summary-meta"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('请求失败显示错误框与后端 detail，点击重试重新拉取并恢复', async () => {
    mockResearchApi()
    vi.mocked(getCoordinatorSummary)
      .mockRejectedValueOnce(new ApiError(500, '摘要服务暂时不可用'))
      .mockResolvedValueOnce(summaryInfo({ summary: '重试后的摘要' }))
    const wrapper = await mountResearch()
    await flushPromises()
    await wrapper.find('[data-testid="goal-chat-summary-btn"]').trigger('click')
    await flushPromises()

    const err = wrapper.find('[data-testid="goal-chat-summary-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('摘要服务暂时不可用')
    expect(wrapper.find('[data-testid="goal-chat-summary-retry"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-summary-text"]').exists()).toBe(false)

    await wrapper.find('[data-testid="goal-chat-summary-retry"]').trigger('click')
    await flushPromises()

    expect(getCoordinatorSummary).toHaveBeenCalledTimes(2)
    expect(getCoordinatorSummary).toHaveBeenLastCalledWith(4)
    expect(wrapper.find('[data-testid="goal-chat-summary-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-summary-text"]').text()).toBe('重试后的摘要')
    wrapper.unmount()
  })

  it('再次点击收起面板，重新打开时重新拉取摘要', async () => {
    mockResearchApi()
    vi.mocked(getCoordinatorSummary)
      .mockResolvedValueOnce(summaryInfo({ summary: '第一次摘要' }))
      .mockResolvedValueOnce(summaryInfo({ summary: '第二次摘要' }))
    const wrapper = await mountResearch()
    await flushPromises()

    const btn = wrapper.find('[data-testid="goal-chat-summary-btn"]')
    await btn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-summary-text"]').text()).toBe('第一次摘要')

    await btn.trigger('click')
    await flushPromises()
    expect(btn.text()).toBe('查看摘要')
    expect(wrapper.find('[data-testid="goal-chat-summary-panel"]').exists()).toBe(false)

    await btn.trigger('click')
    await flushPromises()
    expect(getCoordinatorSummary).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="goal-chat-summary-text"]').text()).toBe('第二次摘要')
    wrapper.unmount()
  })

  it('收起后到达的过期响应被忽略；重新打开只展示新请求结果', async () => {
    mockResearchApi()
    const stale = deferred<any>()
    vi.mocked(getCoordinatorSummary)
      .mockReturnValueOnce(stale.promise)
      .mockResolvedValueOnce(summaryInfo({ summary: '新请求摘要' }))
    const wrapper = await mountResearch()
    await flushPromises()

    const btn = wrapper.find('[data-testid="goal-chat-summary-btn"]')
    await btn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-summary-loading"]').exists()).toBe(true)

    // 收起：在飞请求结果不得再写入
    await btn.trigger('click')
    await flushPromises()
    stale.resolve(summaryInfo({ summary: '过期摘要' }))
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-summary-panel"]').exists()).toBe(false)

    // 重新打开：展示第二次请求结果
    await btn.trigger('click')
    await flushPromises()
    expect(getCoordinatorSummary).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="goal-chat-summary-text"]').text()).toBe('新请求摘要')
    expect(wrapper.find('[data-testid="goal-chat-summary-text"]').text()).not.toContain('过期摘要')
    wrapper.unmount()
  })

  it('切换目标时重置摘要状态，旧目标的迟到响应被忽略', async () => {
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail({ id: 4, project_id: 7 }))
      if (url === '/goals/5') return Promise.resolve(goalDetail({ id: 5, project_id: 8 }))
      if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData(4))
      if (url.startsWith('/goals/5/graph')) return Promise.resolve(graphData(5))
      if (url === '/goals/4/coordinator/messages') return Promise.resolve(chatHistory())
      if (url === '/goals/5/coordinator/messages') return Promise.resolve(chatHistory())
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      if (url === '/projects/8') return Promise.resolve({ id: 8, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })
    const oldPending = deferred<any>()
    vi.mocked(getCoordinatorSummary).mockImplementation((gid: number) => {
      if (gid === 4) return oldPending.promise
      return Promise.resolve(summaryInfo({ summary: '目标 5 的摘要' }))
    })
    const wrapper = await mountResearch()
    await flushPromises()

    const btn = wrapper.find('[data-testid="goal-chat-summary-btn"]')
    await btn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-summary-loading"]').exists()).toBe(true)

    route.params.id = '5'
    await flushPromises()
    await flushPromises()
    // 切换目标后协调者窗口默认隐藏：点击入口按钮重新打开
    await openCoordinatorWindow(wrapper)
    expect(wrapper.find('[data-testid="goal-chat-summary-panel"]').exists()).toBe(false)

    oldPending.resolve(summaryInfo({ summary: '旧目标摘要' }))
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-summary-panel"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('旧目标摘要')

    await wrapper.find('[data-testid="goal-chat-summary-btn"]').trigger('click')
    await flushPromises()
    expect(getCoordinatorSummary).toHaveBeenLastCalledWith(5)
    expect(wrapper.find('[data-testid="goal-chat-summary-text"]').text()).toBe('目标 5 的摘要')
    wrapper.unmount()
  })

  it('摘要正文保留换行（pre 文本）；模型/时间/覆盖消息缺失时元信息只保留 tokens', async () => {
    mockResearchApi()
    vi.mocked(getCoordinatorSummary).mockResolvedValueOnce(
      summaryInfo({ summary: '第一行\n第二行\n\n第三段', covered_id: null, model: '', updated_at: null, summary_tokens: 0 }),
    )
    const wrapper = await mountResearch()
    await flushPromises()
    await wrapper.find('[data-testid="goal-chat-summary-btn"]').trigger('click')
    await flushPromises()

    const textEl = wrapper.find('[data-testid="goal-chat-summary-text"]')
    expect(textEl.element.tagName).toBe('PRE')
    expect(textEl.text()).toBe('第一行\n第二行\n\n第三段')
    const meta = wrapper.find('[data-testid="goal-chat-summary-meta"]').text()
    expect(meta).toBe('约 0 tokens')
    expect(meta).not.toContain('模型')
    expect(meta).not.toContain('覆盖消息')
    wrapper.unmount()
  })

  it('摘要面板打开时手动压缩成功会刷新摘要', async () => {
    mockResearchApi(() => Promise.resolve(chatHistory({ context: usage(), compression: compression() })))
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    vi.mocked(streamRequest).mockImplementation(((_path: string, _body: any, cb: (ev: any) => void) => {
      cb({ type: 'compaction_delta', delta: '新摘要' })
      cb({ type: 'compaction', manual: true, compacted: true, summary: '压缩后的新摘要', compression: compression({ compacted: true }) })
      cb({ type: 'compaction_done', compacted: true, continuing: false })
      cb({ type: 'done', compacted: true })
      return Promise.resolve()
    }) as any)
    vi.mocked(getCoordinatorSummary)
      .mockResolvedValueOnce(summaryInfo({ summary: '压缩前的旧摘要' }))
      .mockResolvedValueOnce(summaryInfo({ summary: '压缩后的新摘要', summary_tokens: 180 }))
    const wrapper = await mountResearch()
    await flushPromises()

    await wrapper.find('[data-testid="goal-chat-summary-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-summary-text"]').text()).toBe('压缩前的旧摘要')

    await wrapper.find('[data-testid="chat-context-collapsed"]').trigger('click')
    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()
    await flushPromises()

    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect(vi.mocked(streamRequest).mock.calls[0][0]).toBe('/goals/4/coordinator/compact/stream')
    expect(getCoordinatorSummary).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="goal-chat-summary-text"]').text()).toBe('压缩后的新摘要')
    expect(wrapper.find('[data-testid="goal-chat-summary-meta"]').text()).toContain('约 180 tokens')
    wrapper.unmount()
  })
})

describe('DirectorChatPanel 模型训练专家滚动摘要', () => {
  it('面板可见时显示「查看摘要」按钮，未打开不请求；无项目时按钮禁用', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory())
    const wrapper = mountPanel(7)
    await flushPromises()
    const btn = wrapper.find('[data-testid="director-chat-summary-btn"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toBe('查看摘要')
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="director-chat-summary-panel"]').exists()).toBe(false)
    expect(getDirectorSummary).not.toHaveBeenCalled()
    wrapper.unmount()

    vi.mocked(api.get).mockClear()
    const noProject = mountPanel(0)
    await flushPromises()
    const noProjectBtn = noProject.find('[data-testid="director-chat-summary-btn"]')
    expect(noProjectBtn.exists()).toBe(true)
    expect(noProjectBtn.attributes('disabled')).toBeDefined()
    await noProjectBtn.trigger('click')
    await flushPromises()
    expect(getDirectorSummary).not.toHaveBeenCalled()
    expect(noProject.find('[data-testid="director-chat-summary-panel"]').exists()).toBe(false)
    noProject.unmount()
  })

  it('点击后以 projectId 调用 API，先显示加载态，成功后渲染正文与元信息', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory())
    const pending = deferred<any>()
    vi.mocked(getDirectorSummary).mockReturnValue(pending.promise)
    const wrapper = mountPanel(7)
    await flushPromises()

    const btn = wrapper.find('[data-testid="director-chat-summary-btn"]')
    await btn.trigger('click')
    await flushPromises()
    expect(getDirectorSummary).toHaveBeenCalledTimes(1)
    expect(getDirectorSummary).toHaveBeenCalledWith(7)
    expect(btn.text()).toBe('收起摘要')
    expect(wrapper.find('[data-testid="director-chat-summary-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="director-chat-summary-loading"]').text()).toBe('加载摘要中…')

    pending.resolve(summaryInfo({ summary: '模型训练专家摘要第一行\n模型训练专家摘要第二行', covered_id: 9, summary_tokens: 64 }))
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-summary-loading"]').exists()).toBe(false)
    const textEl = wrapper.find('[data-testid="director-chat-summary-text"]')
    expect(textEl.element.tagName).toBe('PRE')
    expect(textEl.text()).toBe('模型训练专家摘要第一行\n模型训练专家摘要第二行')
    const meta = wrapper.find('[data-testid="director-chat-summary-meta"]').text()
    expect(meta).toContain('模型 gpt-4o-mini')
    expect(meta).toContain('更新于 2026-12-23 10:05:00')
    expect(meta).toContain('覆盖消息 #9')
    expect(meta).toContain('约 64 tokens')
    wrapper.unmount()
  })

  it('has_summary=false 时显示空态文案，不显示正文与元信息', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory())
    vi.mocked(getDirectorSummary).mockResolvedValue(
      summaryInfo({ has_summary: false, summary: '', covered_id: null, model: '', updated_at: null, summary_tokens: 0 }),
    )
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="director-chat-summary-btn"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="director-chat-summary-empty"]').text()).toBe('暂无压缩摘要（对话尚未压缩）')
    expect(wrapper.find('[data-testid="director-chat-summary-text"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="director-chat-summary-meta"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('请求失败显示错误框与后端 detail，点击重试重新拉取并恢复', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory())
    vi.mocked(getDirectorSummary)
      .mockRejectedValueOnce(new ApiError(403, '无权查看该对话摘要'))
      .mockResolvedValueOnce(summaryInfo({ summary: '重试后的模型训练专家摘要' }))
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="director-chat-summary-btn"]').trigger('click')
    await flushPromises()

    const err = wrapper.find('[data-testid="director-chat-summary-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('无权查看该对话摘要')
    expect(wrapper.find('[data-testid="director-chat-summary-retry"]').exists()).toBe(true)

    await wrapper.find('[data-testid="director-chat-summary-retry"]').trigger('click')
    await flushPromises()
    expect(getDirectorSummary).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="director-chat-summary-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="director-chat-summary-text"]').text()).toBe('重试后的模型训练专家摘要')
    wrapper.unmount()
  })

  it('再次点击收起面板，重新打开时重新拉取摘要', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory())
    vi.mocked(getDirectorSummary)
      .mockResolvedValueOnce(summaryInfo({ summary: '第一次模型训练专家摘要' }))
      .mockResolvedValueOnce(summaryInfo({ summary: '第二次模型训练专家摘要' }))
    const wrapper = mountPanel(7)
    await flushPromises()

    const btn = wrapper.find('[data-testid="director-chat-summary-btn"]')
    await btn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-summary-text"]').text()).toBe('第一次模型训练专家摘要')

    await btn.trigger('click')
    await flushPromises()
    expect(btn.text()).toBe('查看摘要')
    expect(wrapper.find('[data-testid="director-chat-summary-panel"]').exists()).toBe(false)

    await btn.trigger('click')
    await flushPromises()
    expect(getDirectorSummary).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="director-chat-summary-text"]').text()).toBe('第二次模型训练专家摘要')
    wrapper.unmount()
  })

  it('收起后到达的过期响应被忽略；重新打开只展示新请求结果', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory())
    const stale = deferred<any>()
    vi.mocked(getDirectorSummary)
      .mockReturnValueOnce(stale.promise)
      .mockResolvedValueOnce(summaryInfo({ summary: '新请求的模型训练专家摘要' }))
    const wrapper = mountPanel(7)
    await flushPromises()

    const btn = wrapper.find('[data-testid="director-chat-summary-btn"]')
    await btn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-summary-loading"]').exists()).toBe(true)

    await btn.trigger('click')
    await flushPromises()
    stale.resolve(summaryInfo({ summary: '过期的模型训练专家摘要' }))
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-summary-panel"]').exists()).toBe(false)

    await btn.trigger('click')
    await flushPromises()
    expect(getDirectorSummary).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="director-chat-summary-text"]').text()).toBe('新请求的模型训练专家摘要')
    wrapper.unmount()
  })

  it('切换项目时重置摘要状态，旧项目的迟到响应被忽略', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory())
    const oldPending = deferred<any>()
    vi.mocked(getDirectorSummary).mockImplementation((pid: number) => {
      if (pid === 7) return oldPending.promise
      return Promise.resolve(summaryInfo({ summary: '项目 8 的模型训练专家摘要' }))
    })
    const wrapper = mountPanel(7)
    await flushPromises()

    await wrapper.find('[data-testid="director-chat-summary-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-summary-loading"]').exists()).toBe(true)

    await wrapper.setProps({ projectId: 8 })
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-summary-panel"]').exists()).toBe(false)

    oldPending.resolve(summaryInfo({ summary: '项目 7 的旧摘要' }))
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-summary-panel"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('项目 7 的旧摘要')

    await wrapper.find('[data-testid="director-chat-summary-btn"]').trigger('click')
    await flushPromises()
    expect(getDirectorSummary).toHaveBeenLastCalledWith(8)
    expect(wrapper.find('[data-testid="director-chat-summary-text"]').text()).toBe('项目 8 的模型训练专家摘要')
    wrapper.unmount()
  })

  it('元信息在模型/时间/覆盖消息缺失时只保留 tokens 数', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory())
    vi.mocked(getDirectorSummary).mockResolvedValue(
      summaryInfo({ covered_id: null, model: '', updated_at: null, summary_tokens: 33 }),
    )
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="director-chat-summary-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-summary-meta"]').text()).toBe('约 33 tokens')
    wrapper.unmount()
  })

  it('摘要面板打开时手动压缩成功会刷新摘要', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory({ context: usage(), compression: compression() }))
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    vi.mocked(compactDirector).mockResolvedValue({ compression: compression({ compacted: true }) } as any)
    vi.mocked(getDirectorSummary)
      .mockResolvedValueOnce(summaryInfo({ summary: '压缩前的旧模型训练专家摘要' }))
      .mockResolvedValueOnce(summaryInfo({ summary: '压缩后的新模型训练专家摘要', summary_tokens: 90 }))
    const wrapper = mountPanel(7)
    await flushPromises()

    await wrapper.find('[data-testid="director-chat-summary-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-summary-text"]').text()).toBe('压缩前的旧模型训练专家摘要')

    await wrapper.find('[data-testid="context-compact-btn"]').trigger('click')
    await flushPromises()
    await flushPromises()
    await flushPromises()

    expect(compactDirector).toHaveBeenCalledWith(7)
    expect(getDirectorSummary).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="director-chat-summary-text"]').text()).toBe('压缩后的新模型训练专家摘要')
    expect(wrapper.find('[data-testid="director-chat-summary-meta"]').text()).toContain('约 90 tokens')
    wrapper.unmount()
  })
})
