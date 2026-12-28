import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick, reactive } from 'vue'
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

import { ElMessage } from 'element-plus/es/components/message/index'
import { api } from '../src/api/client'
import ResearchView from '../src/views/ResearchView.vue'

const stubs = {
  GraphView: true,
  ReportDrawer: true,
  ReviewDialog: true,
  TargetDialog: true,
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

function mockGet(goal: any) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goal)
    if (url.startsWith('/goals/4/graph')) return Promise.resolve({ goal_id: 4, mode: 'focus', nodes: [], edges: [], node_count: 0, hidden_count: 0, hist_count: 0, live_count: 0, ghost_count: 0 })
    if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [], notices: [], agent_ready: true })
    if (url.startsWith('/goals/4/audit')) return Promise.resolve({ items: [], total: 0, limit: 20, offset: 0 })
    if (url.startsWith('/goals/4/ask-timeout/preview')) return Promise.resolve({ minutes: 0, enabled: false, text: '' })
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
}

function mountView(goal: any) {
  mockGet(goal)
  return mount(ResearchView, { global: { stubs } })
}

/** 去掉 dropdown stub，让 Element Plus 下拉真实渲染（用于选择 GPU 的交互测试） */
const pickerStubs = Object.fromEntries(
  Object.entries(stubs).filter(([k]) => !k.startsWith('el-dropdown') && k !== 'teleport'),
)

