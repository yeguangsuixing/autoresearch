import { flushPromises, mount } from '@vue/test-utils'
import { openCoordinatorWindow } from './coordinatorWindow'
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

import { api, streamRequest } from '../src/api/client'
import ResearchView from '../src/views/ResearchView.vue'
import { useWindowsStore } from '../src/stores/windows'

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

function graphData(goalId = 4): any {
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

function mockApi(history: () => Promise<any>, goal: Record<string, any> = {}) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail(4, goal))
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
    if (url === '/goals/4/coordinator/messages') return history()
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
}

function messagesOf(count: number) {
  return Array.from({ length: count }, (_, i) => ({
    id: i + 1,
    role: i % 2 === 0 ? 'user' : 'assistant',
    content: `消息 ${i + 1}`,
    tools: [],
    created_at: `2026-12-23 ${String(10 + Math.floor(i / 60)).padStart(2, '0')}:${String(i % 60).padStart(2, '0')}:00`,
  }))
}

function deferred<T>() {
  let resolve!: (v: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ResearchView 协调者对话浮动窗口', () => {
  it('默认隐藏窗口；点击入口按钮打开，最小化后隐藏、恢复后重新出现', async () => {
    mockApi(() =>
      Promise.resolve({
        messages: [{ id: 1, role: 'user', content: '历史问题', tools: [], created_at: '2026-12-23 10:00:00' }],
        notices: [{ id: 9, text: '平台事件', state: '已回复', created_at: '2026-12-23 10:01:00' }],
        agent_ready: true,
      }),
    )

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const store = useWindowsStore()
    const meta = () => store.items['goal-coordinator']

    // 页面只保留入口卡片，协调者浮动窗口默认隐藏（不自动弹出）
    expect(wrapper.find('[data-testid="goal-chat-open-window"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-open-window"]').text()).toBe('与协调者对话')
    expect(wrapper.find('[data-testid="floating-window"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-thread"]').exists()).toBe(false)
    expect(meta()?.open).toBe(false)
    expect(meta()?.minimized).toBe(false)
    // 窗口登记了当前目标的标题与 path，供打开后使用
    expect(meta()?.title).toContain('与协调者对话')
    expect(meta()?.path).toBe('/goals/4')

    // 点击入口按钮打开窗口，对话内容挂载
    await wrapper.find('[data-testid="goal-chat-open-window"]').trigger('click')
    await flushPromises()
    expect(meta()?.open).toBe(true)
    expect(wrapper.find('[data-testid="floating-window"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-thread"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]').length).toBe(1)
    expect(wrapper.find('[data-testid="goal-chat-event"]').exists()).toBe(true)

    // 每条消息/事件都带离屏渲染优化类
    expect(wrapper.find('[data-testid="goal-chat-msg"]').classes()).toContain('chat-cv')
    expect(wrapper.find('[data-testid="goal-chat-event"]').classes()).toContain('chat-cv')

    // 关闭后对话 DOM 消失，点击入口按钮重新打开
    store.setOpen('goal-coordinator', false)
    await nextTick()
    expect(wrapper.find('[data-testid="floating-window"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-thread"]').exists()).toBe(false)

    await wrapper.find('[data-testid="goal-chat-open-window"]').trigger('click')
    await nextTick()
    await flushPromises()
    expect(meta()?.open).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-thread"]').exists()).toBe(true)

    // 最小化：窗口内容不渲染，store 记下 minimized
    store.minimize('goal-coordinator')
    await nextTick()
    expect(meta()?.minimized).toBe(true)
    expect(wrapper.find('[data-testid="floating-window"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-thread"]').exists()).toBe(false)

    // 顶栏图标点击 = restore：restoreSeq 自增，窗口与对话内容一起回来
    const seqBefore = store.restoreSeq
    store.restore('goal-coordinator')
    expect(store.restoreSeq).toBe(seqBefore + 1)
    await nextTick()
    await flushPromises()
    expect(meta()?.minimized).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-thread"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]').length).toBe(1)

    wrapper.unmount()
    // 离开目标页注销窗口，顶栏不再残留图标
    expect(store.items['goal-coordinator']).toBeUndefined()
  })

  it('150 条消息默认只渲染最近 60 条，每次向前加载 40 条，全部加载后按钮消失', async () => {
    mockApi(() => Promise.resolve({ messages: messagesOf(150), notices: [], agent_ready: true }))

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    const count = () => wrapper.findAll('[data-testid="goal-chat-msg"]').length
    const loadEarlier = () => wrapper.find('[data-testid="goal-chat-load-earlier"]')

    expect(count()).toBe(60)
    expect(loadEarlier().exists()).toBe(true)
    expect(loadEarlier().text()).toContain('加载更早 40 条')
    // 渲染的是最新 60 条（第 91–150 条），最早的未渲染
    expect(wrapper.text()).toContain('消息 150')
    expect(wrapper.text()).not.toContain('消息 90')

    await loadEarlier().trigger('click')
    await nextTick()
    expect(count()).toBe(100)
    expect(loadEarlier().text()).toContain('加载更早 40 条')

    await loadEarlier().trigger('click')
    await nextTick()
    expect(count()).toBe(140)
    expect(loadEarlier().text()).toContain('加载更早 10 条')

    await loadEarlier().trigger('click')
    await nextTick()
    expect(count()).toBe(150)
    expect(loadEarlier().exists()).toBe(false)

    wrapper.unmount()
  })

  it('距底 < 80px 自动跟随新内容，远离底部时不强制滚动并显示「回到最新」', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    mockApi(
      () =>
        Promise.resolve({
          messages: [{ id: 1, role: 'user', content: '历史问题', tools: [], created_at: '2026-12-23 10:00:00' }],
          notices: [],
          agent_ready: true,
        }),
      { mine: true },
    )

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    const thread = wrapper.find('[data-testid="goal-chat-thread"]')
    const el = thread.element as HTMLElement
    Object.defineProperty(el, 'scrollHeight', { configurable: true, value: 1000 })
    Object.defineProperty(el, 'clientHeight', { configurable: true, value: 400 })

    await wrapper.find('[data-testid="goal-chat-input"]').setValue('滚动测试')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()

    // 贴底：新内容到达后自动滚到底
    el.scrollTop = 1000
    await thread.trigger('scroll')
    expect(wrapper.find('[data-testid="goal-chat-back-latest"]').exists()).toBe(false)
    onEvent!({ type: 'text', text: '第一段增量', created_at: '2026-12-23 11:00:01' })
    await flushPromises()
    expect(el.scrollTop).toBe(1000)

    // 远离底部（距底 1000px）：不再强制跟随，出现「回到最新」
    el.scrollTop = 0
    await thread.trigger('scroll')
    expect(wrapper.find('[data-testid="goal-chat-back-latest"]').exists()).toBe(true)
    onEvent!({ type: 'text', text: '第二段增量', created_at: '2026-12-23 11:00:02' })
    await flushPromises()
    expect(el.scrollTop).toBe(0)
    expect(wrapper.find('[data-testid="goal-chat-stream-text"]').text()).toContain('第二段增量')

    // 上滑后收到同位置 scroll 事件（布局/锚定变化）不能重新开启跟随
    el.scrollTop = 1000
    await thread.trigger('scroll')
    expect(wrapper.find('[data-testid="goal-chat-back-latest"]').exists()).toBe(false)
    el.scrollTop = 550
    await thread.trigger('scroll')
    expect(wrapper.find('[data-testid="goal-chat-back-latest"]').exists()).toBe(true)
    await thread.trigger('scroll')
    expect(wrapper.find('[data-testid="goal-chat-back-latest"]').exists()).toBe(true)
    onEvent!({ type: 'text', text: '第三段增量', created_at: '2026-12-23 11:00:02.5' })
    await flushPromises()
    expect(el.scrollTop).toBe(550)

    // 点击「回到最新」恢复跟随并滚到底
    await wrapper.find('[data-testid="goal-chat-back-latest"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-back-latest"]').exists()).toBe(false)
    expect(el.scrollTop).toBe(1000)

    onEvent!({ type: 'done', message: { id: 2, role: 'assistant', content: '结束', tools: [], created_at: '2026-12-23 11:00:03' } })
    stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('搜索时渲染全部消息，避免只在已渲染窗口里匹配', async () => {
    mockApi(() => Promise.resolve({ messages: messagesOf(150), notices: [], agent_ready: true }))

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]').length).toBe(60)

    await wrapper.find('[data-testid="goal-chat-search-toggle"]').trigger('click')
    await wrapper.find('[data-testid="goal-chat-search-input"]').setValue('消息 5')
    await wrapper.find('[data-testid="goal-chat-search-input"]').trigger('keydown.enter')
    await flushPromises()

    // 匹配全部 150 条消息，全部渲染后可定位到未渲染窗口之外的结果
    expect(wrapper.find('[data-testid="goal-chat-search-count"]').text()).toContain('/')
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]').length).toBe(150)
    expect(wrapper.find('[data-testid="goal-chat-load-earlier"]').exists()).toBe(false)

    wrapper.unmount()
  })
})
