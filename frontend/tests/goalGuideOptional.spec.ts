import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  interveneGoal: vi.fn(),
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

import { api, interveneGoal } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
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
    owner_name: '测试用户', mine: true, share: false, live_count: 0, hist_count: 12, refresh_count: 4,
    max_concurrency: 2, device_usage: [{ device: 'GPU-1', running: 1, slots: 2 }],
    live: [], trend: [], log: [], can_revise: false, prompt_snapshot: '',
    metric_defs: [], conditions: [], base_metrics: [null], latest_plan: null,
    ...overrides,
  }
}

function mockApi(goal: any) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goal)
    if (url.startsWith('/goals/4/graph')) return Promise.resolve({ goal_id: 4, mode: 'focus', nodes: [], edges: [], node_count: 0, hidden_count: 0, hist_count: 0, live_count: 0, ghost_count: 0 })
    if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [], notices: [], agent_ready: false })
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    if (url === '/goals/4/subagents?limit=20') return Promise.resolve({ items: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
}

async function mountGoal(overrides: Record<string, any> = {}) {
  mockApi(goalDetail(overrides))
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
})

afterEach(() => {
  vi.useRealTimers()
})

describe('约束限制可留空（不设置）', () => {
  it('未设置时不再渲染空提示横幅，头部在「终止」边上提供约束限制按钮', async () => {
    const wrapper = await mountGoal()

    expect(wrapper.find('[data-testid="goal-guide-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-guide"]').exists()).toBe(false)

    const openBtn = wrapper.find('[data-testid="goal-guide-open"]')
    expect(openBtn.exists()).toBe(true)
    expect(openBtn.text()).toBe('约束限制')
    expect(openBtn.attributes('title')).toContain('可留空')

    // 紧邻「终止」之前
    const terminate = wrapper.find('[data-testid="btn-terminate"]')
    expect(terminate.exists()).toBe(true)
    expect((terminate.element as HTMLElement).previousElementSibling).toBe(openBtn.element)
    expect(openBtn.element.nextElementSibling).toBe(terminate.element)
    wrapper.unmount()
  })

  it('非 owner 不显示约束限制按钮', async () => {
    const wrapper = await mountGoal({ mine: false })

    expect(wrapper.find('[data-testid="goal-guide-open"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-guide-empty"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('已设置约束限制时显示可折叠横幅与编辑按钮，且不再显示头部按钮', async () => {
    const wrapper = await mountGoal({ guide: '优先验证数据增强；不要修改测试集' })

    const banner = wrapper.find('[data-testid="goal-guide"]')
    expect(banner.exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-guide-edit"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-guide-open"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-guide-empty"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('点击按钮打开弹窗：草稿为空、保存按钮可用、文案提示可留空', async () => {
    const wrapper = await mountGoal()

    await wrapper.find('[data-testid="goal-guide-open"]').trigger('click')
    await flushPromises()

    const dialog = wrapper.find('[data-testid="goal-guide-dialog"]')
    expect(dialog.exists()).toBe(true)
    const input = wrapper.find('[data-testid="goal-guide-input"]').element as HTMLTextAreaElement
    expect(input.value).toBe('')
    const save = wrapper.find('[data-testid="goal-guide-save"]')
    expect(save.attributes('disabled')).toBeUndefined()
    expect(dialog.text()).toContain('0–2000 字')
    expect(dialog.text()).toContain('留空保存即清除约束限制')
    wrapper.unmount()
  })

  it('空输入保存：发送空串以清除约束限制，关闭弹窗并提示已清除', async () => {
    const wrapper = await mountGoal()
    vi.mocked(interveneGoal).mockResolvedValue(goalDetail({ guide: '' }))

    await wrapper.find('[data-testid="goal-guide-open"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="goal-guide-input"]').setValue('   ')
    await wrapper.find('[data-testid="goal-guide-save"]').trigger('click')
    await flushPromises()

    expect(interveneGoal).toHaveBeenCalledWith(4, { action: 'guidance', guide: '' })
    expect(wrapper.find('[data-testid="goal-guide-dialog"]').exists()).toBe(false)
    expect(vi.mocked(ElMessage.success)).toHaveBeenCalledWith('已清除约束限制')
    // 仍处于未设置状态：头部按钮回来，横幅不出现
    expect(wrapper.find('[data-testid="goal-guide"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-guide-open"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('输入文本保存：发送 trim 后的内容并提示已更新', async () => {
    const wrapper = await mountGoal()
    vi.mocked(interveneGoal).mockResolvedValue(goalDetail({ guide: '只允许调整学习率' }))

    await wrapper.find('[data-testid="goal-guide-open"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="goal-guide-input"]').setValue('  只允许调整学习率  ')
    await wrapper.find('[data-testid="goal-guide-save"]').trigger('click')
    await flushPromises()

    expect(interveneGoal).toHaveBeenCalledWith(4, { action: 'guidance', guide: '只允许调整学习率' })
    expect(vi.mocked(ElMessage.success)).toHaveBeenCalledWith('约束限制已更新，将作为硬约束生效')
    expect(wrapper.find('[data-testid="goal-guide"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-guide-open"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('超过 2000 字时保存禁用并提示超长', async () => {
    const wrapper = await mountGoal()

    await wrapper.find('[data-testid="goal-guide-open"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="goal-guide-input"]').setValue('约'.repeat(2001))
    await flushPromises()

    const save = wrapper.find('[data-testid="goal-guide-save"]')
    expect(save.attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="goal-guide-dialog"]').text()).toContain('约束限制不能超过 2000 字')
    expect(wrapper.find('[data-testid="goal-guide-count"]').text()).toBe('2001/2000')
    wrapper.unmount()
  })

  it('已设置约束限制时在横幅编辑弹窗清空并保存即可清除', async () => {
    const wrapper = await mountGoal({ guide: '原约束限制' })
    vi.mocked(interveneGoal).mockResolvedValue(goalDetail({ guide: '' }))

    await wrapper.find('[data-testid="goal-guide"] [data-testid="goal-guide-edit"]').trigger('click')
    await flushPromises()
    const input = wrapper.find('[data-testid="goal-guide-input"]').element as HTMLTextAreaElement
    expect(input.value).toBe('原约束限制')

    await wrapper.find('[data-testid="goal-guide-input"]').setValue('')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-guide-save"]').attributes('disabled')).toBeUndefined()
    await wrapper.find('[data-testid="goal-guide-save"]').trigger('click')
    await flushPromises()

    expect(interveneGoal).toHaveBeenCalledWith(4, { action: 'guidance', guide: '' })
    expect(vi.mocked(ElMessage.success)).toHaveBeenCalledWith('已清除约束限制')
    expect(wrapper.find('[data-testid="goal-guide"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-guide-open"]').exists()).toBe(true)
    wrapper.unmount()
  })
})
