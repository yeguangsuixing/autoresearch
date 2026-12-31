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

async function mountView(goal: any) {
  mockGet(goal)
  const wrapper = mount(ResearchView, { global: { stubs } })
  await flushPromises()
  await nextTick()
  return wrapper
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

describe('目标详情页顶部右上角执行方式', () => {
  it('默认平台托管：顶部显示当前执行方式与对比图按钮，槽位面板不含执行方式控件', async () => {
    const wrapper = await mountView(goalDetail())
    const wrap = wrapper.find('[data-testid="goal-execution-mode-wrap"]')
    expect(wrap.exists()).toBe(true)
    expect(wrap.text()).toContain('执行方式')
    expect(wrap.text()).toContain('平台托管')
    expect(wrapper.find('[data-testid="goal-execution-mode-guide"]').text()).toContain('对比图')
    // 位于顶部头部右侧，而不是槽位面板内
    expect(wrapper.find('#goal-slots [data-testid="goal-execution-mode-wrap"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-slot-panel"] [data-testid="goal-execution-mode"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-slot-panel"] [data-testid="goal-execution-mode-guide"]').exists()).toBe(false)

    // 点击对比图打开弹窗，含两种模式对比卡片
    await wrapper.find('[data-testid="goal-execution-mode-guide"]').trigger('click')
    await flushPromises()
    await nextTick()
    const guide = wrapper.find('[data-testid="execution-mode-guide"]')
    expect(guide.exists()).toBe(true)
    expect(guide.find('[data-testid="execution-mode-card-platform"]').exists()).toBe(true)
    expect(guide.find('[data-testid="execution-mode-card-executor"]').exists()).toBe(true)
    ;(guide.find('[data-testid="execution-mode-guide-close"]').element as HTMLElement).click()
    await nextTick()
    expect(wrapper.find('[data-testid="execution-mode-guide"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('executor 目标显示「执行者 Agent 监督」只读文本（非所有者）且无 select', async () => {
    const wrapper = await mountView(goalDetail({ execution_mode: 'executor', mine: false }))
    const wrap = wrapper.find('[data-testid="goal-execution-mode-wrap"]')
    expect(wrap.exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-execution-mode-readonly"]').text()).toBe('执行者 Agent 监督')
    expect(wrapper.find('[data-testid="goal-execution-mode"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-execution-mode-guide"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('所有者且状态允许时可切换执行方式并调用切换 API', async () => {
    vi.mocked(api.put).mockResolvedValue(goalDetail({ execution_mode: 'executor' }))
    const wrapper = await mountView(goalDetail({ execution_mode: 'platform' }))
    const select = wrapper.find('[data-testid="goal-execution-mode"]')
    expect(select.exists()).toBe(true)
    expect((select.element as HTMLSelectElement).value).toBe('platform')
    expect(select.findAll('option').map(o => o.attributes('value'))).toEqual(['platform', 'executor'])

    await select.setValue('executor')
    await flushPromises()
    await nextTick()

    expect(api.put).toHaveBeenCalledWith('/goals/4/execution-mode', { execution_mode: 'executor' })
    expect(wrapper.find('[data-testid="goal-execution-mode-readonly"]').exists()).toBe(false)
    expect((wrapper.find('[data-testid="goal-execution-mode"]').element as HTMLSelectElement).value).toBe('executor')
    expect(wrapper.find('[data-testid="goal-execution-mode-guide"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it.each([
    ['已归档', { archived: true }],
    ['已终止', { state: '已终止' }],
    ['已达成', { state: '已达成' }],
  ])('%s 目标只读展示当前执行方式，不提供可编辑 select', async (_label, overrides) => {
    const wrapper = await mountView(goalDetail({ execution_mode: 'executor', ...overrides }))
    expect(wrapper.find('[data-testid="goal-execution-mode"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-execution-mode-readonly"]').text()).toBe('执行者 Agent 监督')
    expect(wrapper.find('[data-testid="goal-execution-mode-guide"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('切换执行方式 API 失败时：显示错误、execution_mode 显示不变、busy 恢复为 false', async () => {
    vi.mocked(api.put).mockRejectedValueOnce(new Error('仅所有者可切换'))
    const wrapper = await mountView(goalDetail({ execution_mode: 'platform' }))
    const select = wrapper.find('[data-testid="goal-execution-mode"]')
    expect((select.element as HTMLSelectElement).value).toBe('platform')
    expect((select.element as HTMLSelectElement).disabled).toBe(false)

    await select.setValue('executor')
    await flushPromises()
    await nextTick()

    expect(api.put).toHaveBeenCalledWith('/goals/4/execution-mode', { execution_mode: 'executor' })
    // 失败：显示错误提示
    const err = wrapper.find('[data-testid="goal-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('仅所有者可切换')
    // 失败：当前 execution_mode 显示保持 platform 不变
    const selectAfter = wrapper.find('[data-testid="goal-execution-mode"]')
    expect((selectAfter.element as HTMLSelectElement).value).toBe('platform')
    // busy 恢复为 false：select 不再禁用
    expect((selectAfter.element as HTMLSelectElement).disabled).toBe(false)
    // 未弹出成功提示
    expect(ElMessage.success).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
