import { flushPromises, mount } from '@vue/test-utils'
import { openCoordinatorWindow } from './coordinatorWindow'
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
    metric_names: ['准确率 %'], labels: [], target: [90], desc: '', state: '研究中',
    n: 2, slots: null, tests: [['测试集A', '/data/a', '', '']], dataset: { ver: 1, rows: [] },
    dataset_version: 1, best: [80], top: 1, top_exp_id: null, serial: 1, guide: '',
    held: [], from_goal_id: null, brief: '', version: 1, config_version: 1, config_version_id: 1,
    owner_name: '测试用户', mine: false, share: false, live_count: 0, hist_count: 12, refresh_count: 4,
    max_concurrency: 2, device_usage: [{ device: 'GPU-1', running: 1, slots: 2 }],
    live: [], trend: [], log: ['按方向 A 派发实验 #12'], can_revise: false, prompt_snapshot: '',
    metric_defs: [], conditions: [], base_metrics: [null],
    ...overrides,
  }
}

function eventsFixture() {
  return [
    { id: 1, created_at: '2026-12-24 03:59:11', serial: null, text: '目标状态 研究中，并发 1，冻结 []' },
    { id: 2, created_at: '2026-12-24 03:59:11', serial: 9, text: '· 实验 #9 派发给 Agent 1 · CPU' },
    { id: 3, created_at: '2026-12-24 03:59:13', serial: 9, text: '#9 实验回报：远端训练已启动' },
    { id: 4, created_at: '2026-12-24 04:00:08', serial: 9, text: '#9 实验完成 · 未超越（中位）' },
    { id: 5, created_at: '2026-12-24 04:00:09', serial: null, text: '协调者处理失败：派发退避中' },
  ]
}

function mockApi(goal: any) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goal)
    if (url.startsWith('/goals/4/graph')) return Promise.resolve({ goal_id: 4, mode: 'focus', nodes: [], edges: [], node_count: 0, hidden_count: 0, hist_count: 0, live_count: 0, ghost_count: 0 })
    if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [], notices: [], agent_ready: true })
    if (url.startsWith('/goals/4/audit')) return Promise.resolve({ items: [], total: 0, limit: 20, offset: 0 })
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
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

function shown(target: any): boolean {
  // jsdom 的 getComputedStyle 会缓存首次结果，直接读 v-show 写入的行内 display 更可靠
  return (target.element as HTMLElement).style.display !== 'none'
}

