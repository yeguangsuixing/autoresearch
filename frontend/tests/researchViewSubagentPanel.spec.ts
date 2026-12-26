import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h, reactive } from 'vue'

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
    metric_names: ['准确率 %'], labels: [], target: [90], desc: '', state: '研究中',
    n: 2, slots: null, tests: [['测试集A', '/data/a', '', '']], dataset: { ver: 1, rows: [] },
    dataset_version: 1, best: [80], top: 1, top_exp_id: null, serial: 1, guide: '',
    held: [], from_goal_id: null, brief: '', version: 1, config_version: 1, config_version_id: 1,
    owner_name: '测试用户', mine: true, share: false, live_count: 0, hist_count: 0, refresh_count: 0,
    max_concurrency: 2, device_usage: [{ device: 'GPU-1', running: 0, slots: 2 }],
    live: [], trend: [], log: [], can_revise: false, prompt_snapshot: '',
    metric_defs: [], conditions: [], base_metrics: [null],
    ...overrides,
  }
}

function subagent(overrides: Record<string, any> = {}): any {
  return {
    id: 9, goal_id: 4, title: '调研数据', objective: '检查异常样本', mode: 'background',
    status: 'done', summary: '', error: '', created_at: '2026-12-24 10:00:00',
    started_at: '2026-12-24 10:00:01', finished_at: '2026-12-24 10:05:00',
    updated_at: '2026-12-24 10:05:00', events_count: 3, last_event_at: null,
    ...overrides,
  }
}

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

let goals: Record<string, any> = {}
let listHandlers: Record<string, () => Promise<any>> = {}
let subagentDetails: Record<string, any> = {}
let subagentEvents: Record<string, any> = {}

function subagentListCalls(gid = '4') {
  return vi.mocked(api.get).mock.calls.filter(([url]) => String(url).startsWith(`/goals/${gid}/subagents?limit=`))
}

function resetMocks() {
  goals = { '4': goalDetail() }
  listHandlers = {}
  subagentDetails = {}
  subagentEvents = {}
  vi.mocked(api.get).mockImplementation((url: string) => {
    const listMatch = /^\/goals\/(\d+)\/subagents\?limit=(\d+)$/.exec(url)
    if (listMatch) {
      const gid = listMatch[1]
      if (listHandlers[gid]) return listHandlers[gid]()
      return Promise.resolve({ items: [] })
    }
    const goalMatch = /^\/goals\/(\d+)$/.exec(url)
    if (goalMatch) {
      const gid = goalMatch[1]
      if (goals[gid]) return Promise.resolve(goals[gid])
      return Promise.reject(new Error('goal not found ' + gid))
    }
    if (/^\/goals\/\d+\/graph/.test(url)) {
      const gid = url.split('/')[2]
      return Promise.resolve({ goal_id: Number(gid), mode: 'focus', nodes: [], edges: [], node_count: 0, hidden_count: 0, hist_count: 0, live_count: 0, ghost_count: 0 })
    }
    if (/^\/goals\/\d+\/coordinator\/messages$/.test(url)) return Promise.resolve({ messages: [], notices: [], agent_ready: true })
    if (/^\/goals\/\d+\/audit/.test(url)) return Promise.resolve({ items: [], total: 0, limit: 20, offset: 0 })
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    const detailMatch = /^\/goals\/(\d+)\/subagents\/(\d+)$/.exec(url)
    if (detailMatch) {
      const key = `${detailMatch[1]}:${detailMatch[2]}`
      if (subagentDetails[key]) return Promise.resolve(subagentDetails[key])
      return Promise.reject(new Error('subagent not found ' + key))
    }
    const eventsMatch = /^\/goals\/(\d+)\/subagents\/(\d+)\/events\?after_seq=0$/.exec(url)
    if (eventsMatch) {
      const key = `${eventsMatch[1]}:${eventsMatch[2]}`
      if (subagentEvents[key]) return Promise.resolve(subagentEvents[key])
      return Promise.reject(new Error('subagent events not found ' + key))
    }
    return Promise.reject(new Error('unexpected ' + url))
  })
}

let wrappers: any[] = []

function mountView() {
  const wrapper = mount(ResearchView, { global: { stubs } })
  wrappers.push(wrapper)
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] })
  ;(Element.prototype as any).scrollIntoView = vi.fn()
  resetMocks()
})

afterEach(() => {
  wrappers.forEach((w) => {
    try {
      w.unmount()
    } catch {
      /* already unmounted */
    }
  })
  wrappers = []
  vi.useRealTimers()
})

