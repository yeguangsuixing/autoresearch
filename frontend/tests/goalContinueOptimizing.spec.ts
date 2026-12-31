import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'
import { defineComponent, h } from 'vue'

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

import { api } from '../src/api/client'
import ResearchView from '../src/views/ResearchView.vue'
import TargetDialog from '../src/components/TargetDialog.vue'
import { buildRevisePrevious } from '../src/utils/targetRevision'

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
    max_concurrency: 2, device_usage: [], live: [], trend: [], log: [], can_revise: false,
    prompt_snapshot: '', metric_defs: [], conditions: [], base_metrics: [null],
    continue_optimizing: false, target_met: false,
    ...overrides,
  }
}

function mockGet(goal: any) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goal)
    if (url.startsWith('/goals/4/graph')) return Promise.resolve({ goal_id: 4, mode: 'focus', nodes: [], edges: [], node_count: 0, hidden_count: 0, hist_count: 0, live_count: 0, ghost_count: 0 })
    if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [], notices: [], agent_ready: true })
    if (url.startsWith('/goals/4/audit')) return Promise.resolve({ items: [], total: 0, limit: 20, offset: 0 })
    if (url.startsWith('/goals/4/ask-timeout/preview')) return Promise.resolve({ minutes: 10, enabled: true, text: '' })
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

