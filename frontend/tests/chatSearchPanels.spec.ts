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
import DirectorChatPanel from '../src/components/DirectorChatPanel.vue'

function goalDetail(id = 4, overrides: Record<string, any> = {}): any {
  return {
    id,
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

function graphData(goalId = 4, overrides: Record<string, any> = {}): any {
  return {
    goal_id: goalId,
    mode: 'focus',
    hist_count: 0,
    live_count: 0,
    ghost_count: 0,
    node_count: 0,
    hidden_count: 0,
    nodes: [],
    edges: [],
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

function mockResearchApi(historyHandler: (url: string) => Promise<any>) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
    if (url === '/goals/4/coordinator/messages') return historyHandler(url)
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
}

function chatHistory(messages: any[], overrides: Record<string, any> = {}) {
  return { messages, notices: [], agent_ready: true, ...overrides }
}

function coordinatorMessages(): any[] {
  return [
    { id: 1, role: 'user', content: '现在进展如何？', tools: [], created_at: '2026-12-23 10:00:00' },
    { id: 2, role: 'assistant', content: '进展顺利，准确率提升到 91%。', tools: [], created_at: '2026-12-23 10:01:00' },
    {
      id: 3,
      role: 'assistant',
      content: '准备下一步实验。',
      tools: [
        { name: 'read_file', ok: true, summary: '读取配置', purpose: '查看训练配置', args: { path: '/data/cfg.yaml' }, output: 'lr=0.001' },
      ],
      created_at: '2026-12-23 10:02:00',
    },
  ]
}

function directorHistory(messages: any[], overrides: Record<string, any> = {}): any {
  return {
    messages,
    generating: false,
    available_tools: [{ name: 'read_strategy', description: '读取项目研究战略与目标方向台账' }],
    system_prompt: '你是项目模型训练专家。',
    agent_ready: true,
    can_send: true,
    ...overrides,
  }
}

function directorDefaultMessages(): any[] {
  return [
    { id: 1, role: 'user', content: '项目为什么连续停滞？', tools: [], created_at: '2026-12-23 10:00:00' },
    {
      id: 2,
      role: 'assistant',
      content: '我查看了项目最近十次实验与当前战略。',
      tools: [
        { name: 'read_strategy', ok: true, summary: '已读取项目战略 v3', purpose: '了解当前研究方向', args: { goal_id: 4 }, output: '战略正文' },
      ],
      created_at: '2026-12-23 10:01:00',
    },
  ]
}

const scrollSpy = vi.fn()

/** scrollIntoView 以方法形式调用：参数只有 options，mock 的 this 即被滚动元素 */
function lastScroll() {
  const calls = scrollSpy.mock.calls
  const contexts = scrollSpy.mock.contexts
  return {
    target: contexts[contexts.length - 1] as Element,
    options: (calls[calls.length - 1] || [])[0],
  }
}

function msgItems(wrapper: ReturnType<typeof mount>) {
  return wrapper.findAll('[data-testid="goal-chat-msg"]')
}

function hitItems(wrapper: ReturnType<typeof mount>) {
  return wrapper.findAll('[data-testid="goal-chat-msg"]').filter((m) => m.classes().includes('chat-search-hit'))
}

function currentItem(wrapper: ReturnType<typeof mount>) {
  return wrapper.findAll('[data-testid="goal-chat-msg"]').filter((m) => m.classes().includes('chat-search-current'))
}

beforeEach(() => {
  vi.clearAllMocks()
  scrollSpy.mockReset()
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
    configurable: true,
    writable: true,
    value: scrollSpy,
  })
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
})

afterEach(() => {
  vi.useRealTimers()
})

async function openChatSearch(wrapper: ReturnType<typeof mount>) {
  const toggle = wrapper.find('[data-testid="goal-chat-search-toggle"]')
  if (toggle.attributes("aria-expanded") !== "true") await toggle.trigger("click")
}

describe('协调者对话内搜索（ResearchView）', () => {
  it('空对话不显示搜索入口，有消息时显示', async () => {
    mockResearchApi(() => Promise.resolve(chatHistory([])))
    const emptyWrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(emptyWrapper)
    expect(emptyWrapper.find('[data-testid="goal-chat-search-input"]').exists()).toBe(false)
    expect(emptyWrapper.find('[data-testid="goal-chat-search"]').exists()).toBe(false)
    emptyWrapper.unmount()

    mockResearchApi(() => Promise.resolve(chatHistory(coordinatorMessages())))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await openChatSearch(wrapper)
    const input = wrapper.find('[data-testid="goal-chat-search-input"]')
    expect(input.exists()).toBe(true)
    expect(input.attributes('placeholder')).toBe('搜索对话内容')
    wrapper.unmount()
  })

  it('输入查询后回车：显示匹配数量、高亮命中消息与当前项，并滚动到当前匹配', async () => {
    mockResearchApi(() => Promise.resolve(chatHistory(coordinatorMessages())))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await openChatSearch(wrapper)

    const input = wrapper.find('[data-testid="goal-chat-search-input"]')
    await input.setValue('进展')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toBe('第 1 / 2 条')
    const hits = hitItems(wrapper)
    expect(hits).toHaveLength(2)
    expect(hits.map((h) => h.attributes('data-chat-index'))).toEqual(['0', '1'])
    expect(currentItem(wrapper)).toHaveLength(1)
    expect(currentItem(wrapper)[0].attributes('data-chat-index')).toBe('0')
    expect(msgItems(wrapper)[2].classes()).not.toContain('chat-search-hit')

    expect(scrollSpy).toHaveBeenCalled()
    const { target, options } = lastScroll()
    expect(target.getAttribute('data-chat-index')).toBe('0')
    expect(options).toEqual({ block: 'center' })

    // 匹配下拉列表安全渲染高亮 <mark>（不拼 HTML）
    const results = wrapper.find('[data-testid="goal-chat-search-results"]')
    expect(results.exists()).toBe(true)
    expect(wrapper.findAll('[data-testid^="goal-chat-search-result-"]')).toHaveLength(2)
    const marks = results.findAll('mark.chat-search-mark')
    expect(marks.length).toBeGreaterThanOrEqual(2)
    expect(marks[0].text()).toBe('进展')
    wrapper.unmount()
  })

  it('上/下一条循环跳转并更新当前高亮与滚动目标', async () => {
    mockResearchApi(() => Promise.resolve(chatHistory(coordinatorMessages())))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await openChatSearch(wrapper)

    const input = wrapper.find('[data-testid="goal-chat-search-input"]')
    await input.setValue('进展')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(currentItem(wrapper)[0].attributes('data-chat-index')).toBe('0')

    await wrapper.find('[data-testid="goal-chat-search-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toBe('第 2 / 2 条')
    expect(currentItem(wrapper)[0].attributes('data-chat-index')).toBe('1')
    expect(lastScroll().target.getAttribute('data-chat-index')).toBe('1')
    expect(lastScroll().options).toEqual({ block: 'center' })

    // 末尾继续下一条循环回第一条
    await wrapper.find('[data-testid="goal-chat-search-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toBe('第 1 / 2 条')
    expect(currentItem(wrapper)[0].attributes('data-chat-index')).toBe('0')

    // 第一条上一条循环到最后一条
    await wrapper.find('[data-testid="goal-chat-search-prev"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toBe('第 2 / 2 条')
    expect(currentItem(wrapper)[0].attributes('data-chat-index')).toBe('1')

    // 点击下拉中的第一条跳转
    await wrapper.find('[data-testid="goal-chat-search-result-0"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toBe('第 1 / 2 条')
    expect(currentItem(wrapper)[0].attributes('data-chat-index')).toBe('0')
    wrapper.unmount()
  })

  it('支持工具卡片字段命中（args/output），无匹配显示「无匹配」且上下条禁用', async () => {
    mockResearchApi(() => Promise.resolve(chatHistory(coordinatorMessages())))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await openChatSearch(wrapper)

    const input = wrapper.find('[data-testid="goal-chat-search-input"]')
    await input.setValue('lr=0.001')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toBe('第 1 / 1 条')
    expect(hitItems(wrapper)).toHaveLength(1)
    expect(hitItems(wrapper)[0].attributes('data-chat-index')).toBe('2')

    await input.setValue('绝对不存在的关键词')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toBe('无匹配')
    expect(hitItems(wrapper)).toHaveLength(0)
    expect(currentItem(wrapper)).toHaveLength(0)
    expect(wrapper.find('[data-testid="goal-chat-search-results"]').exists()).toBe(false)
    expect((wrapper.find('[data-testid="goal-chat-search-prev"]').element as HTMLButtonElement).disabled).toBe(true)
    expect((wrapper.find('[data-testid="goal-chat-search-next"]').element as HTMLButtonElement).disabled).toBe(true)
    wrapper.unmount()
  })

  it('输入去抖 200ms 自动执行搜索，清除后恢复原样', async () => {
    mockResearchApi(() => Promise.resolve(chatHistory(coordinatorMessages())))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await openChatSearch(wrapper)

    const input = wrapper.find('[data-testid="goal-chat-search-input"]')
    await input.setValue('进展')
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').exists()).toBe(false)
    await new Promise((r) => setTimeout(r, 260))
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toBe('第 1 / 2 条')
    expect(hitItems(wrapper)).toHaveLength(2)

    const clear = wrapper.find('[data-testid="goal-chat-search-clear"]')
    expect(clear.exists()).toBe(true)
    await clear.trigger('click')
    await flushPromises()
    expect((input.element as HTMLInputElement).value).toBe('')
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-search-prev"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-search-next"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-search-clear"]').exists()).toBe(false)
    expect(hitItems(wrapper)).toHaveLength(0)
    expect(currentItem(wrapper)).toHaveLength(0)
    // 原有消息仍正常显示
    expect(msgItems(wrapper)).toHaveLength(3)
    wrapper.unmount()
  })

  it('消息刷新后重新计算匹配，当前匹配越界回退到第一条；清除输入不保留旧匹配', async () => {
    let calls = 0
    mockResearchApi(() => {
      calls += 1
      if (calls === 1) return Promise.resolve(chatHistory(coordinatorMessages()))
      // 刷新后只剩 1 条匹配（原来第 2 条匹配被删掉），并新增一条含搜索词的消息
      return Promise.resolve(
        chatHistory([
          { id: 1, role: 'user', content: '现在进展如何？', tools: [], created_at: '2026-12-23 10:00:00' },
          { id: 3, role: 'assistant', content: '准备下一步实验。', tools: [], created_at: '2026-12-23 10:02:00' },
        ]),
      )
    })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    await openChatSearch(wrapper)

    const input = wrapper.find('[data-testid="goal-chat-search-input"]')
    await input.setValue('进展')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toBe('第 1 / 2 条')
    await wrapper.find('[data-testid="goal-chat-search-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toBe('第 2 / 2 条')

    // 周期静默刷新后只剩 1 条匹配：越界回退到 0，计数更新
    vi.advanceTimersByTime(5000)
    await flushPromises()
    expect(calls).toBeGreaterThanOrEqual(2)
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toBe('第 1 / 1 条')
    expect(hitItems(wrapper)).toHaveLength(1)
    expect(currentItem(wrapper)[0].attributes('data-chat-index')).toBe('0')
    expect((input.element as HTMLInputElement).value).toBe('进展')

    // 清空输入（不点清除按钮）也会退出搜索状态
    await input.setValue('  ')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').exists()).toBe(false)
    expect(hitItems(wrapper)).toHaveLength(0)
    wrapper.unmount()
  })
})

describe('模型训练专家对话内搜索（DirectorChatPanel）', () => {
  function mountPanel(projectId = 7) {
    return mount(DirectorChatPanel, {
      props: { projectId },
      global: { stubs: { teleport: true } },
    })
  }

  function directorItems(wrapper: ReturnType<typeof mountPanel>) {
    return wrapper.findAll('[data-testid="director-chat-msg"]')
  }

  function directorHits(wrapper: ReturnType<typeof mountPanel>) {
    return wrapper.findAll('[data-testid="director-chat-msg"]').filter((m) => m.classes().includes('chat-search-hit'))
  }

  function directorCurrent(wrapper: ReturnType<typeof mountPanel>) {
    return wrapper.findAll('[data-testid="director-chat-msg"]').filter((m) => m.classes().includes('chat-search-current'))
  }

  it('空消息不显示搜索入口；有消息时显示', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory([]))
    const emptyWrapper = mountPanel(7)
    await flushPromises()
    expect(emptyWrapper.find('[data-testid="director-chat-search-input"]').exists()).toBe(false)
    emptyWrapper.unmount()

    vi.mocked(api.get).mockResolvedValue(directorHistory(directorDefaultMessages()))
    const wrapper = mountPanel(7)
    await flushPromises()
    const input = wrapper.find('[data-testid="director-chat-search-input"]')
    expect(input.exists()).toBe(true)
    expect(input.attributes('placeholder')).toBe('搜索对话内容')
    wrapper.unmount()
  })

  it('输入查询→计数→上/下一条跳转与滚动→清除，工具字段也可命中', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory(directorDefaultMessages()))
    const wrapper = mountPanel(7)
    await flushPromises()

    const input = wrapper.find('[data-testid="director-chat-search-input"]')
    await input.setValue('项目')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(wrapper.find('[data-testid="director-chat-search-count"]').text()).toBe('第 1 / 2 条')
    const hits = directorHits(wrapper)
    expect(hits).toHaveLength(2)
    expect(hits.map((h) => h.attributes('data-chat-index'))).toEqual(['0', '1'])
    expect(directorCurrent(wrapper)[0].attributes('data-chat-index')).toBe('0')
    expect(scrollSpy).toHaveBeenCalled()
    expect(lastScroll().target.getAttribute('data-chat-index')).toBe('0')
    expect(lastScroll().options).toEqual({ block: 'center' })
    expect(wrapper.findAll('[data-testid="director-chat-search-results"] mark.chat-search-mark').length).toBeGreaterThanOrEqual(2)

    await wrapper.find('[data-testid="director-chat-search-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-search-count"]').text()).toBe('第 2 / 2 条')
    expect(directorCurrent(wrapper)[0].attributes('data-chat-index')).toBe('1')
    expect(lastScroll().target.getAttribute('data-chat-index')).toBe('1')

    await wrapper.find('[data-testid="director-chat-search-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-search-count"]').text()).toBe('第 1 / 2 条')
    expect(directorCurrent(wrapper)[0].attributes('data-chat-index')).toBe('0')

    await wrapper.find('[data-testid="director-chat-search-prev"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-search-count"]').text()).toBe('第 2 / 2 条')

    // 工具卡片 purpose/summary/output 命中
    await input.setValue('战略正文')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-search-count"]').text()).toBe('第 1 / 1 条')
    expect(directorHits(wrapper)[0].attributes('data-chat-index')).toBe('1')

    // 无匹配
    await input.setValue('完全不存在的内容')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-search-count"]').text()).toBe('无匹配')
    expect(directorHits(wrapper)).toHaveLength(0)
    expect((wrapper.find('[data-testid="director-chat-search-next"]').element as HTMLButtonElement).disabled).toBe(true)

    // 清除恢复
    await wrapper.find('[data-testid="director-chat-search-clear"]').trigger('click')
    await flushPromises()
    expect((input.element as HTMLInputElement).value).toBe('')
    expect(wrapper.find('[data-testid="director-chat-search-count"]').exists()).toBe(false)
    expect(directorHits(wrapper)).toHaveLength(0)
    expect(directorCurrent(wrapper)).toHaveLength(0)
    // 原有消息与气泡仍正常显示
    expect(directorItems(wrapper)).toHaveLength(2)
    expect(wrapper.find('[data-testid="director-chat-bubble"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('系统提示消息也带索引并可被搜索高亮', async () => {
    vi.mocked(api.get).mockResolvedValue(
      directorHistory([
        { id: null, role: 'system', content: '服务重启，本轮已中断', tools: [], created_at: '2026-12-23 10:03:00' },
        { id: 1, role: 'user', content: '继续', tools: [], created_at: '2026-12-23 10:04:00' },
      ]),
    )
    const wrapper = mountPanel(7)
    await flushPromises()

    const input = wrapper.find('[data-testid="director-chat-search-input"]')
    await input.setValue('重启')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    const note = wrapper.find('[data-testid="director-chat-system-note"]')
    expect(note.exists()).toBe(true)
    expect(note.attributes('data-chat-index')).toBe('0')
    expect(note.classes()).toContain('chat-search-hit')
    expect(note.classes()).toContain('chat-search-current')
    expect(wrapper.find('[data-testid="director-chat-search-count"]').text()).toBe('第 1 / 1 条')
    wrapper.unmount()
  })
})