function mountViewWithRealDropdown(goal: any) {
  mockGet(goal)
  return mount(ResearchView, { attachTo: document.body, global: { stubs: pickerStubs } })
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

const panel = '[data-testid="goal-slot-panel"]'

/** 步进器应位于槽位面板内（#goal-slots），而非顶部操作区 */
function expectStepperInSlotPanel(wrapper: ReturnType<typeof mountView>) {
  const slots = wrapper.find('#goal-slots')
  expect(slots.exists()).toBe(true)
  expect(slots.find('[data-testid="goal-slot-panel"]').exists()).toBe(true)
  expect(slots.find('[data-testid="concurrency-minus"]').exists()).toBe(true)
  expect(slots.find('[data-testid="concurrency-plus"]').exists()).toBe(true)
  expect(slots.find('[data-testid="concurrency-value"]').exists()).toBe(true)
  expect(slots.find('[data-testid="concurrency-label"]').exists()).toBe(true)
}

/** 顶部操作区（暂停/终止按钮所在 row）不再包含并发/槽位步进器，且原按钮仍在同一行 */
function expectNoStepperInTopRow(wrapper: ReturnType<typeof mountView>) {
  const topActions = wrapper
    .findAll('.between > .row')
    .find(row => row.find('[data-testid="btn-terminate"]').exists())
  expect(topActions).toBeTruthy()
  const row = topActions!
  expect(row.find('[data-testid="btn-terminate"]').exists()).toBe(true)
  expect(row.find('[data-testid="goal-guide-open"]').exists()).toBe(true)
  expect(row.find('[data-testid="concurrency-minus"]').exists()).toBe(false)
  expect(row.find('[data-testid="concurrency-plus"]').exists()).toBe(false)
  expect(row.find('[data-testid="concurrency-value"]').exists()).toBe(false)
  expect(row.find('[data-testid="concurrency-label"]').exists()).toBe(false)
}

describe('目标详情页并发/槽位步进器', () => {  it('CPU 目标显示「并发」，点击加号提交 {delta:1} 并用返回值更新界面', async () => {
    vi.mocked(api.patch).mockResolvedValue(goalDetail({ n: 3, slots: null }))
    const wrapper = mountView(goalDetail({ n: 2, slots: null }))
    await flushPromises()

    expectStepperInSlotPanel(wrapper)
    expectNoStepperInTopRow(wrapper)
    expect(wrapper.find(panel + ' [data-testid="concurrency-label"]').text()).toBe('并发')
    expect(wrapper.find('[data-testid="concurrency-value"]').text()).toBe('2')
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(minus.attributes('disabled')).toBeUndefined()
    expect(minus.attributes('aria-label')).toBe('减少并发')
    expect(plus.attributes('aria-label')).toBe('增加并发')
    expect(plus.attributes('disabled')).toBeUndefined()

    await plus.trigger('click')
    await flushPromises()

    expect(api.patch).toHaveBeenCalledWith('/goals/4/concurrency', { delta: 1 })
    expect(wrapper.find('[data-testid="concurrency-value"]').text()).toBe('3')
    wrapper.unmount()
  })

  it('GPU 目标（slots 非空）同样显示步进器，文案为「槽位」并提交同样的请求', async () => {
    vi.mocked(api.patch).mockResolvedValue(goalDetail({ n: 2, slots: ['GPU 0', 'GPU 1'] }))
    const wrapper = mountView(goalDetail({ n: 1, slots: ['GPU 0'] }))
    await flushPromises()

    expectStepperInSlotPanel(wrapper)
    expectNoStepperInTopRow(wrapper)
    expect(wrapper.find(panel + ' .stepper').exists()).toBe(true)
    expect(wrapper.find('[data-testid="concurrency-label"]').text()).toBe('槽位')
    expect(wrapper.find('[data-testid="concurrency-value"]').text()).toBe('1')
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(minus.attributes('disabled')).toBeUndefined()
    expect(minus.attributes('aria-disabled')).toBe('true')
    expect(minus.attributes('aria-label')).toBe('至少保留 1 个槽位')
    expect(plus.attributes('aria-label')).toBe('增加槽位（优先使用未占用 GPU）')
    expect(plus.attributes('disabled')).toBeUndefined()

    await minus.trigger('click')
    await flushPromises()
    expect(api.patch).not.toHaveBeenCalled()
    expect(ElMessage.warning).toHaveBeenCalledWith('无法减少槽位：至少保留 1 个槽位')

    await plus.trigger('click')
    await flushPromises()

    expect(api.patch).toHaveBeenCalledWith('/goals/4/concurrency', { delta: 1 })
    expect(wrapper.find('[data-testid="concurrency-value"]').text()).toBe('2')
    wrapper.unmount()
  })

  it('n=1 时减少按钮可点击但弱化，点击弹出 toast（CPU 目标）', async () => {
    const wrapper = mountView(goalDetail({ n: 1, slots: null }))
    await flushPromises()

    expectStepperInSlotPanel(wrapper)
    expectNoStepperInTopRow(wrapper)
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    expect(minus.attributes('disabled')).toBeUndefined()
    expect(minus.attributes('aria-disabled')).toBe('true')
    await minus.trigger('click')
    await flushPromises()
    expect(api.patch).not.toHaveBeenCalled()
    expect(ElMessage.warning).toHaveBeenCalledWith('无法减少并发：至少保留 1 个槽位')
    expect(wrapper.find('[data-testid="concurrency-plus"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('GPU 目标带 slot_options 时，加号下拉选择具体 GPU 并携带 device 提交', async () => {
    vi.mocked(api.patch).mockResolvedValue(goalDetail({ n: 2, slots: ['GPU 0', 'GPU 2'] }))
    const wrapper = mountViewWithRealDropdown(goalDetail({
      n: 1,
      slots: ['GPU 0'],
      slot_options: [
        { device: 'GPU 0', index: 0, name: 'RTX 4090', label: 'GPU 0 · RTX 4090', slots: 1 },
        { device: 'GPU 2', index: 2, name: 'RTX 4090', label: 'GPU 2 · RTX 4090', slots: 0 },
      ],
    }))
    await flushPromises()

    expectStepperInSlotPanel(wrapper)
    expectNoStepperInTopRow(wrapper)
    expect(wrapper.find('[data-testid="concurrency-label"]').text()).toBe('槽位')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(plus.attributes('aria-label')).toBe('增加槽位（选择 GPU）')
    expect(plus.attributes('title')).toBe('增加槽位（选择 GPU）')

    await plus.trigger('click')
    await flushPromises()
    await nextTick()

    const menu = document.querySelector('[data-testid="concurrency-gpu-menu"]')
    expect(menu).toBeTruthy()
    const items = document.querySelectorAll('[data-testid^="add-slot-"]')
    expect(items).toHaveLength(2)
    const target = document.querySelector('[data-testid="add-slot-2"]') as HTMLElement
    expect(target).toBeTruthy()
    expect(target.textContent).toContain('GPU 2 · RTX 4090')
    expect(target.textContent).toContain('当前 0 槽')

    target.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()

    expect(api.patch).toHaveBeenCalledWith('/goals/4/concurrency', { delta: 1, device: 'GPU 2' })
    expect(wrapper.find('[data-testid="concurrency-value"]').text()).toBe('2')
    wrapper.unmount()
  })

  it('混合槽位目标（CPU + GPU）显示「槽位」，下拉含 CPU 与 GPU，选 GPU 2 发 {delta:1, device:"GPU 2"}', async () => {
    vi.mocked(api.patch).mockResolvedValue(
      goalDetail({ n: 5, slots: ['CPU', 'CPU', 'GPU 0', 'GPU 0', 'GPU 2'] }),
    )
    const wrapper = mountViewWithRealDropdown(goalDetail({
      n: 4,
      slots: ['CPU', 'CPU', 'GPU 0', 'GPU 0'],
      slot_options: [
        { device: 'CPU', index: null, name: 'CPU', label: 'CPU', slots: 2, kind: 'cpu' },
        { device: 'GPU 0', index: 0, name: 'RTX 4090', label: 'GPU 0 · RTX 4090', slots: 2, kind: 'gpu' },
        { device: 'GPU 2', index: 2, name: 'RTX 4090', label: 'GPU 2 · RTX 4090', slots: 0, kind: 'gpu' },
      ],
    }))
    await flushPromises()

    expectStepperInSlotPanel(wrapper)
    expectNoStepperInTopRow(wrapper)
    expect(wrapper.find('[data-testid="concurrency-label"]').text()).toBe('槽位')
    expect(wrapper.find('[data-testid="concurrency-value"]').text()).toBe('4')
    const cards = wrapper.findAll('.slot-card')
    expect(cards).toHaveLength(4)
    expect(cards[0]!.text()).toContain('槽 1 · CPU')
    expect(cards[2]!.text()).toContain('槽 3 · GPU 0')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(plus.attributes('aria-label')).toBe('增加槽位（选择 GPU / CPU）')

    await plus.trigger('click')
    await flushPromises()
    await nextTick()

    const menu = document.querySelector('[data-testid="concurrency-gpu-menu"]')
    expect(menu).toBeTruthy()
    const items = Array.from(document.querySelectorAll('[data-testid^="add-slot-"]'))
    expect(items.map((el) => el.getAttribute('data-testid'))).toEqual(['add-slot-CPU', 'add-slot-0', 'add-slot-2'])
    const cpuItem = document.querySelector('[data-testid="add-slot-CPU"]') as HTMLElement
    expect(cpuItem.textContent).toContain('CPU')
    expect(cpuItem.textContent).toContain('当前 2 槽')
    const target = document.querySelector('[data-testid="add-slot-2"]') as HTMLElement
    expect(target).toBeTruthy()
    expect(target.textContent).toContain('GPU 2 · RTX 4090')
    expect(target.textContent).toContain('当前 0 槽')

    target.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()

    expect(api.patch).toHaveBeenCalledWith('/goals/4/concurrency', { delta: 1, device: 'GPU 2' })
    expect(wrapper.find('[data-testid="concurrency-value"]').text()).toBe('5')
    wrapper.unmount()
  })

  it('纯 CPU 目标携带 slot_options（含 CPU 与 GPU）时，点加号下拉选 CPU 发 {delta:1, device:"CPU"}', async () => {
    vi.mocked(api.patch).mockResolvedValue(goalDetail({ n: 3, slots: ['CPU', 'CPU', 'CPU'] }))
    const wrapper = mountViewWithRealDropdown(goalDetail({
      n: 2,
      slots: null,
      slot_options: [
        { device: 'CPU', index: null, name: 'CPU', label: 'CPU', slots: 2, kind: 'cpu' },
        { device: 'GPU 0', index: 0, name: 'RTX 4090', label: 'GPU 0 · RTX 4090', slots: 0, kind: 'gpu' },
      ],
    }))
    await flushPromises()

    expectStepperInSlotPanel(wrapper)
    expectNoStepperInTopRow(wrapper)
    expect(wrapper.find('[data-testid="concurrency-label"]').text()).toBe('并发')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(plus.attributes('aria-label')).toBe('增加并发（选择 GPU / CPU）')

    await plus.trigger('click')
    await flushPromises()
    await nextTick()

    const cpuItem = document.querySelector('[data-testid="add-slot-CPU"]') as HTMLElement
    expect(cpuItem).toBeTruthy()
    expect(cpuItem.textContent).toContain('当前 2 槽')
    cpuItem.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()

    expect(api.patch).toHaveBeenCalledWith('/goals/4/concurrency', { delta: 1, device: 'CPU' })
    expect(wrapper.find('[data-testid="concurrency-value"]').text()).toBe('3')
    wrapper.unmount()
  })
  it('历史目标（已终止/已达成/已修订）所有者仍显示槽位步进器，可增减槽位', async () => {
    for (const state of ['已终止', '已达成', '已修订']) {
      vi.mocked(api.patch).mockResolvedValue(goalDetail({ state, n: 3, slots: null }))
      const wrapper = mountView(goalDetail({ state, n: 2, slots: null }))
      await flushPromises()
      expectStepperInSlotPanel(wrapper)
      expect(wrapper.find('[data-testid="concurrency-plus"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="slot-history-hint"]').exists()).toBe(true)
      await wrapper.find('[data-testid="concurrency-plus"]').trigger('click')
      await flushPromises()
      expect(api.patch).toHaveBeenCalledWith('/goals/4/concurrency', { delta: 1 })
      wrapper.unmount()
    }
    // 历史目标即使残留冻结槽位也允许增减槽位（不再显示冻结提示/解冻按钮）
    vi.mocked(api.patch).mockResolvedValue(goalDetail({ state: '已终止', n: 3, slots: null }))
    const heldWrapper = mountView(goalDetail({ state: '已终止', n: 2, slots: null, held: [1] }))
    await flushPromises()
    expectStepperInSlotPanel(heldWrapper)
    expect(heldWrapper.find('[data-testid="unfreeze-slot-1"]').exists()).toBe(false)
    heldWrapper.unmount()
  })

  it('不属于当前用户或已归档/未结束非历史状态的目标不显示步进器', async () => {
    for (const overrides of [
      { mine: false },
      { archived: true, state: '已终止' },
      { state: '已完成' },
    ]) {
      const wrapper = mountView(goalDetail({ n: 2, slots: null, ...overrides }))
      await flushPromises()
      expect(wrapper.find('[data-testid="concurrency-minus"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="concurrency-plus"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="concurrency-value"]').exists()).toBe(false)
      // 顶部操作区同样不再渲染（归档/冻结/已结束等不可调整状态）
      expect(wrapper.find('[data-testid="btn-terminate"]').exists()).toBe(false)
      wrapper.unmount()
    }
  })

  it('有冻结槽位的非历史目标仍显示步进器：可增加，末尾槽位冻结时仍可减少；全部冻结时提示', async () => {
    vi.mocked(api.patch).mockResolvedValue(goalDetail({ n: 4, slots: null, held: [2] }))
    const wrapper = mountView(goalDetail({ state: '研究中', n: 3, slots: null, held: [2] }))
    await flushPromises()
    expectStepperInSlotPanel(wrapper)
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(plus.attributes('disabled')).toBeUndefined()
    expect(minus.attributes('disabled')).toBeUndefined()

    await plus.trigger('click')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledWith('/goals/4/concurrency', { delta: 1 })
    await minus.trigger('click')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledWith('/goals/4/concurrency', { delta: -1 })
    wrapper.unmount()

    // 末尾槽位被冻结：仍可减少（移除编号最大的未冻结槽位），加号仍可用
    vi.mocked(api.patch).mockClear()
    const tailFrozen = mountView(goalDetail({ state: '研究中', n: 3, slots: null, held: [3] }))
    await flushPromises()
    expectStepperInSlotPanel(tailFrozen)
    const minus2 = tailFrozen.find('[data-testid="concurrency-minus"]')
    expect(minus2.attributes('disabled')).toBeUndefined()
    expect(minus2.attributes('aria-disabled')).toBeUndefined()
    await minus2.trigger('click')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledWith('/goals/4/concurrency', { delta: -1 })
    expect(tailFrozen.find('[data-testid="concurrency-plus"]').attributes('disabled')).toBeUndefined()
    tailFrozen.unmount()

    // 所有槽位均被冻结：减号弱化并提示
    const allFrozen = mountView(goalDetail({ state: '研究中', n: 2, slots: null, held: [1, 2] }))
    await flushPromises()
    expectStepperInSlotPanel(allFrozen)
    const minus3 = allFrozen.find('[data-testid="concurrency-minus"]')
    expect(minus3.attributes('aria-disabled')).toBe('true')
    expect(minus3.attributes('title')).toBe('所有槽位均已冻结，请先解冻后再减少')
    await minus3.trigger('click')
    await flushPromises()
    expect(ElMessage.warning).toHaveBeenCalledWith('无法减少并发：所有槽位均已冻结，请先解冻后再减少')
    allFrozen.unmount()
  })
})
