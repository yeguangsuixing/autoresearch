import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

vi.mock('../src/api/client', async () =>
  (await import('./helpers/mockApiClient')).apiClientMock({
    getGoalHypotheses: vi.fn().mockResolvedValue({ hypotheses: [], counts: { total: 0, open: 0, testing: 0, supported: 0, refuted: 0, inconclusive: 0, dropped: 0 } }),
  }),
)

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

const route = reactive({ params: { id: '4' } })

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, getDirectorReviewSettings, listDirectorReviews } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
import ResearchView from '../src/views/ResearchView.vue'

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
    ...overrides,
  }
}

function graphData(goalId = 4): any {
  return { goal_id: goalId, mode: 'focus', hist_count: 0, live_count: 0, ghost_count: 0, node_count: 0, hidden_count: 0, nodes: [], edges: [] }
}
function strategy(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    project_id: 7,
    version: 3,
    status: 'ok',
    provider: 'openai',
    model: 'gpt-test',
    summary: '项目整体战略摘要',
    diagnosis: '当前瓶颈在数据增强',
    // 假设单一事实源：新战略不再带 hypotheses 自由文本（旧数据字段仅作历史兼容，前端不渲染）
    goals: [
      {
        goal_id: 4,
        assessment: '本目标评估内容',
        focus: '本目标重点方向',
        ideas: [
          { title: '目标四方向一', direction: '数据', kind: 1, change: '增加数据增强', hypothesis: 'H2', rationale: '有实验依据', risk: '可能过拟合' },
        ],
        avoid: ['避免过大学习率'],
        next_steps: ['先跑基线对比'],
      },
      {
        goal_id: 9,
        assessment: '其他目标评估',
        focus: '其他目标重点',
        ideas: [{ title: '其他目标方向不应展示', direction: '结构', change: '改结构' }],
        avoid: ['其他目标避免项'],
        next_steps: ['其他目标动作'],
      },
    ],
    next_steps: ['项目级后续动作A'],
    error: '',
    latency_ms: 1234,
    created_at: '2026-12-23 10:00:00',
    ...overrides,
  }
}

