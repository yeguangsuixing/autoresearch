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
  getGoalHypotheses: vi.fn(),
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

import { api, concludeGoalHypothesis, getGoalHypotheses } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
import ResearchView from '../src/views/ResearchView.vue'

/** 报告抽屉桩：把 modelValue / experimentId 暴露为属性，便于断言「打开了哪份报告」 */
const ReportDrawerStub = defineComponent({
  name: 'ReportDrawer',
  props: { modelValue: Boolean, experimentId: { type: Number, default: null }, metricDefs: { type: Array, default: () => [] } },
  emits: ['open-review', 'redispatch'],
  setup(props) {
    return () =>
      h('div', {
        'data-testid': 'report-drawer-stub',
        'data-open': props.modelValue ? '1' : '0',
        'data-exp': props.experimentId == null ? '' : String(props.experimentId),
      })
  },
})

/** el-dialog 桩：modelValue=true 时渲染标题与默认插槽，并按 data-testid 透传测试 id */
const stubs = {
  GraphView: true,
  ReportDrawer: ReportDrawerStub,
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
    setup(props, { slots, attrs }) {
      return () =>
        props.modelValue
          ? h('div', { class: 'dialog-stub', 'data-testid': (attrs as any)['data-testid'] }, [
              h('h3', props.title || ''),
              slots.default?.(),
            ])
          : null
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
    owner_name: '测试用户', mine: true, share: false, live_count: 0, hist_count: 12, refresh_count: 4,
    max_concurrency: 2, device_usage: [{ device: 'GPU-1', running: 1, slots: 2 }],
    live: [], trend: [], log: [], can_revise: false, prompt_snapshot: '',
    metric_defs: [
      { key: 'acc', label: '准确率', format: 'percent', decimals: 1, direction: 'ge' },
      { key: 'wer', label: '错误率', format: 'percent', decimals: 2, direction: 'le' },
    ],
    conditions: [], base_metrics: [null],
    ...overrides,
  }
}

function graphData(gid = 4, nodes: any[] = [], live: any[] = []): any {
  return { goal_id: gid, mode: 'focus', nodes, edges: [], node_count: nodes.length, hidden_count: 0, hist_count: 0, live_count: live.length, ghost_count: 0 }
}

function hypo(overrides: Record<string, any> = {}): any {
  return {
    id: 1, code: 'H1', statement: '数据增强能提升准确率', rationale: '先验经验',
    predicted: null, status: 'open', conclusion: '', concluded_by: '', concluded_at: '',
    experiments: [], created_at: '2026-12-20 10:00:00', updated_at: '2026-12-20 10:00:00',
    ...overrides,
  }
}

function countsFixture(hyps: any[]): any {
  const c: any = { total: hyps.length, open: 0, testing: 0, supported: 0, refuted: 0, inconclusive: 0, dropped: 0 }
  for (const x of hyps) c[x.status] = (c[x.status] || 0) + 1
  return c
}

function mockGoalApi(goal: any, gid = 4, graph: any = graphData(gid)) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === `/goals/${gid}`) return Promise.resolve(goal)
    if (url.startsWith(`/goals/${gid}/graph`)) return Promise.resolve(graph)
    if (url.startsWith(`/goals/${gid}/coordinator/messages`)) return Promise.resolve({ messages: [], notices: [], agent_ready: true })
    if (url.startsWith(`/goals/${gid}/audit`)) return Promise.resolve({ items: [], total: 0, limit: 20, offset: 0 })
    if (url.startsWith(`/goals/${gid}/coordinator/todos`)) return Promise.resolve({ todos: [], pending_count: 0, done_count: 0 })
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    if (url === '/me') return Promise.resolve({ id: 1, username: 'tester', role: 'user' })
    return Promise.reject(new Error('unexpected ' + url))
  })
}

function mockHypotheses(hyps: any[], counts?: any) {
  vi.mocked(getGoalHypotheses).mockResolvedValue({ hypotheses: hyps, counts: counts ?? countsFixture(hyps) } as any)
}

