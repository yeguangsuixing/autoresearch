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

/** 后端 condition_results：满足 / 未满足各一条 */
function conditionResultsFixture() {
  return [
    { id: 'c1', text: '唤醒测试集A 唤醒率 ≥ 95%', metric: 'wake_rate', op: 'ge', value: 95, unit: '%', actual: 96.2, missing: false, satisfied: true, best_serial: 3 },
    { id: 'c2', text: '误唤醒测试集B 误唤醒次数 ≤ 3', metric: 'false_wake_count', op: 'le', value: 3, unit: '次', actual: 5, missing: false, satisfied: false, best_serial: 3 },
  ]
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

describe('目标详情页顶部：目标条件达成概览', () => {
  it('顶部不再渲染各指标最佳值 / 累计实验 / 正在运行 / 刷新最佳的数字组', async () => {
    mockApi(goalDetail({ condition_results: conditionResultsFixture() }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const text = wrapper.text()
    expect(text).not.toContain('累计实验')
    expect(text).not.toContain('正在运行')

    const overview = wrapper.find('#goal-overview')
    expect(overview.exists()).toBe(true)
    // 旧数字组（各指标最佳值 / 累计实验 / 正在运行 / 刷新最佳）在顶部区块内已不存在
    const overviewText = overview.text()
    expect(overviewText).not.toContain('累计实验')
    expect(overviewText).not.toContain('正在运行')
    expect(overviewText).not.toContain('刷新最佳')
    // 旧 .stats 网格（含首格高亮卡片）已整体移除
    expect(overview.classes()).not.toContain('stats')
    expect(overview.find('.stats').exists()).toBe(false)
    expect(wrapper.find('.stats').exists()).toBe(false)
    wrapper.unmount()
  })

  it('有 condition_results 时按条渲染 chip：描述 + 当前最佳 + EXP 序号 + 状态类/图标', async () => {
    mockApi(goalDetail({ condition_results: conditionResultsFixture() }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const chips = wrapper.findAll('[data-testid^="goal-cond-chip-"]')
    expect(chips.length).toBe(2)

    const ok = wrapper.find('[data-testid="goal-cond-chip-0"]')
    expect(ok.exists()).toBe(true)
    expect(ok.text()).toContain('唤醒测试集A 唤醒率 ≥ 95%')
    expect(ok.text()).toContain('当前最佳 96.2%')
    expect(ok.text()).toContain('EXP-3')
    expect(ok.classes()).toContain('cond-chip')
    expect(ok.classes()).toContain('cond-chip-ok')
    expect(ok.find('.cond-state').text()).toBe('✓')
    expect(ok.attributes('title')).toBe('唤醒测试集A 唤醒率 ≥ 95%')

    const fail = wrapper.find('[data-testid="goal-cond-chip-1"]')
    expect(fail.text()).toContain('误唤醒测试集B 误唤醒次数 ≤ 3')
    expect(fail.text()).toContain('当前最佳 5 次')
    expect(fail.classes()).toContain('cond-chip-fail')
    expect(fail.find('.cond-state').text()).toBe('✗')
    expect(fail.find('.cond-state').classes()).toContain('cond-fail')
    wrapper.unmount()
  })

  it('没有 condition_results 时用 conditions + best_test_metrics 本地推导', async () => {
    mockApi(goalDetail({
      conditions: [{ metric: 'wake_rate', metric_label: '唤醒率', tests: ['唤醒测试集A'], op: 'ge', value: 95, unit: '%' }],
      best_test_metrics: { 唤醒测试集A: { wake_rate: 96.2 } },
    }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const chips = wrapper.findAll('[data-testid^="goal-cond-chip-"]')
    expect(chips.length).toBe(1)
    const chip = wrapper.find('[data-testid="goal-cond-chip-0"]')
    expect(chip.text()).toContain('唤醒测试集A 唤醒率 ≥ 95%')
    expect(chip.text()).toContain('当前最佳 96.2%')
    expect(chip.classes()).toContain('cond-chip-ok')
    expect(chip.find('.cond-state').text()).toBe('✓')
    wrapper.unmount()
  })

  it('完全没有条件时渲染空态文案', async () => {
    mockApi(goalDetail())
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    expect(wrapper.findAll('[data-testid^="goal-cond-chip-"]').length).toBe(0)
    const empty = wrapper.find('[data-testid="goal-cond-overview-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toBe('本目标未设置按测试集条件')
    wrapper.unmount()
  })

  it('汇总文案显示已满足条件数与当前最佳实验', async () => {
    mockApi(goalDetail({ condition_results: conditionResultsFixture() }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const summary = wrapper.find('[data-testid="goal-cond-overview-summary"]')
    expect(summary.exists()).toBe(true)
    expect(summary.text()).toContain('已满足 1/2 条件')
    expect(summary.text()).toContain('当前最佳实验 EXP-1')
    wrapper.unmount()
  })

  it('无基线实验时汇总改为「尚无基线实验」', async () => {
    mockApi(goalDetail({ best: [null], condition_results: conditionResultsFixture() }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const summary = wrapper.find('[data-testid="goal-cond-overview-summary"]')
    expect(summary.text()).toContain('尚无基线实验')
    expect(summary.text()).not.toContain('EXP-')
    wrapper.unmount()
  })

  it('顶部副标题不再重复指标情况（最佳方案 / 尚无基线实验），只保留描述、测试集与数据快照', async () => {
    mockApi(goalDetail({ desc: '验证真实训练链路', top: 3, condition_results: conditionResultsFixture() }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const subtitle = wrapper.find('[data-testid="goal-subtitle"]')
    expect(subtitle.exists()).toBe(true)
    const text = subtitle.text()
    expect(text).toContain('验证真实训练链路')
    expect(text).toContain('测试集锁定：测试集A')
    expect(text).toContain('数据快照 D1')
    expect(text).not.toContain('最佳方案')
    expect(text).not.toContain('尚无基线实验')
    expect(text).not.toContain('基线')
    // 概览卡片里仍保留当前最佳实验信息
    expect(wrapper.find('[data-testid="goal-cond-overview-summary"]').text()).toContain('当前最佳实验 EXP-3')
    wrapper.unmount()
  })

  it('goal-live-count 迁移到协调者标题，文本仍为 live_count/n', async () => {
    mockApi(goalDetail({ n: 5, live_count: 0 }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const live = wrapper.find('[data-testid="goal-live-count"]')
    expect(live.exists()).toBe(true)
    expect(live.text()).toBe('0/5')
    // 挂在协调者标题里，而不是顶部概览区块
    expect(wrapper.find('#goal-overview').find('[data-testid="goal-live-count"]').exists()).toBe(false)
    const heading = live.element.closest('h3')
    expect(heading?.textContent || '').toContain('协调者')
    expect(heading?.textContent || '').toContain('并发')
    wrapper.unmount()
  })

  it('goal-hist-count 迁移到报告 tab 标题里', async () => {
    mockApi(goalDetail())
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    await wrapper.find('[data-testid="tab-report"]').trigger('click')
    await flushPromises()

    const hist = wrapper.find('[data-testid="goal-hist-count"]')
    expect(hist.exists()).toBe(true)
    expect(hist.text()).toBe('12')
    const heading = hist.element.closest('h3')
    expect(heading?.textContent || '').toContain('研究中')
    expect(heading?.textContent || '').toContain('份实验总结')
    wrapper.unmount()
  })

  it('顶部区块仍是 #goal-overview 锚点，页内导航可跳转', async () => {
    mockApi(goalDetail({ condition_results: conditionResultsFixture() }))
    const wrapper = mount(ResearchView, { global: { stubs }, attachTo: document.body })
    await flushPromises()

    const block = wrapper.find('[data-testid="goal-cond-overview"]')
    expect(block.exists()).toBe(true)
    expect(block.attributes('id')).toBe('goal-overview')
    expect(block.classes()).toContain('cond-overview')
    expect(block.classes()).toContain('goal-cond-overview')
    expect(wrapper.find('.cond-overview-list').exists()).toBe(true)
    expect(block.text()).toContain('◈ 目标条件达成概览')

    await wrapper.find('[data-testid="goal-nav-goal-overview"]').trigger('click')
    expect((Element.prototype as any).scrollIntoView).toHaveBeenCalled()
    wrapper.unmount()
  })
})
