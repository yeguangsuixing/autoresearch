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

const PLAN = {
  id: 31, goal_id: 4, kind: 'plan', status: 'ok', provider: 'api.example', base_url: '',
  model: 'deepseek-chat', latency_ms: 0, created_at: '2026-12-25 10:30:00',
  prompt: '', response: '', error: '',
  result: {
    summary: '先做几何增强，再调学习率',
    ideas: [
      { title: '几何增强', direction: '', kind: null, change: '加入随机裁剪', hypothesis: '', rationale: '', risk: '' },
      { title: '学习率衰减', direction: '', kind: null, change: '改用余弦退火', rationale: '', risk: '' },
    ],
    next_steps: ['完成 #3 后复核验证集'],
  },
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

describe('方向指导界面编辑', () => {
  it('没有指导时显示设置入口，可编辑并调用 intervene API', async () => {
    mockApi(goalDetail())
    vi.mocked(interveneGoal).mockResolvedValue(goalDetail({ guide: '只允许调整学习率' }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    expect(wrapper.find('[data-testid="goal-guide-empty"]').exists()).toBe(false)
    const openBtn = wrapper.find('[data-testid="goal-guide-open"]')
    expect(openBtn.exists()).toBe(true)
    await openBtn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-guide-dialog"]').exists()).toBe(true)

    await wrapper.find('[data-testid="goal-guide-input"]').setValue('只允许调整学习率')
    await wrapper.find('[data-testid="goal-guide-save"]').trigger('click')
    await flushPromises()

    expect(interveneGoal).toHaveBeenCalledWith(4, { action: 'guidance', guide: '只允许调整学习率' })
    expect(wrapper.find('[data-testid="goal-guide"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-guide-preview"]').text()).toContain('只允许调整学习率')
    // 已设置后头部不再提供「约束限制」入口，改由横幅上的编辑按钮修改
    expect(wrapper.find('[data-testid="goal-guide-open"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('已有指导时在方向指导卡片上提供编辑按钮并回填内容', async () => {
    mockApi(goalDetail({ guide: '优先验证数据增强' }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    await wrapper.find('[data-testid="goal-guide"] [data-testid="goal-guide-edit"]').trigger('click')
    await flushPromises()
    const input = wrapper.find('[data-testid="goal-guide-input"]').element as HTMLTextAreaElement
    expect(input.value).toBe('优先验证数据增强')
    wrapper.unmount()
  })

  it('保存失败时在弹窗内显示错误且不关闭', async () => {
    mockApi(goalDetail({ guide: '原指导' }))
    vi.mocked(interveneGoal).mockRejectedValue(new Error('请填写方向指导'))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    await wrapper.find('[data-testid="goal-guide-edit"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="goal-guide-input"]').setValue('新指导')
    await wrapper.find('[data-testid="goal-guide-save"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="goal-guide-error"]').text()).toContain('请填写方向指导')
    expect(wrapper.find('[data-testid="goal-guide-dialog"]').exists()).toBe(true)
    wrapper.unmount()
  })
})

describe('协调者计划', () => {
  it('渲染计划摘要、候选方向与下一步', async () => {
    mockApi(goalDetail({ latest_plan: PLAN }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    const card = wrapper.find('[data-testid="goal-plan-card"]')
    expect(card.exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-plan-summary"]').text()).toContain('先做几何增强')
    expect(wrapper.find('[data-testid="goal-plan-meta"]').text()).toContain('deepseek-chat')
    const ideas = wrapper.findAll('[data-testid="goal-plan-idea"]')
    expect(ideas.length).toBe(2)
    expect(ideas[0].text()).toContain('几何增强')
    expect(ideas[0].text()).toContain('加入随机裁剪')
    expect(wrapper.find('[data-testid="goal-plan-next"]').text()).toContain('完成 #3 后复核验证集')
    wrapper.unmount()
  })

  it('没有计划时显示占位文案', async () => {
    mockApi(goalDetail({ latest_plan: null }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()

    expect(wrapper.find('[data-testid="goal-plan-card"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-plan-empty"]').text()).toContain('协调者尚未写入计划')
    wrapper.unmount()
  })

  it('goal.plan 事件触发 loadGoal 并实时更新计划', async () => {
    mockApi(goalDetail({ latest_plan: PLAN }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-plan-summary"]').text()).toContain('先做几何增强')

    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') {
        return Promise.resolve(goalDetail({
          latest_plan: { ...PLAN, id: 32, created_at: '2026-12-25 11:00:00', result: { ...PLAN.result, summary: '下一阶段改写损失函数' } },
        }))
      }
      if (url.startsWith('/goals/4/graph')) return Promise.resolve({ goal_id: 4, mode: 'focus', nodes: [], edges: [], node_count: 0, hidden_count: 0, hist_count: 0, live_count: 0, ghost_count: 0 })
      return Promise.resolve({})
    })
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'goal.plan', goal_id: 4 } }))
    await flushPromises()

    expect(wrapper.find('[data-testid="goal-plan-summary"]').text()).toContain('下一阶段改写损失函数')
    wrapper.unmount()
  })
})