describe('目标详情页 P0 信息密度优化', () => {
  it('方向指导默认折叠，摘要一行，正文仍渲染 Markdown', async () => {
    const guide = '# 方向 A\n\n重点优化 **卷积核**，避免修改测试集。' + '补充说明。'.repeat(40)
    mockApi(goalDetail({ guide }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    const box = wrapper.find('[data-testid="goal-guide"]')
    expect(box.exists()).toBe(true)
    expect(box.attributes('open')).toBeUndefined()
    const preview = wrapper.find('[data-testid="goal-guide-preview"]').text()
    expect(preview.length).toBeLessThanOrEqual(81)
    expect(preview).toContain('方向 A')
    expect(preview).not.toContain('#')
    expect(wrapper.find('[data-testid="goal-guide-body"]').html()).toContain('<strong>卷积核</strong>')
    wrapper.unmount()
  })

  it('协调者卡片去掉与概览重复的计数与设备槽位', async () => {
    mockApi(goalDetail({ coordinator_events: eventsFixture() }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    const latest = wrapper.find('[data-testid="coordinator-latest-log"]')
    expect(latest.text()).toContain('按方向 A 派发实验 #12')
    const text = wrapper.text()
    expect(text).not.toContain('完成 12 次')
    expect(text).not.toContain('设备槽位：GPU-1 1/2')
    wrapper.unmount()
  })

  it('事件列表可按类型筛选，并把同一实验的事件折叠成一组', async () => {
    mockApi(goalDetail({ coordinator_events: eventsFixture() }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    // 同一实验连续事件折叠为一组，组内 3 条
    const group = wrapper.find('[data-testid="event-group-9"]')
    expect(group.exists()).toBe(true)
    expect(group.findAll('li').length).toBe(3)
    expect(wrapper.findAll('[data-testid="event-list"] > li').length).toBeLessThan(5)

    // 仅异常：只剩那条失败事件
    await wrapper.find('[data-testid="event-filter-warn"]').trigger('click')
    const items = wrapper.findAll('[data-testid="event-list"] > li')
    expect(items.length).toBe(1)
    expect(items[0].text()).toContain('派发退避中')

    // 实验筛选：组仍在
    await wrapper.find('[data-testid="event-filter-experiment"]').trigger('click')
    expect(wrapper.find('[data-testid="event-group-9"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('战略与事件各自独立成卡片，专家对话改为按钮弹出', async () => {
    mockApi(goalDetail({ coordinator_events: eventsFixture(), guide: '', mine: true }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    const chat = wrapper.find('[data-testid="goal-chat-tab"]')
    const strategy = wrapper.find('[data-testid="goal-strategy-panel"]')
    expect(strategy.exists()).toBe(true)
    expect(strategy.text()).toContain('研究战略')
    expect(strategy.find('[data-testid="btn-research-strategy"]').exists()).toBe(true)
    // 不再挂在协调者对话面板里
    expect(chat.find('[data-testid="goal-strategy-panel"]').exists()).toBe(false)

    const events = wrapper.find('[data-testid="goal-events-panel"]')
    expect(events.exists()).toBe(true)
    expect(events.text()).toContain('协调时间线与活动审计')
    expect(events.find('[data-testid="event-filters"]').exists()).toBe(true)
    expect(chat.find('[data-testid="goal-events-panel"]').exists()).toBe(false)

    // 专家对话入口与战略同卡：按钮在战略卡片内，默认不加载面板
    expect(strategy.find('[data-testid="goal-director-open"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-director-chat"]').exists()).toBe(false)
    expect(wrapper.find('[data-window-id="goal-director"]').exists()).toBe(false)
    await strategy.find('[data-testid="goal-director-open"]').trigger('click')
    const directorWindow = wrapper.find('[data-window-id="goal-director"]')
    expect(directorWindow.exists()).toBe(true)
    expect(directorWindow.text()).toContain('与模型训练专家对话')
    expect(directorWindow.html()).toContain('director-chat-panel')
    wrapper.unmount()
  })

  it('目标详情页展示本目标的后台活动审计，支持状态筛选与详情', async () => {
    const auditCalls: string[] = []
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail({ mine: true }))
      if (url.startsWith('/goals/4/graph')) return Promise.resolve({ goal_id: 4, mode: 'focus', nodes: [], edges: [], node_count: 0, hidden_count: 0, hist_count: 0, live_count: 0, ghost_count: 0 })
      if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [], notices: [], agent_ready: true })
      if (url.startsWith('/goals/4/audit')) {
        auditCalls.push(url)
        return Promise.resolve({
          items: [
            { id: 1, created_at: '2026-12-24 17:00:00', category: 'dispatch', category_label: '派发', action: 'experiment.dispatch', status: 'ok', status_label: '成功', summary: '派发实验 #3', detail: { serial: 3 } },
            { id: 2, created_at: '2026-12-24 17:01:00', category: 'dispatch', category_label: '派发', action: 'experiment.dispatch', status: 'error', status_label: '失败', summary: '派发失败：契约未通过', detail: {} },
          ],
          total: 2,
          limit: 20,
          offset: 0,
        })
      }
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    // 默认时间线视图，审计不预加载
    expect(auditCalls).toHaveLength(0)
    expect(shown(wrapper.find('[data-testid="goal-events-timeline"]'))).toBe(true)
    const panel = wrapper.find('[data-testid="goal-audit-panel"]')
    expect(panel.exists()).toBe(true)
    expect(shown(panel)).toBe(false)

    // 切到运维审计才请求，并展示搜索与表格
    await wrapper.find('[data-testid="goal-events-view-audit"]').trigger('click')
    await flushPromises()
    expect(auditCalls[0]).toContain('/goals/4/audit?limit=20&offset=0')
    expect(shown(panel)).toBe(true)
    expect(shown(wrapper.find('[data-testid="goal-events-timeline"]'))).toBe(false)
    expect(panel.find('[data-testid="goal-audit-search"]').exists()).toBe(true)
    expect(panel.find('[data-testid="goal-audit-table"]').exists()).toBe(true)
    expect(panel.text()).toContain('派发实验 #3')
    expect(panel.text()).toContain('派发失败：契约未通过')

    // 详情可展开
    await panel.find('[data-testid="goal-audit-row-1"] .audit-detail summary').trigger('click')
    expect(panel.find('[data-testid="goal-audit-row-1"] .audit-detail pre').text()).toContain('"serial": 3')

    // 状态筛选
    await panel.find('[data-testid="goal-audit-status-error"]').trigger('click')
    await flushPromises()
    expect(auditCalls[auditCalls.length - 1]).toContain('status=error')
    wrapper.unmount()
  })

  it('实验槽位与时间线单独成卡片，并排在页面最底部', async () => {
    mockApi(goalDetail({ coordinator_events: eventsFixture() }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    const slots = wrapper.find('[data-testid="goal-slots-panel"]')
    expect(slots.exists()).toBe(true)
    // 不再出现在概览指标之后 / 对话面板内部
    expect(wrapper.find('[data-testid="goal-chat-tab"]').find('[data-testid="goal-slots-panel"]').exists()).toBe(false)

    const html = wrapper.html()
    const slotsAt = html.indexOf('goal-slots-panel')
    expect(html.indexOf('goal-events-panel')).toBeLessThan(slotsAt)
    expect(html.indexOf('goal-strategy-panel')).toBeLessThan(slotsAt)
    wrapper.unmount()
  })

  it('页内导航可跳转到对应区块', async () => {
    mockApi(goalDetail())
    const wrapper = mount(ResearchView, { global: { stubs }, attachTo: document.body })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    const nav = wrapper.find('[data-testid="goal-nav"]')
    expect(nav.exists()).toBe(true)
    expect(nav.findAll('button').length).toBeGreaterThanOrEqual(4)
    await wrapper.find('[data-testid="goal-nav-goal-overview"]').trigger('click')
    expect((Element.prototype as any).scrollIntoView).toHaveBeenCalled()
    wrapper.unmount()
  })
})

describe('协调记录并入事件时间线', () => {
  it('目标日志作为「协调动作」出现在事件列表，通知前缀被去掉，且不再有独立的协调记录标签页', async () => {
    mockApi(goalDetail({
      coordinator_events: [
        { id: 1, created_at: '2026-12-25 10:00:00', serial: null, text: '通知协调者 · 排队中 · 实验 #12 运行中' },
      ],
      log: ['目标派发失败 #12：请求超时', '已冻结槽位 2'],
    }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    // 旧的「协调记录」标签页已移除
    expect(wrapper.text()).not.toContain('协调记录')
    // 两条日志都进入事件列表，且不需要时间
    const list = wrapper.find('[data-testid="event-list"]')
    expect(list.exists()).toBe(true)
    expect(list.text()).toContain('目标派发失败 #12：请求超时')
    expect(list.text()).toContain('已冻结槽位 2')
    expect(list.text()).toContain('实验 #12 运行中')
    // 通知前缀不再显示
    expect(list.text()).not.toContain('通知协调者 ·')

    // 「协调动作」筛选只保留日志条目
    await wrapper.find('[data-testid="event-filter-log"]').trigger('click')
    const filtered = wrapper.find('[data-testid="event-list"]').text()
    expect(filtered).toContain('目标派发失败 #12：请求超时')
    expect(filtered).not.toContain('实验 #12 运行中')
    wrapper.unmount()
  })
})

describe('时间线与运维审计双视图', () => {
  function mockMerged(mine: boolean, auditCalls: string[]) {
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail({ mine }))
      if (url.startsWith('/goals/4/graph')) return Promise.resolve({ goal_id: 4, mode: 'focus', nodes: [], edges: [], node_count: 0, hidden_count: 0, hist_count: 0, live_count: 0, ghost_count: 0 })
      if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [], notices: [], agent_ready: true })
      if (url.startsWith('/goals/4/audit')) {
        auditCalls.push(url)
        return Promise.resolve({
          items: [{ id: 1, created_at: '2026-12-25 10:00:00', category: 'dispatch', category_label: '派发', action: 'experiment.dispatch', status: 'ok', status_label: '成功', summary: '派发实验 #3', detail: {} }],
          total: 25,
          limit: 20,
          offset: 0,
        })
      }
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })
  }

  it('默认显示时间线，切到运维审计才加载，切回后隐藏且不重复请求', async () => {
    const auditCalls: string[] = []
    mockMerged(true, auditCalls)
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    expect(wrapper.find('[data-testid="goal-events-view-timeline"]').attributes('aria-selected')).toBe('true')
    expect(shown(wrapper.find('[data-testid="goal-events-timeline"]'))).toBe(true)
    expect(shown(wrapper.find('[data-testid="goal-audit-panel"]'))).toBe(false)
    expect(auditCalls).toHaveLength(0)

    await wrapper.find('[data-testid="goal-events-view-audit"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-events-view-audit"]').attributes('aria-selected')).toBe('true')
    expect(shown(wrapper.find('[data-testid="goal-audit-panel"]'))).toBe(true)
    expect(shown(wrapper.find('[data-testid="goal-events-timeline"]'))).toBe(false)
    expect(auditCalls).toHaveLength(1)
    expect(wrapper.find('[data-testid="goal-audit-next"]').exists()).toBe(true)

    await wrapper.find('[data-testid="goal-events-view-timeline"]').trigger('click')
    expect(shown(wrapper.find('[data-testid="goal-events-timeline"]'))).toBe(true)
    expect(shown(wrapper.find('[data-testid="goal-audit-panel"]'))).toBe(false)
    expect(auditCalls).toHaveLength(1)

    await wrapper.find('[data-testid="goal-events-view-audit"]').trigger('click')
    await flushPromises()
    expect(auditCalls).toHaveLength(1)
    wrapper.unmount()
  })

  it('非本人目标不显示运维审计视图，也不请求审计接口', async () => {
    const auditCalls: string[] = []
    mockMerged(false, auditCalls)
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    expect(shown(wrapper.find('[data-testid="goal-events-timeline"]'))).toBe(true)
    expect(wrapper.find('[data-testid="goal-events-view-audit"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-audit-panel"]').exists()).toBe(false)

    await wrapper.find('[data-testid="goal-nav-goal-audit"]').trigger('click')
    expect(shown(wrapper.find('[data-testid="goal-events-timeline"]'))).toBe(true)
    expect(auditCalls).toHaveLength(0)
    wrapper.unmount()
  })

  it('页内导航「审计」切到运维审计视图，「事件」切回时间线', async () => {
    const auditCalls: string[] = []
    mockMerged(true, auditCalls)
    const wrapper = mount(ResearchView, { global: { stubs }, attachTo: document.body })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    await wrapper.find('[data-testid="goal-nav-goal-audit"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-events-view-audit"]').attributes('aria-selected')).toBe('true')
    expect(shown(wrapper.find('[data-testid="goal-audit-panel"]'))).toBe(true)
    expect(auditCalls).toHaveLength(1)
    expect((Element.prototype as any).scrollIntoView).toHaveBeenCalled()

    await wrapper.find('[data-testid="goal-nav-goal-events"]').trigger('click')
    expect(wrapper.find('[data-testid="goal-events-view-timeline"]').attributes('aria-selected')).toBe('true')
    expect(shown(wrapper.find('[data-testid="goal-events-timeline"]'))).toBe(true)
    expect(shown(wrapper.find('[data-testid="goal-audit-panel"]'))).toBe(false)
    wrapper.unmount()
  })
})