describe('目标详情页「目标持续优化」开关', () => {
  it('非属主不显示持续优化区块', async () => {
    mockGet(goalDetail({ mine: false }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-continue-opt-panel"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('默认关闭，点击切换调用 PUT /goals/{id}/continue-optimizing 并更新开关', async () => {
    mockGet(goalDetail({ continue_optimizing: false }))
    vi.mocked(api.put).mockResolvedValue({ ...goalDetail(), continue_optimizing: true })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const panel = wrapper.find('[data-testid="goal-continue-opt-panel"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('目标持续优化')
    const toggle = panel.find('[data-testid="goal-continue-opt-toggle"]')
    expect(toggle.text()).toBe('已关闭')
    expect(toggle.classes()).not.toContain('on')

    await toggle.trigger('click')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/goals/4/continue-optimizing', { enabled: true })
    expect(toggle.text()).toBe('已开启')
    expect(toggle.classes()).toContain('on')
    wrapper.unmount()
  })

  it('保存失败时回滚状态并显示错误', async () => {
    mockGet(goalDetail({ continue_optimizing: true }))
    vi.mocked(api.put).mockRejectedValue(new Error('网络异常'))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    const toggle = wrapper.find('[data-testid="goal-continue-opt-toggle"]')
    expect(toggle.text()).toBe('已开启')
    await toggle.trigger('click')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/goals/4/continue-optimizing', { enabled: false })
    expect(toggle.text()).toBe('已开启')
    expect(wrapper.find('[data-testid="goal-continue-opt-error"]').text()).toContain('网络异常')
    wrapper.unmount()
  })

  it('已达成 / 已终止的目标不可切换该选项', async () => {
    mockGet(goalDetail({ state: '已达成', continue_optimizing: true, target_met: true }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    const toggle = wrapper.find('[data-testid="goal-continue-opt-toggle"]')
    expect(toggle.attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="goal-continue-opt-readonly"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('已达标且开启持续优化时：标题显示「已达标 · 持续优化中」标签，条件概览汇总带持续优化提示', async () => {
    mockGet(goalDetail({ continue_optimizing: true, target_met: true }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    const badge = wrapper.find('[data-testid="goal-continue-badge"]')
    expect(badge.exists()).toBe(true)
    expect(badge.text()).toBe('已达标 · 持续优化中')
    expect(wrapper.find('[data-testid="goal-cond-overview-summary"]').text()).toContain('已达标 · 持续优化中')
    wrapper.unmount()
  })

  it('未达标时不显示「已达标 · 持续优化中」标签', async () => {
    mockGet(goalDetail({ continue_optimizing: true, target_met: false }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-continue-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-cond-overview-summary"]').text()).not.toContain('持续优化中')
    wrapper.unmount()
  })

  it('非「研究中」状态（已暂停 / 已达成）即使开启且已达标，也不显示「持续优化中」标签与概览后缀', async () => {
    for (const state of ['已暂停', '已达成', '待开始']) {
      mockGet(goalDetail({ state, continue_optimizing: true, target_met: true }))
      const wrapper = mount(ResearchView, { global: { stubs } })
      await flushPromises()
      expect(wrapper.find('[data-testid="goal-continue-badge"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="goal-cond-overview-summary"]').text()).not.toContain('持续优化中')
      wrapper.unmount()
    }
  })

  it('已暂停且开关开启时，设置面板提示持续优化暂不生效并保持可切换', async () => {
    mockGet(goalDetail({ state: '已暂停', continue_optimizing: true, target_met: false }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    const hint = wrapper.find('[data-testid="goal-continue-opt-inactive"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain('研究中')
    expect(hint.text()).toContain('已暂停')
    // 已暂停可切换开关（仅 待开始/研究中/已暂停）
    expect(wrapper.find('[data-testid="goal-continue-opt-toggle"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('研究中且开关开启时不显示「暂不生效」提示', async () => {
    mockGet(goalDetail({ state: '研究中', continue_optimizing: true, target_met: false }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-continue-opt-inactive"]').exists()).toBe(false)
    wrapper.unmount()
  })
})

describe('目标详情页标题状态：点击弹出状态转换图', () => {
  it('标题状态胶囊可点击，点击后弹出状态转换图并高亮当前状态', async () => {
    mockGet(goalDetail({ state: '已暂停' }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const trigger = wrapper.find('[data-testid="goal-state-trigger"]')
    expect(trigger.exists()).toBe(true)
    expect(trigger.text()).toContain('已暂停')
    expect(wrapper.find('[data-testid="goal-state-flow-dialog"]').exists()).toBe(false)

    await trigger.trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="goal-state-flow-dialog"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.text()).toContain('目标状态转换图')
    expect(dialog.find('[data-testid="gsf-node-已暂停"]').classes()).toContain('is-current')

    // 关闭后弹窗消失
    await dialog.find('[data-testid="goal-state-flow-close"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-state-flow-dialog"]').exists()).toBe(false)
    wrapper.unmount()
  })
})

describe('TargetDialog 目标持续优化勾选项', () => {
  const legacyProject = (): any => ({
    id: 11, name: '图像分类项目', domain: 0, task_type: 'vision', task_type_label: '视觉',
    metric_names: ['准确率 %', 'F1 %', '延迟 ms'], metric_keys: [0, 1, 2],
    metric_defs: [
      { key: 'accuracy', name: '准确率', label: '准确率 %', unit: '%', direction: 'ge', decimals: 2, format: 'percent' },
      { key: 'f1', name: 'F1', label: 'F1 %', unit: '%', direction: 'ge', decimals: 2, format: 'percent' },
      { key: 'latency', name: '延迟', label: '延迟 ms', unit: 'ms', direction: 'le', decimals: 2, format: 'ms' },
    ],
    tests: [['基准测试集', '/data/test']],
    resource_options: null,
  })

  const ElDialogStub = defineComponent({
    name: 'ElDialog',
    props: { modelValue: Boolean, title: String },
    emits: ['update:modelValue'],
    setup(props, { slots }) {
      return () => (props.modelValue ? h('div', { class: 'el-dialog' }, [h('h3', props.title || ''), slots.default ? slots.default() : null]) : null)
    },
  })

  function mountDialog(previousGoal: any = null) {
    return mount(TargetDialog, {
      props: { modelValue: true, project: legacyProject(), previousGoal },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
  }

  async function fillAndSubmit(wrapper: any) {
    await wrapper.find('[data-testid="target-name"]').setValue('持续优化目标')
    await wrapper.find('[data-testid="req-value-0"]').setValue('95')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
  }

  it('默认不勾选，提交 payload 中 continue_optimizing=false', async () => {
    vi.mocked(api.post).mockResolvedValue({ id: 101 })
    const wrapper = mountDialog()
    const cb = wrapper.find('[data-testid="target-continue-optimizing"]')
    expect(cb.exists()).toBe(true)
    expect((cb.element as HTMLInputElement).checked).toBe(false)
    await fillAndSubmit(wrapper)
    expect(api.post).toHaveBeenCalledTimes(1)
    const payload = vi.mocked(api.post).mock.calls[0][1]
    expect(payload.continue_optimizing).toBe(false)
  })

  it('勾选后提交 payload 中 continue_optimizing=true', async () => {
    vi.mocked(api.post).mockResolvedValue({ id: 102 })
    const wrapper = mountDialog()
    await wrapper.find('[data-testid="target-continue-optimizing"]').setValue(true)
    await fillAndSubmit(wrapper)
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(vi.mocked(api.post).mock.calls[0][1].continue_optimizing).toBe(true)
  })

  it('修订目标时回填原目标的 continue_optimizing 勾选状态', async () => {
    const prev = buildRevisePrevious({ id: 5, name: '旧目标', target: [95, null, null], tests: [['基准测试集', '/data/test']], slots: null, n: 1, continue_optimizing: true })
    expect(prev.continue_optimizing).toBe(true)
    const wrapper = mountDialog({ ...prev, target: [95, null, null] })
    expect((wrapper.find('[data-testid="target-continue-optimizing"]').element as HTMLInputElement).checked).toBe(true)
  })
})