function overview(overrides: Record<string, any> = {}): any {
  const s = strategy()
  return {
    latest: s,
    last_run: s,
    history: [s],
    job: { running: false, started_at: null, elapsed_seconds: 0, error: '', finished: false },
    stagnation: {},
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

type TimerTask = { id: number; fn: () => void }
let timerTasks: TimerTask[] = []
let nextTimerId = 1

function runNextTimer() {
  const t = timerTasks.shift()
  if (t) t.fn()
}

function mockApi(ov: any, handlers: { status?: (n: number) => Promise<any>; overviewCalls?: (n: number) => Promise<any> } = {}) {
  let overviewCount = 0
  let statusCount = 0
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
    if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [] })
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    if (url === '/projects/7/strategy?goal_id=4') {
      overviewCount += 1
      if (handlers.overviewCalls) return handlers.overviewCalls(overviewCount)
      return Promise.resolve(ov)
    }
    if (url === '/projects/7/strategy/status?goal_id=4') {
      statusCount += 1
      if (handlers.status) return handlers.status(statusCount)
      return Promise.resolve({ running: false, started_at: 1, elapsed_seconds: 1, error: '', finished: true })
    }
    return Promise.reject(new Error('unexpected ' + url))
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  timerTasks = []
  nextTimerId = 1
  const realSetTimeout = window.setTimeout.bind(window)
  const realClearTimeout = window.clearTimeout.bind(window)
  vi.spyOn(window, 'setTimeout').mockImplementation(((fn: any, delay?: number, ...args: any[]) => {
    if (delay === 1000) {
      const id = nextTimerId++
      timerTasks.push({ id, fn: () => fn(...args) })
      return id as any
    }
    return realSetTimeout(fn, delay, ...args) as any
  }) as any)
  vi.spyOn(window, 'clearTimeout').mockImplementation(((id: any) => {
    const idx = timerTasks.findIndex((t) => t.id === id)
    if (idx >= 0) {
      timerTasks.splice(idx, 1)
      return
    }
    realClearTimeout(id)
  }) as any)
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('ResearchView 模型训练专家战略', () => {
  it('加载并渲染 latest 战略：摘要、诊断、假设、当前目标方向与避免事项、后续动作', async () => {
    mockApi(overview())
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const board = wrapper.find('[data-testid="research-strategy"]')
    expect(board.exists()).toBe(true)
    expect(board.text()).toContain('本目标研究战略')
    expect(board.text()).toContain('v3')
    expect(board.text()).toContain('gpt-test')
    expect(board.text()).toContain('1234 ms')
    expect(board.text()).toContain('2026-12-23 10:00:00')
    expect(wrapper.find('[data-testid="strategy-summary"]').text()).toBe('项目整体战略摘要')
    expect(wrapper.find('[data-testid="strategy-diagnosis"]').text()).toContain('诊断')
    expect(wrapper.find('[data-testid="strategy-diagnosis"]').text()).toContain('当前瓶颈在数据增强')
    // 战略卡片不再渲染 hypotheses 自由文本（假设统一在假设账本卡片展示）；idea.hypothesis 只显示账本 code
    expect(wrapper.find('[data-testid="strategy-hypotheses"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="strategy-assessment"]').text()).toContain('本目标评估内容')
    expect(wrapper.find('[data-testid="strategy-focus"]').text()).toContain('本目标重点方向')
    expect(wrapper.find('[data-testid="strategy-idea"]').text()).toContain('目标四方向一')
    expect(wrapper.find('[data-testid="strategy-idea"]').text()).toContain('增加数据增强')
    expect(wrapper.find('[data-testid="strategy-idea"]').text()).toContain('假设：H2')
    expect(wrapper.find('[data-testid="strategy-idea"]').text()).toContain('有实验依据')
    expect(wrapper.find('[data-testid="strategy-idea"]').text()).toContain('可能过拟合')
    expect(wrapper.find('[data-testid="strategy-avoid"]').text()).toContain('应避免')
    expect(wrapper.find('[data-testid="strategy-avoid"]').text()).toContain('避免过大学习率')
    expect(wrapper.find('[data-testid="strategy-goal-next-steps"]').text()).toContain('先跑基线对比')
    expect(wrapper.find('[data-testid="strategy-next-steps"]').text()).toContain('项目级后续动作A')
    // 生成按钮已移至专家对话头部（复盘按钮右侧），战略卡片不再重复展示
    expect(wrapper.find('[data-testid="goal-strategy-panel"] [data-testid="btn-research-strategy"]').exists()).toBe(false)
    mockDirector()
    await openDirector(wrapper)
    const director = wrapper.find('[data-testid="director-chat"]')
    expect(director.exists()).toBe(true)
    expect(director.find('[data-testid="btn-research-strategy"]').exists()).toBe(true)
    wrapper.unmount()
  })

  function mockDirector() {
    const base = vi.mocked(api.get).getMockImplementation()!
    vi.mocked(api.get).mockImplementation((url: string, ...rest: any[]) => {
      if (url.startsWith('/projects/7/director/messages')) {
        return Promise.resolve({ messages: [], generating: false, available_tools: [], system_prompt: '', agent_ready: true, can_send: true })
      }
      return base(url, ...rest)
    })
    vi.mocked(listDirectorReviews).mockResolvedValue({ reviews: [] } as any)
    vi.mocked(getDirectorReviewSettings).mockResolvedValue({ interval_minutes: 60 } as any)
  }
  async function openDirector(wrapper: ReturnType<typeof mount>) {
    await wrapper.find('[data-testid="goal-director-open"]').trigger('click')
    await flushPromises()
  }
  it('其他目标的 ideas 与 avoid 不显示', async () => {
    mockApi(overview())
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    expect(wrapper.findAll('[data-testid="strategy-idea"]')).toHaveLength(1)
    const board = wrapper.find('[data-testid="research-strategy"]')
    expect(board.text()).not.toContain('其他目标方向不应展示')
    expect(board.text()).not.toContain('其他目标避免项')
    expect(board.text()).not.toContain('其他目标动作')
    wrapper.unmount()
  })

  it('非目标属主仍展示 latest 战略；生成按钮位于专家对话头部而非战略卡片', async () => {
    mockApi(overview())
    const originalGet = vi.mocked(api.get).getMockImplementation()!
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail(4, { mine: false }))
      return originalGet(url)
    })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    expect(wrapper.find('[data-testid="goal-strategy-panel"] [data-testid="btn-research-strategy"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="research-strategy"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="strategy-summary"]').text()).toBe('项目整体战略摘要')
    mockDirector()
    await openDirector(wrapper)
    expect(wrapper.find('[data-testid="director-chat"]').find('[data-testid="btn-research-strategy"]').exists()).toBe(true)
    wrapper.unmount()
  })
  it('专家对话头部生成战略：调用项目战略接口并轮询状态，完成后通知 ResearchView 刷新战略概览', async () => {
    vi.mocked(api.post).mockResolvedValue({ running: true, already: false, started_at: 1, elapsed_seconds: 0, error: '', finished: false } as any)
    mockApi(overview(), {
      overviewCalls: (n) => {
        if (n === 1) return Promise.resolve(overview({ latest: null, last_run: null, history: [] }))
        return Promise.resolve(
          overview({
            latest: strategy({
              version: 4,
              goals: [
                {
                  goal_id: 4,
                  assessment: '新评估',
                  focus: '新重点',
                  ideas: [
                    { title: '新方向一', direction: '数据', change: '变更一' },
                    { title: '新方向二', direction: '结构', change: '变更二' },
                  ],
                  avoid: [],
                  next_steps: [],
                },
              ],
            }),
          }),
        )
      },
      status: (n) =>
        n === 1
          ? Promise.resolve({ running: true, started_at: 1, elapsed_seconds: 3, error: '', finished: false })
          : Promise.resolve({ running: false, started_at: 1, elapsed_seconds: 8, error: '', finished: true }),
    })
    mockDirector()

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(wrapper.find('[data-testid="strategy-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-strategy-panel"] [data-testid="btn-research-strategy"]').exists()).toBe(false)

    // 打开专家对话窗口：生成按钮在窗口头部
    await openDirector(wrapper)
    const dir = wrapper.find('[data-testid="director-chat"]')
    expect(dir.exists()).toBe(true)
    const btn = dir.find('[data-testid="btn-research-strategy"]')
    expect(btn.exists()).toBe(true)

    // Strategy 卡片里的错误面板未显示 → 走 DirectorChatPanel 内部生成 + 轮询
    await btn.trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/projects/7/strategy/generate', { goal_id: 4 })
    expect(dir.find('[data-testid="btn-research-strategy"]').text()).toBe('生成中…')
    expect(dir.find('[data-testid="btn-research-strategy"]').attributes('disabled')).toBeDefined()

    // 第一次状态轮询：仍在运行
    runNextTimer()
    await flushPromises()
    expect(wrapper.find('[data-testid="strategy-empty"]').exists()).toBe(true)

    // 第二次状态轮询：完成 → 按钮恢复，emit strategy-generated → ResearchView 强制刷新 overview
    runNextTimer()
    await flushPromises()
    expect(dir.find('[data-testid="btn-research-strategy"]').text()).toBe('模型训练专家生成战略')
    expect(dir.find('[data-testid="director-strategy-status"]').text()).toContain('战略已生成')
    expect(wrapper.find('[data-testid="research-strategy"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="research-strategy"]').text()).toContain('v4')
    expect(wrapper.findAll('[data-testid="strategy-idea"]')).toHaveLength(2)
    const successCalls = vi.mocked(ElMessage.success).mock.calls.map((c) => String(c[0]))
    expect(successCalls.some((m) => m.includes('战略已生成'))).toBe(true)
    wrapper.unmount()
  })

  it('专家对话头部生成接口普通失败时在对话内展示错误并弹出错误提示', async () => {
    mockApi(overview())
    mockDirector()
    vi.mocked(api.post).mockRejectedValue(new Error('模型调用失败'))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openDirector(wrapper)

    const dir = wrapper.find('[data-testid="director-chat"]')
    await dir.find('[data-testid="btn-research-strategy"]').trigger('click')
    await flushPromises()
    expect(dir.find('[data-testid="director-strategy-error"]').text()).toContain('模型调用失败')
    expect(vi.mocked(ElMessage.error).mock.calls.map((c) => String(c[0])).some((m) => m.includes('模型调用失败'))).toBe(true)
    expect(dir.find('[data-testid="btn-research-strategy"]').text()).toBe('模型训练专家生成战略')
    wrapper.unmount()
  })
  it('专家对话头部生成接口返回 409 时复用 warning 提示并展示错误', async () => {
    mockApi(overview())
    mockDirector()
    const err: any = new Error('未配置可用模型，请先在个人设置中配置')
    err.status = 409
    vi.mocked(api.post).mockRejectedValue(err)
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openDirector(wrapper)

    const dir = wrapper.find('[data-testid="director-chat"]')
    await dir.find('[data-testid="btn-research-strategy"]').trigger('click')
    await flushPromises()
    const warnCalls = vi.mocked(ElMessage.warning).mock.calls.map((c) => String(c[0]))
    expect(warnCalls.some((m) => m.includes('未配置可用模型'))).toBe(true)
    expect(vi.mocked(ElMessage.error)).not.toHaveBeenCalled()
    expect(dir.find('[data-testid="director-strategy-error"]').text()).toContain('未配置可用模型')
    wrapper.unmount()
  })
  it('无任何战略时显示引导文案；仅有失败记录时显示上次失败原因', async () => {
    mockApi(overview({ latest: null, last_run: null, history: [] }))
    const empty = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(empty.find('[data-testid="research-strategy"]').exists()).toBe(false)
    expect(empty.find('[data-testid="strategy-empty"]').text()).toContain('尚未生成本目标研究战略')
    empty.unmount()

    const failedRun = strategy({ id: 2, status: 'error', summary: '', error: '上次模型超时' })
    mockApi(overview({ latest: null, last_run: failedRun, history: [failedRun] }))
    const failed = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(failed.find('[data-testid="strategy-empty"]').exists()).toBe(false)
    expect(failed.find('[data-testid="strategy-last-error"]').text()).toContain('上次模型超时')
    failed.unmount()
  })

  it('收到 project.strategy 事件时（无 goal_id）按 project_id 重新加载战略，其他项目事件不触发', async () => {
    let overviewCount = 0
    mockApi(overview(), {
      overviewCalls: (n) => {
        overviewCount = n
        if (n === 1) return Promise.resolve(overview({ latest: null, last_run: null, history: [] }))
        return Promise.resolve(
          overview({
            latest: strategy({ version: 5, summary: '模型训练专家写入的新战略' }),
          }),
        )
      },
    })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(overviewCount).toBe(1)
    expect(wrapper.find('[data-testid="research-strategy"]').exists()).toBe(false)

    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'project.strategy', project_id: 7 } }))
    await flushPromises()
    expect(overviewCount).toBe(2)
    expect(wrapper.find('[data-testid="research-strategy"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="research-strategy"]').text()).toContain('v5')
    expect(wrapper.find('[data-testid="strategy-summary"]').text()).toBe('模型训练专家写入的新战略')

    // 其他项目的战略事件不应触发当前目标页刷新
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'project.strategy', project_id: 999 } }))
    await flushPromises()
    expect(overviewCount).toBe(2)

    wrapper.unmount()
  })

  it('初始加载与状态轮询均按当前目标 goal_id 请求', async () => {
    mockApi(overview())
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const urls = vi.mocked(api.get).mock.calls.map((c) => String(c[0]))
    expect(urls).toContain('/projects/7/strategy?goal_id=4')
    expect(urls).not.toContain('/projects/7/strategy')
    wrapper.unmount()
  })

  it('project.strategy 事件携带其他 goal_id 不触发刷新，匹配 goal_id 时刷新', async () => {
    let overviewCount = 0
    mockApi(overview(), {
      overviewCalls: (n) => {
        overviewCount = n
        if (n === 1) return Promise.resolve(overview({ latest: null, last_run: null, history: [] }))
        return Promise.resolve(overview({ latest: strategy({ version: 6, summary: '目标四专属新战略' }) }))
      },
    })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(overviewCount).toBe(1)

    // 其他目标的战略事件不刷新当前目标
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'project.strategy', project_id: 7, goal_id: 9 } }))
    await flushPromises()
    expect(overviewCount).toBe(1)
    expect(wrapper.find('[data-testid="research-strategy"]').exists()).toBe(false)

    // 匹配当前目标的战略事件触发刷新
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'project.strategy', project_id: 7, goal_id: 4 } }))
    await flushPromises()
    expect(overviewCount).toBe(2)
    expect(wrapper.find('[data-testid="strategy-summary"]').text()).toBe('目标四专属新战略')
    wrapper.unmount()
  })

  it('展示目标专属的摘要、诊断与更新后的标签文案', async () => {
    mockApi(
      overview({
        latest: strategy({
          summary: '本目标专属摘要',
          diagnosis: '本目标专属诊断',
          next_steps: ['本目标后续动作B'],
        }),
      }),
    )
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const board = wrapper.find('[data-testid="research-strategy"]')
    expect(board.text()).toContain('本目标研究战略')
    expect(board.text()).toContain('目标评估与思路 · 测试目标')
    expect(wrapper.find('[data-testid="strategy-summary"]').text()).toBe('本目标专属摘要')
    const diag = wrapper.find('[data-testid="strategy-diagnosis"]')
    expect(diag.text()).toContain('诊断')
    expect(diag.text()).toContain('本目标专属诊断')
    expect(diag.text()).not.toContain('项目诊断')
    const next = wrapper.find('[data-testid="strategy-next-steps"]')
    expect(next.text()).toContain('后续动作：本目标后续动作B')
    expect(next.text()).not.toContain('项目后续动作')
    wrapper.unmount()
  })

  it('当前目标处于停滞状态时显示醒目提示', async () => {
    mockApi(overview({ stagnation: { '4': { streak: 5, threshold: 3, stagnant: true } } }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    const tip = wrapper.find('[data-testid="strategy-stagnant"]')
    expect(tip.exists()).toBe(true)
    expect(tip.text()).toContain('已连续 5 次实验未刷新最佳')
    wrapper.unmount()

    mockApi(overview({ stagnation: { '4': { streak: 1, threshold: 3, stagnant: false } } }))
    const normal = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(normal.find('[data-testid="strategy-stagnant"]').exists()).toBe(false)
    normal.unmount()
  })
})