async function mountView() {
  const wrapper = mount(ResearchView, { global: { stubs } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  ;(Element.prototype as any).scrollIntoView = vi.fn()
  // clearAllMocks 会清掉实现，这里重设默认实现
  vi.mocked(getGoalHypotheses).mockResolvedValue({ hypotheses: [], counts: countsFixture([]) } as any)
  vi.mocked(concludeGoalHypothesis).mockReset()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('目标详情页：研究假设账本卡片', () => {
  it('有假设时渲染条目：code、状态徽标文案、预测文案与实验关联 chips', async () => {
    const h = hypo({
      id: 2, code: 'H2', statement: '学习率预热可降低错误率', status: 'testing',
      predicted: { metric: 'wer', op: 'le', target: 5, test_set: '测试集A' },
      experiments: [
        { serial: 27, relation: 'tests' },
        { serial: 20, relation: 'control' },
        { serial: 22, relation: 'ablation' },
      ],
    })
    mockGoalApi(goalDetail())
    mockHypotheses([h])
    const wrapper = await mountView()

    // 卡片紧邻协调者计划面板之后
    const card = wrapper.find('[data-testid="goal-hypotheses-card"]')
    expect(card.exists()).toBe(true)
    const plan = wrapper.find('[data-testid="goal-plan-card"]')
    expect((plan.element as HTMLElement).nextElementSibling).toBe(card.element)
    expect(card.text()).toContain('◈ 假设账本')

    const item = wrapper.find('[data-testid="goal-hypothesis-item-2"]')
    expect(item.exists()).toBe(true)
    expect(item.find('[data-testid="goal-hypothesis-code-2"]').text()).toBe('H2')
    const badge = wrapper.find('[data-testid="goal-hypothesis-status-2"]')
    expect(badge.text()).toBe('验证中')
    expect(badge.classes()).toContain('hypo-badge')
    expect(badge.classes()).toContain('hypo-badge-blue')
    expect(item.text()).toContain('学习率预热可降低错误率')
    expect(wrapper.find('[data-testid="goal-hypothesis-predicted-2"]').text()).toBe('预测：错误率 ≤ 5.00% @测试集A')

    const chips = item.findAll('.goal-hypo-exp-chip')
    expect(chips.map((c) => c.text())).toEqual(['EXP-27 ×tests', 'EXP-20 ×control', 'EXP-22 ×ablation'])
    wrapper.unmount()
  })

  it('状态徽标文案与配色：待验证/验证中/已证实/已证伪/暂不确定/已放弃', async () => {
    const hyps = [
      hypo({ id: 1, code: 'H1', statement: 's1', status: 'open' }),
      hypo({ id: 2, code: 'H2', statement: 's2', status: 'testing' }),
      hypo({ id: 3, code: 'H3', statement: 's3', status: 'supported', conclusion: '证据充分', concluded_at: '2026-12-22 08:00:00' }),
      hypo({ id: 4, code: 'H4', statement: 's4', status: 'refuted', conclusion: '实验反驳', concluded_at: '2026-12-21 08:00:00' }),
      hypo({ id: 5, code: 'H5', statement: 's5', status: 'inconclusive', conclusion: '证据不足', concluded_at: '2026-12-20 08:00:00' }),
      hypo({ id: 6, code: 'H6', statement: 's6', status: 'dropped', conclusion: '方向放弃', concluded_at: '2026-12-19 08:00:00' }),
    ]
    mockGoalApi(goalDetail({ mine: false }))
    mockHypotheses(hyps)
    const wrapper = await mountView()
    // 4 条已结论默认只显示最近 3 条，先展开才能看到全部状态徽标
    await wrapper.find('[data-testid="goal-hypotheses-toggle"]').trigger('click')

    const expectBadge = (id: number, label: string, cls: string) => {
      const b = wrapper.find(`[data-testid="goal-hypothesis-status-${id}"]`)
      expect(b.text()).toBe(label)
      expect(b.classes()).toContain(cls)
    }
    expectBadge(1, '待验证', 'hypo-badge-muted')
    expectBadge(2, '验证中', 'hypo-badge-blue')
    expectBadge(3, '已证实', 'hypo-badge-ok')
    expectBadge(4, '已证伪', 'hypo-badge-fail')
    expectBadge(5, '暂不确定', 'hypo-badge-warn')
    expectBadge(6, '已放弃', 'hypo-badge-dropped')

    // 结论与时间
    expect(wrapper.find('[data-testid="goal-hypothesis-conclusion-3"]').text()).toContain('结论：证据充分')
    expect(wrapper.find('[data-testid="goal-hypothesis-conclusion-3"]').text()).toContain('2026-12-22')
    wrapper.unmount()
  })

  it('counts 文案：只显示非零项 + 总数', async () => {
    const hyps = [
      hypo({ id: 1, code: 'H1', statement: 'a', status: 'testing' }),
      hypo({ id: 2, code: 'H2', statement: 'b', status: 'supported', conclusion: 'ok' }),
      hypo({ id: 3, code: 'H3', statement: 'c', status: 'refuted', conclusion: 'no' }),
    ]
    mockGoalApi(goalDetail())
    mockHypotheses(hyps, { total: 3, open: 0, testing: 1, supported: 1, refuted: 1, inconclusive: 0, dropped: 0 })
    const wrapper = await mountView()

    const counts = wrapper.find('[data-testid="goal-hypotheses-counts"]')
    expect(counts.text()).toBe('验证中 1 · 已证实 1 · 已证伪 1 · 共 3 条')
    expect(counts.text()).not.toContain('待验证')
    expect(counts.text()).not.toContain('已放弃')
    wrapper.unmount()
  })

  it('空账本显示「尚无假设」', async () => {
    mockGoalApi(goalDetail())
    mockHypotheses([])
    const wrapper = await mountView()

    expect(wrapper.find('[data-testid="goal-hypotheses-counts"]').text()).toBe('尚无假设')
    expect(wrapper.find('[data-testid="goal-hypotheses-empty"]').text()).toBe('尚无假设')
    expect(wrapper.findAll('[data-testid^="goal-hypothesis-item-"]').length).toBe(0)
    expect(wrapper.find('[data-testid="goal-hypotheses-toggle"]').exists()).toBe(false)
    // 并行拉取：以当前目标 id 调用了 getGoalHypotheses
    expect(getGoalHypotheses).toHaveBeenCalledWith(4)
    wrapper.unmount()
  })

  it('已结论假设默认只显示最近 3 条，点「展开全部」后显示全部', async () => {
    const hyps = [
      hypo({ id: 1, code: 'H1', statement: '待验证的假设', status: 'open' }),
      hypo({ id: 2, code: 'H2', statement: '验证中的假设', status: 'testing' }),
      hypo({ id: 3, code: 'H3', statement: '结论-最新', status: 'supported', conclusion: 'c3', concluded_at: '2026-12-23 10:00:00' }),
      hypo({ id: 4, code: 'H4', statement: '结论-次新', status: 'refuted', conclusion: 'c4', concluded_at: '2026-12-22 10:00:00' }),
      hypo({ id: 5, code: 'H5', statement: '结论-第三', status: 'inconclusive', conclusion: 'c5', concluded_at: '2026-12-21 10:00:00' }),
      hypo({ id: 6, code: 'H6', statement: '结论-最早', status: 'dropped', conclusion: 'c6', concluded_at: '2026-12-20 10:00:00' }),
    ]
    mockGoalApi(goalDetail())
    mockHypotheses(hyps)
    const wrapper = await mountView()

    // open/testing 全部显示，已结论只显示最近 3 条
    for (const id of [1, 2, 3, 4, 5]) expect(wrapper.find(`[data-testid="goal-hypothesis-item-${id}"]`).exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-hypothesis-item-6"]').exists()).toBe(false)

    const toggle = wrapper.find('[data-testid="goal-hypotheses-toggle"]')
    expect(toggle.exists()).toBe(true)
    expect(toggle.text()).toBe('展开全部（4 条已结论）')
    await toggle.trigger('click')

    expect(wrapper.find('[data-testid="goal-hypothesis-item-6"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid^="goal-hypothesis-item-"]').length).toBe(6)
    wrapper.unmount()
  })

  it('点击实验 chip 打开对应实验报告（按 serial 映射到实验 id）', async () => {
    const h = hypo({
      id: 2, code: 'H2', statement: 's', status: 'testing',
      experiments: [{ serial: 27, relation: 'tests' }, { serial: 20, relation: 'control' }],
    })
    const graph = graphData(4, [
      { key: 'exp-27', type: 'exp', serial: 27, exp_id: 1027, label: 'EXP-27', title: 't', kind_name: 'k', status: 'same', status_text: '完成', primary_value: '' },
    ])
    mockGoalApi(goalDetail({ live: [{ id: 1020, serial: 20, slot: 1, kind_name: '对照', mode: 'sim', stage: '训练', progress: 10 }] as any }), 4, graph)
    mockHypotheses([h])
    const wrapper = await mountView()

    // 图谱节点中的 EXP-27（serial → exp_id）
    await wrapper.find('[data-testid="goal-hypothesis-exp-2-27-tests"]').trigger('click')
    await flushPromises()
    const drawer = wrapper.find('[data-testid="report-drawer-stub"]')
    expect(drawer.exists()).toBe(true)
    expect(drawer.attributes('data-open')).toBe('1')
    expect(drawer.attributes('data-exp')).toBe('1027')

    // 运行中实验（goal.live 中的 EXP-20，直接是实验 id）
    await wrapper.find('[data-testid="goal-hypothesis-exp-2-20-control"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="report-drawer-stub"]').attributes('data-exp')).toBe('1020')
    wrapper.unmount()
  })

  it('owner 可见裁断按钮，非 owner（mine:false）不可见；已结论假设不提供裁断', async () => {
    const hyps = [
      hypo({ id: 1, code: 'H1', statement: 'open', status: 'open' }),
      hypo({ id: 2, code: 'H2', statement: 'testing', status: 'testing' }),
      hypo({ id: 3, code: 'H3', statement: 'supported', status: 'supported', conclusion: 'done' }),
    ]

    mockGoalApi(goalDetail({ mine: false }))
    mockHypotheses(hyps)
    let wrapper = await mountView()
    expect(wrapper.find('[data-testid="goal-hypothesis-conclude-1"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-hypothesis-conclude-2"]').exists()).toBe(false)
    wrapper.unmount()

    mockGoalApi(goalDetail({ mine: true }))
    mockHypotheses(hyps)
    wrapper = await mountView()
    const btn = wrapper.find('[data-testid="goal-hypothesis-conclude-1"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toBe('裁断')
    expect(btn.attributes('aria-label')).toContain('H1')
    expect(wrapper.find('[data-testid="goal-hypothesis-conclude-2"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-hypothesis-conclude-3"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('裁断弹窗：校验 → 选择状态并填结论 → 保存调用 API 并更新条目、counts，关闭弹窗', async () => {
    const hyps = [
      hypo({ id: 2, code: 'H2', statement: '学习率预热可降低错误率', status: 'testing' }),
      hypo({ id: 1, code: 'H1', statement: '别的假设', status: 'open' }),
    ]
    mockGoalApi(goalDetail({ mine: true }))
    mockHypotheses(hyps)
    const updated = hypo({
      id: 2, code: 'H2', statement: '学习率预热可降低错误率', status: 'supported',
      conclusion: 'EXP-27 在测试集A 达标', concluded_by: 'tester', concluded_at: '2026-12-26 03:00:00',
    })
    vi.mocked(concludeGoalHypothesis).mockResolvedValue(updated as any)
    const wrapper = await mountView()

    await wrapper.find('[data-testid="goal-hypothesis-conclude-2"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="hypothesis-conclude-dialog"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.text()).toContain('裁断假设 H2')
    expect(dialog.text()).toContain('学习率预热可降低错误率')

    const save = () => wrapper.find('[data-testid="hypothesis-conclude-save"]')
    // 未选状态且无结论 → 禁用
    expect(save().attributes('disabled')).toBeDefined()
    // 只填结论不选状态 → 仍禁用
    await wrapper.find('[data-testid="hypothesis-conclude-input"]').setValue('证据')
    expect(save().attributes('disabled')).toBeDefined()
    // 选状态但结论为空 → 禁用
    await wrapper.find('[data-testid="hypothesis-conclude-input"]').setValue('   ')
    await wrapper.find('input[data-testid="hypothesis-conclude-status-supported"]').setValue(true)
    await flushPromises()
    expect(save().attributes('disabled')).toBeDefined()

    await wrapper.find('[data-testid="hypothesis-conclude-input"]').setValue('  EXP-27 在测试集A 达标  ')
    expect(wrapper.find('[data-testid="hypothesis-conclude-count"]').text()).toBe('15/500')
    expect(save().attributes('disabled')).toBeUndefined()
    await save().trigger('click')
    await flushPromises()

    expect(concludeGoalHypothesis).toHaveBeenCalledWith(4, 2, { status: 'supported', conclusion: 'EXP-27 在测试集A 达标' })
    // 弹窗关闭
    expect(wrapper.find('[data-testid="hypothesis-conclude-dialog"]').exists()).toBe(false)
    expect(vi.mocked(ElMessage.success)).toHaveBeenCalledWith('已记录假设裁断')
    // 条目状态与结论用返回 DTO 更新
    expect(wrapper.find('[data-testid="goal-hypothesis-status-2"]').text()).toBe('已证实')
    expect(wrapper.find('[data-testid="goal-hypothesis-status-2"]').classes()).toContain('hypo-badge-ok')
    expect(wrapper.find('[data-testid="goal-hypothesis-conclusion-2"]').text()).toContain('EXP-27 在测试集A 达标')
    // 裁断后不再是 open/testing，按钮消失
    expect(wrapper.find('[data-testid="goal-hypothesis-conclude-2"]').exists()).toBe(false)
    // counts 按更新后的列表重算
    expect(wrapper.find('[data-testid="goal-hypotheses-counts"]').text()).toBe('已证实 1 · 待验证 1 · 共 2 条')
    wrapper.unmount()
  })

  it('裁断失败：弹窗内显示错误且不关闭，条目状态不变', async () => {
    const hyps = [hypo({ id: 2, code: 'H2', statement: '语句', status: 'testing' })]
    mockGoalApi(goalDetail({ mine: true }))
    mockHypotheses(hyps)
    vi.mocked(concludeGoalHypothesis).mockRejectedValue(new Error('只有目标属主可以裁断'))
    const wrapper = await mountView()

    await wrapper.find('[data-testid="goal-hypothesis-conclude-2"]').trigger('click')
    await flushPromises()
    await wrapper.find('input[data-testid="hypothesis-conclude-status-refuted"]').setValue(true)
    await flushPromises()
    await wrapper.find('[data-testid="hypothesis-conclude-input"]').setValue('没有证据')
    await wrapper.find('[data-testid="hypothesis-conclude-save"]').trigger('click')
    await flushPromises()

    expect(concludeGoalHypothesis).toHaveBeenCalledWith(4, 2, { status: 'refuted', conclusion: '没有证据' })
    const dialog = wrapper.find('[data-testid="hypothesis-conclude-dialog"]')
    expect(dialog.exists()).toBe(true)
    expect(wrapper.find('[data-testid="hypothesis-conclude-error"]').text()).toContain('只有目标属主可以裁断')
    expect(wrapper.find('[data-testid="goal-hypothesis-status-2"]').text()).toBe('验证中')
    expect(vi.mocked(ElMessage.success)).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('账本加载失败不阻断目标详情，卡片内显示重试；点击重试成功后恢复', async () => {
    mockGoalApi(goalDetail())
    vi.mocked(getGoalHypotheses)
      .mockRejectedValueOnce(new Error('500 服务器错误'))
      .mockResolvedValueOnce({ hypotheses: [hypo({ id: 1, code: 'H1', statement: '恢复后的假设', status: 'open' })], counts: countsFixture([{ status: 'open' }]) } as any)
    const wrapper = await mountView()

    // 目标详情正常渲染
    expect(wrapper.find('[data-testid="goal-title"]').text()).toContain('测试目标')
    expect(wrapper.find('[data-testid="goal-error"]').exists()).toBe(false)
    const retry = wrapper.find('[data-testid="goal-hypotheses-retry"]')
    expect(retry.exists()).toBe(true)
    expect(retry.text()).toBe('假设账本加载失败 · 重试')

    await retry.trigger('click')
    await flushPromises()
    expect(getGoalHypotheses).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="goal-hypotheses-retry"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-hypothesis-item-1"]').text()).toContain('恢复后的假设')
    wrapper.unmount()
  })

  it('切换目标后清空旧目标的假设（包括迟到的旧响应），只显示新目标的账本', async () => {
    const oldDeferred = (() => {
      let resolve!: (v: any) => void
      const promise = new Promise((r) => (resolve = r))
      return { promise, resolve }
    })()
    const oldHyp = hypo({ id: 11, code: 'H11', statement: '旧目标的假设', status: 'open' })
    const newHyp = hypo({ id: 21, code: 'H21', statement: '新目标的假设', status: 'testing' })
    mockGoalApi(goalDetail({ id: 4 }), 4)
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail({ id: 4 }))
      if (url === '/goals/5') return Promise.resolve(goalDetail({ id: 5, name: '新目标' }))
      if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData(4))
      if (url.startsWith('/goals/5/graph')) return Promise.resolve(graphData(5))
      if (url.endsWith('/coordinator/messages')) return Promise.resolve({ messages: [], notices: [], agent_ready: true })
      if (url.includes('/coordinator/todos')) return Promise.resolve({ todos: [], pending_count: 0, done_count: 0 })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })
    vi.mocked(getGoalHypotheses).mockImplementation((gid: number) => {
      if (gid === 4) {
        // 首次（初始化）先在飞，稍后迟到返回
        if (vi.mocked(getGoalHypotheses).mock.calls.filter(([g]) => g === 4).length === 1) return oldDeferred.promise
        return Promise.resolve({ hypotheses: [oldHyp], counts: countsFixture([oldHyp]) } as any)
      }
      return Promise.resolve({ hypotheses: [newHyp], counts: countsFixture([newHyp]) } as any)
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(getGoalHypotheses).toHaveBeenCalledWith(4)
    // 旧目标账本尚未返回
    expect(wrapper.find('[data-testid="goal-hypothesis-item-11"]').exists()).toBe(false)

    // 切换到目标 5
    route.params.id = '5'
    await flushPromises()
    expect(getGoalHypotheses).toHaveBeenCalledWith(5)
    expect(wrapper.find('[data-testid="goal-title"]').text()).toContain('新目标')
    expect(wrapper.find('[data-testid="goal-hypothesis-item-21"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-hypothesis-item-11"]').exists()).toBe(false)

    // 旧目标的迟到响应不得写入新目标页面
    oldDeferred.resolve({ hypotheses: [oldHyp], counts: countsFixture([oldHyp]) })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-hypothesis-item-11"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-hypotheses-card"]').text()).not.toContain('旧目标的假设')
    expect(wrapper.find('[data-testid="goal-hypothesis-item-21"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('轮询与目标刷新同频刷新假设账本，请求在飞时不重复发起', async () => {
    const first = hypo({ id: 2, code: 'H2', statement: '初始假设', status: 'testing' })
    const second = hypo({ id: 2, code: 'H2', statement: '更新后的假设', status: 'supported', conclusion: '已证实', concluded_at: '2026-12-26 01:00:00' })
    mockGoalApi(goalDetail())
    let calls = 0
    let resolvePending!: (v: any) => void
    vi.mocked(getGoalHypotheses).mockImplementation(() => {
      calls += 1
      if (calls === 1) return Promise.resolve({ hypotheses: [first], counts: countsFixture([first]) } as any)
      if (calls === 2) return new Promise((res) => (resolvePending = res)) as any
      return Promise.resolve({ hypotheses: [second], counts: countsFixture([second]) } as any)
    })
    const wrapper = await mountView()
    expect(calls).toBe(1)
    expect(wrapper.find('[data-testid="goal-hypothesis-statement-2"]').text()).toBe('初始假设')

    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(calls).toBe(2)

    // 在飞期间后续轮询跳过，不堆积请求
    vi.advanceTimersByTime(2200)
    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(calls).toBe(2)

    resolvePending({ hypotheses: [second], counts: countsFixture([second]) })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-hypothesis-statement-2"]').text()).toBe('更新后的假设')
    expect(wrapper.find('[data-testid="goal-hypothesis-status-2"]').text()).toBe('已证实')

    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(calls).toBe(3)
    wrapper.unmount()
  })

  it('空账本后台轮询刷新时不闪烁「加载中…」：只有首次加载显示加载态', async () => {
    mockGoalApi(goalDetail())
    let calls = 0
    let resolveSecond!: (v: any) => void
    vi.mocked(getGoalHypotheses).mockImplementation(() => {
      calls += 1
      if (calls === 1) return Promise.resolve({ hypotheses: [], counts: countsFixture([]) } as any)
      return new Promise((res) => (resolveSecond = res)) as any
    })
    const wrapper = await mountView()
    expect(wrapper.find('[data-testid="goal-hypotheses-empty"]').text()).toBe('尚无假设')

    // 下一次轮询在飞：仍显示「尚无假设」，不切「加载中…」
    vi.advanceTimersByTime(2200)
    await flushPromises()
    expect(calls).toBe(2)
    expect(wrapper.find('[data-testid="goal-hypotheses-empty"]').text()).toBe('尚无假设')
    expect(wrapper.find('[data-testid="goal-hypotheses-empty"]').text()).not.toContain('加载中')

    resolveSecond({ hypotheses: [], counts: countsFixture([]) })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-hypotheses-empty"]').text()).toBe('尚无假设')
    wrapper.unmount()
  })

  it('首次加载未返回前显示「加载中…」，返回空账本后切到「尚无假设」', async () => {
    mockGoalApi(goalDetail())
    let resolve!: (v: any) => void
    vi.mocked(getGoalHypotheses).mockImplementation(() => new Promise((res) => (resolve = res)) as any)
    const wrapper = await mountView()
    expect(wrapper.find('[data-testid="goal-hypotheses-empty"]').text()).toBe('加载中…')
    resolve({ hypotheses: [], counts: countsFixture([]) })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-hypotheses-empty"]').text()).toBe('尚无假设')
    wrapper.unmount()
  })

  it('假设账本使用独立卡片样式（.card）', async () => {
    mockGoalApi(goalDetail())
    mockHypotheses([])
    const wrapper = await mountView()
    const card = wrapper.find('[data-testid="goal-hypotheses-card"]')
    expect(card.classes()).toContain('card')
    expect(card.classes()).toContain('goal-hypotheses-panel')
    wrapper.unmount()
  })

  describe('二期：自动判定与证据展示', () => {
    function evidence(overrides: Record<string, any> = {}): any {
      return { repeats: 2, has_control: true, met_count: 1, not_met_count: 0, recommended: 'supported', ...overrides }
    }

    it('条目 verdict + evidence：4 种 recommended 枚举显示对应徽标文案与配色', async () => {
      const hyps = [
        hypo({
          id: 1, code: 'H1', statement: '需补证据', status: 'testing',
          experiments: [{ serial: 11, relation: 'tests', verdict: 'inconclusive' }],
          evidence: evidence({ repeats: 1, has_control: false, met_count: 0, not_met_count: 0, recommended: 'needs_more_data' }),
        }),
        hypo({
          id: 2, code: 'H2', statement: '建议证实', status: 'testing',
          experiments: [{ serial: 12, relation: 'tests', verdict: 'predicted_met' }],
          evidence: evidence({ recommended: 'supported' }),
        }),
        hypo({
          id: 3, code: 'H3', statement: '建议证伪', status: 'testing',
          experiments: [{ serial: 13, relation: 'tests', verdict: 'predicted_not_met' }],
          evidence: evidence({ met_count: 0, not_met_count: 2, recommended: 'refuted' }),
        }),
        hypo({
          id: 4, code: 'H4', statement: '证据不足', status: 'testing',
          experiments: [{ serial: 14, relation: 'tests', verdict: 'inconclusive' }],
          evidence: evidence({ met_count: 1, not_met_count: 1, recommended: 'inconclusive' }),
        }),
      ]
      mockGoalApi(goalDetail())
      mockHypotheses(hyps)
      const wrapper = await mountView()

      const expectVerdict = (id: number, text: string, cls: string) => {
        const el = wrapper.find(`[data-testid="goal-hypothesis-verdict-${id}"]`)
        expect(el.exists()).toBe(true)
        expect(el.text()).toBe(text)
        expect(el.classes()).toContain('hypo-badge')
        expect(el.classes()).toContain(cls)
      }
      expectVerdict(1, '需补证据', 'hypo-badge-warn')
      expectVerdict(2, '建议证实', 'hypo-badge-ok')
      expectVerdict(3, '建议证伪', 'hypo-badge-fail')
      expectVerdict(4, '证据不足', 'hypo-badge-muted')
      // 状态徽标仍在
      expect(wrapper.find('[data-testid="goal-hypothesis-status-2"]').text()).toBe('验证中')
      wrapper.unmount()
    })

    it('证据行文案：验证 N 次 · 有/无对照', async () => {
      const hyps = [
        hypo({ id: 1, code: 'H1', statement: 'a', status: 'testing', evidence: evidence({ repeats: 2, has_control: true }) }),
        hypo({ id: 2, code: 'H2', statement: 'b', status: 'testing', evidence: evidence({ repeats: 1, has_control: false, recommended: 'needs_more_data' }) }),
      ]
      mockGoalApi(goalDetail())
      mockHypotheses(hyps)
      const wrapper = await mountView()

      expect(wrapper.find('[data-testid="goal-hypothesis-evidence-1"]').text()).toBe('验证 2 次 · 有对照')
      expect(wrapper.find('[data-testid="goal-hypothesis-evidence-2"]').text()).toBe('验证 1 次 · 无对照')
      wrapper.unmount()
    })

    it('needs_more_data 时显示橙色补证据提示', async () => {
      const h = hypo({
        id: 1, code: 'H1', statement: 'a', status: 'testing',
        experiments: [{ serial: 11, relation: 'tests', verdict: 'inconclusive' }],
        evidence: evidence({ repeats: 1, has_control: false, recommended: 'needs_more_data' }),
      })
      mockGoalApi(goalDetail())
      mockHypotheses([h])
      const wrapper = await mountView()

      const item = wrapper.find('[data-testid="goal-hypothesis-item-1"]')
      expect(item.text()).toContain('需补证据：再跑同方向重复或补对照组')
      expect(item.find('.goal-hypo-need-more').exists()).toBe(true)
      // 证据行本身保持简洁文案
      expect(wrapper.find('[data-testid="goal-hypothesis-evidence-1"]').text()).toBe('验证 1 次 · 无对照')
      wrapper.unmount()
    })

    it('实验 chip 显示 ✓ 达标 / ✗ 未达 / ? 无法判定 标记，无 verdict 不显示；title 优先 verdict_note', async () => {
      const h = hypo({
        id: 2, code: 'H2', statement: 's', status: 'testing',
        experiments: [
          { serial: 27, relation: 'tests', verdict: 'predicted_met', verdict_note: '实际 92% ≥ 预测 90%' },
          { serial: 20, relation: 'control', verdict: 'predicted_not_met' },
          { serial: 22, relation: 'ablation', verdict: 'inconclusive' },
          { serial: 30, relation: 'tests' },
        ],
        evidence: evidence(),
      })
      mockGoalApi(goalDetail())
      mockHypotheses([h])
      const wrapper = await mountView()

      const met = wrapper.find('[data-testid="goal-hypothesis-exp-verdict-2-27"]')
      expect(met.exists()).toBe(true)
      expect(met.text()).toBe('✓ 达标')
      expect(met.classes()).toContain('exp-verdict-met')

      const notMet = wrapper.find('[data-testid="goal-hypothesis-exp-verdict-2-20"]')
      expect(notMet.text()).toBe('✗ 未达')
      expect(notMet.classes()).toContain('exp-verdict-not-met')

      const inc = wrapper.find('[data-testid="goal-hypothesis-exp-verdict-2-22"]')
      expect(inc.text()).toBe('? 无法判定')
      expect(inc.classes()).toContain('exp-verdict-inconclusive')

      expect(wrapper.find('[data-testid="goal-hypothesis-exp-verdict-2-30"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="goal-hypothesis-exp-2-30-tests"]').text()).toBe('EXP-30 ×tests')
      // title：有 verdict_note 时悬停显示依据；无则回退
      expect(wrapper.find('[data-testid="goal-hypothesis-exp-2-27-tests"]').attributes('title')).toBe('实际 92% ≥ 预测 90%')
      expect(wrapper.find('[data-testid="goal-hypothesis-exp-2-30-tests"]').attributes('title')).toBe('查看 EXP-30 实验报告')
      wrapper.unmount()
    })

    it('旧数据（无 verdict / evidence 字段）不显示二期元素且不崩溃', async () => {
      const h = hypo({
        id: 1, code: 'H1', statement: '旧假设', status: 'testing',
        experiments: [
          { serial: 27, relation: 'tests' },
          { serial: 20, relation: 'control', verdict: null },
        ],
      })
      mockGoalApi(goalDetail())
      mockHypotheses([h])
      const wrapper = await mountView()

      expect(wrapper.find('[data-testid="goal-hypothesis-item-1"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="goal-hypothesis-verdict-1"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="goal-hypothesis-evidence-1"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="goal-hypothesis-evidence-warning-1"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="goal-hypothesis-exp-verdict-1-27"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="goal-hypothesis-exp-verdict-1-20"]').exists()).toBe(false)
      const chips = wrapper.findAll('.goal-hypo-exp-chip')
      expect(chips.map((c) => c.text())).toEqual(['EXP-27 ×tests', 'EXP-20 ×control'])
      expect(chips[0].attributes('title')).toBe('查看 EXP-27 实验报告')
      wrapper.unmount()
    })

    it('已结论（status=supported / refuted）时只显示状态徽标，不显示 recommended 徽标', async () => {
      const hyps = [
        hypo({
          id: 1, code: 'H1', statement: '已证实假设', status: 'supported', conclusion: '充分',
          concluded_at: '2026-12-25 10:00:00',
          experiments: [{ serial: 11, relation: 'tests', verdict: 'predicted_met' }],
          evidence: evidence({ recommended: 'supported', met_count: 2 }),
        }),
        hypo({
          id: 2, code: 'H2', statement: '已证伪假设', status: 'refuted', conclusion: '反驳',
          concluded_at: '2026-12-24 10:00:00',
          experiments: [{ serial: 21, relation: 'tests', verdict: 'predicted_not_met' }],
          evidence: evidence({ recommended: 'refuted', met_count: 0, not_met_count: 2 }),
        }),
      ]
      mockGoalApi(goalDetail())
      mockHypotheses(hyps)
      const wrapper = await mountView()

      expect(wrapper.find('[data-testid="goal-hypothesis-status-1"]').text()).toBe('已证实')
      expect(wrapper.find('[data-testid="goal-hypothesis-status-2"]').text()).toBe('已证伪')
      expect(wrapper.find('[data-testid="goal-hypothesis-verdict-1"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="goal-hypothesis-verdict-2"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="goal-hypothesis-item-1"]').text()).not.toContain('建议证实')
      expect(wrapper.find('[data-testid="goal-hypothesis-item-2"]').text()).not.toContain('建议证伪')
      wrapper.unmount()
    })

    it('裁断弹窗显示自动证据小结（recommended + 次数/对照/达标未达）', async () => {
      const h = hypo({
        id: 2, code: 'H2', statement: '学习率预热可降低错误率', status: 'testing',
        experiments: [{ serial: 27, relation: 'tests', verdict: 'predicted_met' }],
        evidence: evidence({ repeats: 2, has_control: true, met_count: 2, not_met_count: 0, recommended: 'supported' }),
      })
      mockGoalApi(goalDetail({ mine: true }))
      mockHypotheses([h])
      const wrapper = await mountView()

      await wrapper.find('[data-testid="goal-hypothesis-conclude-2"]').trigger('click')
      await flushPromises()
      const block = wrapper.find('[data-testid="hypothesis-conclude-evidence"]')
      expect(block.exists()).toBe(true)
      expect(block.text()).toContain('自动证据')
      expect(block.text()).toContain('建议证实')
      expect(block.text()).toContain('验证 2 次 · 有对照 · 达标 2 / 未达 0')
      // 未选择「已证实/已证伪」时无证据不足提醒
      expect(wrapper.find('[data-testid="hypothesis-conclude-warning"]').exists()).toBe(false)
      wrapper.unmount()
    })

    it('裁断弹窗：needs_more_data 选择已证实时显示黄色提醒但仍可保存', async () => {
      const h = hypo({
        id: 2, code: 'H2', statement: '证据不足的假设', status: 'testing',
        experiments: [{ serial: 27, relation: 'tests', verdict: 'inconclusive' }],
        evidence: evidence({ repeats: 1, has_control: false, met_count: 0, not_met_count: 0, recommended: 'needs_more_data' }),
      })
      mockGoalApi(goalDetail({ mine: true }))
      mockHypotheses([h])
      const updated = hypo({
        id: 2, code: 'H2', statement: '证据不足的假设', status: 'supported',
        conclusion: '人工判定支持', concluded_by: 'tester', concluded_at: '2026-12-26 03:00:00',
        evidence: h.evidence,
      })
      vi.mocked(concludeGoalHypothesis).mockResolvedValue(updated as any)
      const wrapper = await mountView()

      await wrapper.find('[data-testid="goal-hypothesis-conclude-2"]').trigger('click')
      await flushPromises()
      const block = wrapper.find('[data-testid="hypothesis-conclude-evidence"]')
      expect(block.text()).toContain('需补证据')
      expect(block.text()).toContain('验证 1 次 · 无对照 · 达标 0 / 未达 0')

      await wrapper.find('input[data-testid="hypothesis-conclude-status-supported"]').setValue(true)
      await flushPromises()
      const warning = wrapper.find('[data-testid="hypothesis-conclude-warning"]')
      expect(warning.exists()).toBe(true)
      expect(warning.text()).toBe('证据不足（仅 1 个验证实验 / 缺对照），人工裁断将以你的判断为准')

      await wrapper.find('[data-testid="hypothesis-conclude-input"]').setValue('人工综合判断支持')
      const save = wrapper.find('[data-testid="hypothesis-conclude-save"]')
      expect(save.attributes('disabled')).toBeUndefined()
      await save.trigger('click')
      await flushPromises()
      expect(concludeGoalHypothesis).toHaveBeenCalledWith(4, 2, { status: 'supported', conclusion: '人工综合判断支持' })
      expect(wrapper.find('[data-testid="hypothesis-conclude-dialog"]').exists()).toBe(false)
      wrapper.unmount()
    })

    it('裁断弹窗：缺对照（repeats≥2）选择已证伪也显示提醒；切换为暂不确定后提醒消失', async () => {
      const h = hypo({
        id: 2, code: 'H2', statement: '无对照假设', status: 'testing',
        experiments: [{ serial: 27, relation: 'tests', verdict: 'predicted_met' }],
        evidence: evidence({ repeats: 2, has_control: false, recommended: 'supported' }),
      })
      mockGoalApi(goalDetail({ mine: true }))
      mockHypotheses([h])
      const wrapper = await mountView()

      await wrapper.find('[data-testid="goal-hypothesis-conclude-2"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-testid="hypothesis-conclude-warning"]').exists()).toBe(false)

      await wrapper.find('input[data-testid="hypothesis-conclude-status-refuted"]').setValue(true)
      await flushPromises()
      const warning = wrapper.find('[data-testid="hypothesis-conclude-warning"]')
      expect(warning.exists()).toBe(true)
      expect(warning.text()).toContain('证据不足')
      expect(warning.text()).toContain('缺对照')
      expect(warning.text()).toContain('人工裁断将以你的判断为准')

      await wrapper.find('input[data-testid="hypothesis-conclude-status-inconclusive"]').setValue(true)
      await flushPromises()
      expect(wrapper.find('[data-testid="hypothesis-conclude-warning"]').exists()).toBe(false)
      wrapper.unmount()
    })

    it('裁断弹窗：证据充足（repeats≥2 且有对照）选择已证实时不显示提醒', async () => {
      const h = hypo({
        id: 2, code: 'H2', statement: '充分假设', status: 'testing',
        experiments: [{ serial: 27, relation: 'tests', verdict: 'predicted_met' }],
        evidence: evidence({ repeats: 2, has_control: true, recommended: 'supported' }),
      })
      mockGoalApi(goalDetail({ mine: true }))
      mockHypotheses([h])
      const wrapper = await mountView()

      await wrapper.find('[data-testid="goal-hypothesis-conclude-2"]').trigger('click')
      await flushPromises()
      await wrapper.find('input[data-testid="hypothesis-conclude-status-supported"]').setValue(true)
      await wrapper.find('[data-testid="hypothesis-conclude-input"]').setValue('证据充分')
      await flushPromises()
      expect(wrapper.find('[data-testid="hypothesis-conclude-warning"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="hypothesis-conclude-save"]').attributes('disabled')).toBeUndefined()
      wrapper.unmount()
    })

    it('裁断响应带 evidence_warning 时卡片条目显示小号橙色提示', async () => {
      const h = hypo({
        id: 2, code: 'H2', statement: '证据不足的假设', status: 'testing',
        experiments: [{ serial: 27, relation: 'tests', verdict: 'inconclusive' }],
        evidence: evidence({ repeats: 1, has_control: false, recommended: 'needs_more_data' }),
      })
      mockGoalApi(goalDetail({ mine: true }))
      mockHypotheses([h])
      const updated = hypo({
        id: 2, code: 'H2', statement: '证据不足的假设', status: 'supported',
        conclusion: '人工判定支持', concluded_by: 'tester', concluded_at: '2026-12-26 03:00:00',
        evidence: h.evidence,
        evidence_warning: '自动证据不足，人工裁断以你的判断为准',
      })
      vi.mocked(concludeGoalHypothesis).mockResolvedValue(updated as any)
      const wrapper = await mountView()

      await wrapper.find('[data-testid="goal-hypothesis-conclude-2"]').trigger('click')
      await flushPromises()
      await wrapper.find('input[data-testid="hypothesis-conclude-status-supported"]').setValue(true)
      await wrapper.find('[data-testid="hypothesis-conclude-input"]').setValue('人工判定支持')
      await wrapper.find('[data-testid="hypothesis-conclude-save"]').trigger('click')
      await flushPromises()

      const el = wrapper.find('[data-testid="goal-hypothesis-evidence-warning-2"]')
      expect(el.exists()).toBe(true)
      expect(el.text()).toBe('自动证据不足，人工裁断以你的判断为准')
      expect(el.classes()).toContain('goal-hypo-evidence-warning')
      wrapper.unmount()
    })

    it('裁断响应无 evidence_warning 时条目不显示提示且流程正常', async () => {
      const h = hypo({
        id: 2, code: 'H2', statement: '正常假设', status: 'testing',
        experiments: [{ serial: 27, relation: 'tests', verdict: 'predicted_met' }],
        evidence: evidence({ repeats: 2, has_control: true, recommended: 'supported' }),
      })
      mockGoalApi(goalDetail({ mine: true }))
      mockHypotheses([h])
      const updated = hypo({
        id: 2, code: 'H2', statement: '正常假设', status: 'supported',
        conclusion: '证据充分', concluded_by: 'tester', concluded_at: '2026-12-26 03:00:00',
        evidence: h.evidence,
      })
      vi.mocked(concludeGoalHypothesis).mockResolvedValue(updated as any)
      const wrapper = await mountView()

      await wrapper.find('[data-testid="goal-hypothesis-conclude-2"]').trigger('click')
      await flushPromises()
      await wrapper.find('input[data-testid="hypothesis-conclude-status-supported"]').setValue(true)
      await wrapper.find('[data-testid="hypothesis-conclude-input"]').setValue('证据充分')
      await wrapper.find('[data-testid="hypothesis-conclude-save"]').trigger('click')
      await flushPromises()

      expect(wrapper.find('[data-testid="goal-hypothesis-evidence-warning-2"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="goal-hypothesis-status-2"]').text()).toBe('已证实')
      expect(wrapper.find('[data-testid="goal-hypothesis-conclusion-2"]').text()).toContain('证据充分')
      wrapper.unmount()
    })

    it('旧数据（无 evidence）裁断弹窗不显示自动证据小结与提醒，仍可正常保存', async () => {
      const h = hypo({ id: 2, code: 'H2', statement: '旧数据假设', status: 'testing' })
      mockGoalApi(goalDetail({ mine: true }))
      mockHypotheses([h])
      const updated = hypo({
        id: 2, code: 'H2', statement: '旧数据假设', status: 'supported',
        conclusion: '人工结论', concluded_by: 'tester', concluded_at: '2026-12-26 03:00:00',
      })
      vi.mocked(concludeGoalHypothesis).mockResolvedValue(updated as any)
      const wrapper = await mountView()

      await wrapper.find('[data-testid="goal-hypothesis-conclude-2"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-testid="hypothesis-conclude-evidence"]').exists()).toBe(false)
      await wrapper.find('input[data-testid="hypothesis-conclude-status-supported"]').setValue(true)
      await flushPromises()
      expect(wrapper.find('[data-testid="hypothesis-conclude-warning"]').exists()).toBe(false)

      await wrapper.find('[data-testid="hypothesis-conclude-input"]').setValue('人工结论')
      const save = wrapper.find('[data-testid="hypothesis-conclude-save"]')
      expect(save.attributes('disabled')).toBeUndefined()
      await save.trigger('click')
      await flushPromises()
      expect(concludeGoalHypothesis).toHaveBeenCalledWith(4, 2, { status: 'supported', conclusion: '人工结论' })
      expect(wrapper.find('[data-testid="goal-hypothesis-evidence-warning-2"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="goal-hypothesis-status-2"]').text()).toBe('已证实')
      wrapper.unmount()
    })
  })
})
