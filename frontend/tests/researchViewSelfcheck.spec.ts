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

function mockGet(goal: any) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goal)
    if (url.startsWith('/goals/4/graph')) return Promise.resolve({ goal_id: 4, mode: 'focus', nodes: [], edges: [], node_count: 0, hidden_count: 0, hist_count: 0, live_count: 0, ghost_count: 0 })
    if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [], notices: [], agent_ready: true })
    if (url.startsWith('/goals/4/audit')) return Promise.resolve({ items: [], total: 0, limit: 20, offset: 0 })
    if (url.startsWith('/goals/4/ask-timeout/preview')) {
      const m = Number(new URL(url, 'http://x').searchParams.get('minutes') || 0)
      return Promise.resolve(m > 0
        ? { minutes: m, enabled: true, text: `【提问超时】你此前提出的问题已等待约 ${m} 分钟，用户没有答复（提问超时）。` }
        : { minutes: 0, enabled: false, text: '' })
    }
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

describe('目标详情页协调者自动自检开关', () => {
  it('非属主不显示配置区块', async () => {
    mockGet(goalDetail({ mine: false }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-selfcheck-panel"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('默认（字段缺省）视为开启，切换关闭时调用接口并更新状态', async () => {
    mockGet(goalDetail())
    vi.mocked(api.put).mockResolvedValue({ ...goalDetail(), selfcheck_enabled: false })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const panel = wrapper.find('[data-testid="goal-selfcheck-panel"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('协调者自动自检')
    const toggle = panel.find('[data-testid="goal-selfcheck-toggle"]')
    expect(toggle.text()).toBe('已开启')
    expect(toggle.classes()).toContain('on')

    await toggle.trigger('click')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/goals/4/selfcheck', { enabled: false })
    expect(toggle.text()).toBe('已关闭')
    expect(toggle.classes()).not.toContain('on')
    wrapper.unmount()
  })

  it('初始关闭时可重新开启', async () => {
    mockGet(goalDetail({ selfcheck_enabled: false }))
    vi.mocked(api.put).mockResolvedValue({ ...goalDetail(), selfcheck_enabled: true })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const toggle = wrapper.find('[data-testid="goal-selfcheck-toggle"]')
    expect(toggle.text()).toBe('已关闭')
    await toggle.trigger('click')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/goals/4/selfcheck', { enabled: true })
    expect(toggle.text()).toBe('已开启')
    wrapper.unmount()
  })

  it('保存失败时回滚开关状态并显示错误', async () => {
    mockGet(goalDetail())
    vi.mocked(api.put).mockRejectedValue(new Error('网络异常'))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const toggle = wrapper.find('[data-testid="goal-selfcheck-toggle"]')
    await toggle.trigger('click')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/goals/4/selfcheck', { enabled: false })
    expect(toggle.text()).toBe('已开启')
    const err = wrapper.find('[data-testid="goal-selfcheck-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('网络异常')
    wrapper.unmount()
  })
})

describe('目标详情页提问超时自动继续配置', () => {
  it('默认按 10 分钟展示；页面只做展示，点击编辑后弹窗内保存并更新生效值', async () => {
    mockGet(goalDetail())
    vi.mocked(api.put).mockResolvedValue({ ...goalDetail(), ask_timeout_minutes: 25 })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const panel = wrapper.find('[data-testid="goal-ask-timeout-panel"]')
    expect(panel.exists()).toBe(true)
    expect(panel.find('[data-testid="goal-ask-timeout-effective"]').text()).toBe('10 分钟')
    // 页面内不再直接放输入框与保存按钮
    expect(panel.find('input').exists()).toBe(false)
    expect(panel.find('[data-testid="goal-ask-timeout-save"]').exists()).toBe(false)

    await panel.find('[data-testid="goal-ask-timeout-edit"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="goal-ask-timeout-dialog"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.find('[data-testid="goal-ask-timeout-preview-text"]').text()).toContain('等待约 10 分钟')
    const input = dialog.find('[data-testid="goal-ask-timeout-input"]')
    expect((input.element as HTMLInputElement).value).toBe('10')

    await input.setValue('25')
    await dialog.find('[data-testid="goal-ask-timeout-save"]').trigger('click')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/goals/4/ask-timeout', { minutes: 25 })
    // 保存成功后弹窗关闭，面板显示新的生效值
    expect(wrapper.find('[data-testid="goal-ask-timeout-dialog"]').exists()).toBe(false)
    expect(panel.find('[data-testid="goal-ask-timeout-effective"]').text()).toBe('25 分钟')
    wrapper.unmount()
  })

  it('设为 0 表示关闭；非法值不提交并提示', async () => {
    mockGet(goalDetail({ ask_timeout_minutes: 15 }))
    vi.mocked(api.put).mockResolvedValue({ ...goalDetail(), ask_timeout_minutes: 0 })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const panel = wrapper.find('[data-testid="goal-ask-timeout-panel"]')
    await panel.find('[data-testid="goal-ask-timeout-edit"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="goal-ask-timeout-dialog"]')
    const input = dialog.find('[data-testid="goal-ask-timeout-input"]')

    await input.setValue('99999')
    await dialog.find('[data-testid="goal-ask-timeout-save"]').trigger('click')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    // 校验失败时弹窗保持打开并展示错误
    expect(wrapper.find('[data-testid="goal-ask-timeout-dialog"]').exists()).toBe(true)
    expect(dialog.find('[data-testid="goal-ask-timeout-error"]').text()).toContain('0–1440')

    await input.setValue('0')
    await dialog.find('[data-testid="goal-ask-timeout-save"]').trigger('click')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/goals/4/ask-timeout', { minutes: 0 })
    expect(wrapper.find('[data-testid="goal-ask-timeout-dialog"]').exists()).toBe(false)
    expect(panel.find('[data-testid="goal-ask-timeout-effective"]').text()).toBe('已关闭')
    wrapper.unmount()
  })

  it('取消编辑不调用保存接口', async () => {
    mockGet(goalDetail())
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await wrapper.find('[data-testid="goal-ask-timeout-edit"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="goal-ask-timeout-dialog"]')
    await dialog.find('[data-testid="goal-ask-timeout-input"]').setValue('30')
    await dialog.find('[data-testid="goal-ask-timeout-cancel"]').trigger('click')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="goal-ask-timeout-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-ask-timeout-effective"]').text()).toBe('10 分钟')
    wrapper.unmount()
  })
})