describe('ResearchView 目标详情页子 Agent 列表面板', () => {
  it('成功加载并按运行中优先排序，展示标题/模式/状态，点击条目打开详情弹窗', async () => {
    listHandlers['4'] = () =>
      Promise.resolve({
        items: [
          subagent({ id: 10, title: '已完成任务', status: 'done', mode: 'wait', created_at: '2026-12-24 10:10:00', updated_at: '2026-12-24 10:10:00' }),
          subagent({ id: 11, title: '', objective: '一个非常非常长的没有标题的子任务目标描述内容需要被截断显示出来看看效果，同时补充更多文字确保长度超过截断阈值', status: 'failed', mode: 'background', created_at: '2026-12-24 09:00:00', updated_at: '2026-12-24 09:00:00' }),
          subagent({ id: 12, title: '运行中的任务', status: 'running', mode: 'background', created_at: '2026-12-24 08:00:00', updated_at: '2026-12-24 08:00:00', events_count: 7 }),
        ],
      })
    subagentDetails['4:12'] = subagent({ id: 12, title: '运行中的任务', status: 'running' })
    subagentEvents['4:12'] = { items: [], status: 'running', summary: '' }

    const wrapper = mountView()
    await flushPromises()

    expect(subagentListCalls('4').length).toBe(1)
    const panel = wrapper.find('[data-testid="goal-subagents-panel"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('子 Agent')
    expect(wrapper.find('[data-testid="goal-subagents-summary"]').text()).toBe('运行中 1 · 最近 3 个')

    const items = wrapper.findAll('[data-testid="goal-subagent-item"]')
    expect(items.length).toBe(3)
    // 运行中排最前，其次终态按更新时间倒序
    expect(items[0].attributes('data-id')).toBe('12')
    expect(items[1].attributes('data-id')).toBe('10')
    expect(items[2].attributes('data-id')).toBe('11')

    expect(items[0].text()).toContain('#12')
    expect(items[0].text()).toContain('运行中的任务')
    expect(items[0].find('[data-testid="goal-subagent-mode"]').text()).toBe('后台')
    expect(items[0].find('[data-testid="goal-subagent-permission"]').text()).toBe('只读')
    expect(items[0].find('[data-testid="goal-subagent-permission"]').classes()).toContain('subagent-perm-readonly')
    expect(items[0].find('[data-testid="goal-subagent-status"]').text()).toBe('运行中')
    expect(items[0].find('[data-testid="goal-subagent-status"]').classes()).toContain('subagent-status-running')
    expect(items[0].find('[data-testid="goal-subagent-events"]').text()).toContain('7 条事件')
    expect(items[0].find('[data-testid="goal-subagent-time"]').text()).toContain('最近 2026-12-24 08:00:00')

    expect(items[1].find('[data-testid="goal-subagent-mode"]').text()).toBe('等待')
    expect(items[1].find('[data-testid="goal-subagent-status"]').text()).toBe('已完成')
    expect(items[1].find('[data-testid="goal-subagent-status"]').classes()).toContain('subagent-status-done')
    // 无标题回退到 objective 截断
    const fallbackTitle = items[2].find('[data-testid="goal-subagent-title"]').text()
    expect(fallbackTitle.startsWith('一个非常非常长的')).toBe(true)
    expect(fallbackTitle.endsWith('…')).toBe(true)
    expect(items[2].find('[data-testid="goal-subagent-status"]').text()).toBe('失败')

    await items[0].find('[data-testid="goal-subagent-open"]').trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/goals/4/subagents/12')
    const dialog = wrapper.find('[data-testid="subagent-dialog"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.text()).toContain('运行中的任务')
  })

  it('加载中显示 loading；空列表显示空状态', async () => {
    const d = deferred<any>()
    listHandlers['4'] = () => d.promise
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-subagents-loading"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-subagents-empty"]').exists()).toBe(false)

    d.resolve({ items: [] })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-subagents-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-subagents-empty"]').text()).toContain('还没有子 Agent')
    expect(wrapper.find('[data-testid="goal-subagents-summary"]').text()).toBe('运行中 0 · 最近 0 个')
  })

  it('加载失败显示错误并可重试成功', async () => {
    let attempt = 0
    listHandlers['4'] = () => {
      attempt += 1
      if (attempt === 1) return Promise.reject(new Error('网络错误'))
      return Promise.resolve({ items: [subagent({ id: 5, title: '重试成功任务', status: 'done' })] })
    }
    const wrapper = mountView()
    await flushPromises()

    const err = wrapper.find('[data-testid="goal-subagents-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('网络错误')
    expect(wrapper.find('[data-testid="goal-subagents-empty"]').exists()).toBe(false)

    await wrapper.find('[data-testid="goal-subagents-reload"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-subagents-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="goal-subagent-item"]').length).toBe(1)
    expect(wrapper.find('[data-testid="goal-subagent-item"]').text()).toContain('重试成功任务')
  })

  it('刷新失败时保留已有列表并显示错误条', async () => {
    let attempt = 0
    listHandlers['4'] = () => {
      attempt += 1
      if (attempt === 1) return Promise.resolve({ items: [subagent({ id: 5, title: '已有任务', status: 'done' })] })
      return Promise.reject(new Error('刷新失败原因'))
    }
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.findAll('[data-testid="goal-subagent-item"]').length).toBe(1)

    await wrapper.find('[data-testid="goal-subagents-refresh"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-subagents-error"]').text()).toContain('刷新失败原因')
    const items = wrapper.findAll('[data-testid="goal-subagent-item"]')
    expect(items.length).toBe(1)
    expect(items[0].text()).toContain('已有任务')
  })

  it('存在运行中子 Agent 时每 5 秒轮询，全部进入终态后停止轮询', async () => {
    let round = 0
    listHandlers['4'] = () => {
      round += 1
      if (round === 1) return Promise.resolve({ items: [subagent({ id: 8, title: '长任务', status: 'running' })] })
      if (round === 2) return Promise.resolve({ items: [subagent({ id: 8, title: '长任务', status: 'interrupted' })] })
      return Promise.resolve({ items: [subagent({ id: 8, title: '长任务', status: 'done' })] })
    }
    const wrapper = mountView()
    await flushPromises()
    expect(subagentListCalls('4').length).toBe(1)
    expect(wrapper.find('[data-testid="goal-subagent-status"]').text()).toBe('运行中')

    // 未到 5 秒不刷新
    await vi.advanceTimersByTimeAsync(4000)
    await flushPromises()
    expect(subagentListCalls('4').length).toBe(1)

    // 到 5 秒刷新为已中断（仍活跃）并继续轮询
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    expect(subagentListCalls('4').length).toBe(2)
    expect(wrapper.find('[data-testid="goal-subagent-status"]').text()).toBe('已中断')

    // 再过一个 5 秒周期变为已完成，之后停止轮询
    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()
    expect(subagentListCalls('4').length).toBe(3)
    expect(wrapper.find('[data-testid="goal-subagent-status"]').text()).toBe('已完成')

    await vi.advanceTimersByTimeAsync(15000)
    await flushPromises()
    expect(subagentListCalls('4').length).toBe(3)
  })

  it('列表无运行项时不设置定时刷新', async () => {
    listHandlers['4'] = () => Promise.resolve({ items: [subagent({ id: 6, title: '已完成任务', status: 'done' })] })
    mountView()
    await flushPromises()
    expect(subagentListCalls('4').length).toBe(1)

    await vi.advanceTimersByTimeAsync(12000)
    await flushPromises()
    expect(subagentListCalls('4').length).toBe(1)
  })

  it('关闭子 Agent 弹窗后刷新一次列表；卸载后清理定时器', async () => {
    let round = 0
    listHandlers['4'] = () => {
      round += 1
      return Promise.resolve({ items: [subagent({ id: 9, title: '轮询任务', status: 'running' })] })
    }
    subagentDetails['4:9'] = subagent({ id: 9, title: '轮询任务', status: 'running' })
    subagentEvents['4:9'] = { items: [], status: 'running', summary: '' }

    const wrapper = mountView()
    await flushPromises()
    expect(subagentListCalls('4').length).toBe(1)

    await wrapper.find('[data-testid="goal-subagent-open"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-dialog"]').exists()).toBe(true)

    const dialog = wrapper.findComponent({ name: 'SubagentDialog' })
    expect(dialog.exists()).toBe(true)
    dialog.vm.$emit('update:modelValue', false)
    await flushPromises()
    expect(subagentListCalls('4').length).toBe(2)

    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(15000)
    await flushPromises()
    expect(subagentListCalls('4').length).toBe(2)
  })

  it('非所有者不显示面板也不请求子 Agent 列表', async () => {
    goals['4'] = goalDetail({ mine: false })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-subagents-panel"]').exists()).toBe(false)
    expect(subagentListCalls('4').length).toBe(0)
  })

  it('切换目标时重新加载新目标列表并清理旧定时器', async () => {
    goals['5'] = goalDetail({ id: 5, name: '目标五' })
    listHandlers['4'] = () => Promise.resolve({ items: [subagent({ id: 8, title: '旧目标运行任务', status: 'running' })] })
    listHandlers['5'] = () => Promise.resolve({ items: [subagent({ id: 20, goal_id: 5, title: '新目标任务', status: 'done' })] })

    const wrapper = mountView()
    await flushPromises()
    expect(subagentListCalls('4').length).toBe(1)
    expect(wrapper.find('[data-testid="goal-subagent-item"]').text()).toContain('旧目标运行任务')

    route.params.id = '5'
    await flushPromises()
    await flushPromises()
    expect(subagentListCalls('5').length).toBe(1)
    const items = wrapper.findAll('[data-testid="goal-subagent-item"]')
    expect(items.length).toBe(1)
    expect(items[0].text()).toContain('新目标任务')

    await vi.advanceTimersByTimeAsync(15000)
    await flushPromises()
    // 旧目标的 5 秒定时器已清理，不再请求旧目标列表
    expect(subagentListCalls('4').length).toBe(1)
    expect(subagentListCalls('5').length).toBe(1)
  })
})
