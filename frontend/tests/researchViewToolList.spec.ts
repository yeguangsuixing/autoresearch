import { flushPromises, mount } from '@vue/test-utils'
import { openCoordinatorWindow } from './coordinatorWindow'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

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
  teleport: true,
  'el-dialog': true,
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
}

function goalDetail(): any {
  return {
    id: 4,
    project_id: 7,
    project_name: '测试项目',
    name: '测试目标',
    domain: 0,
    metric_names: ['准确率 %'],
    labels: [],
    target: [90],
    desc: '',
    state: '研究中',
    n: 2,
    slots: null,
    tests: [['测试集A', '/data/a', '', '']],
    dataset: { ver: 1, rows: [] },
    dataset_version: 1,
    best: [80],
    top: 1,
    top_exp_id: null,
    serial: 1,
    guide: '',
    held: [],
    from_goal_id: null,
    brief: '',
    version: 1,
    config_version: 1,
    config_version_id: 1,
    owner_name: '测试用户',
    mine: false,
    share: false,
    live_count: 0,
    hist_count: 0,
    refresh_count: 0,
    max_concurrency: 2,
    device_usage: [],
    live: [],
    trend: [],
    log: [],
    can_revise: false,
    prompt_snapshot: '',
    metric_defs: [],
    conditions: [],
    base_metrics: [null],
  }
}

const TOOLS = [
  { name: 'freeze_slot', description: '冻结指定槽位（不停止正在运行的实验）' },
  { name: 'release_slot', description: '解冻指定实验所在槽位' },
  { name: 'read_plan', description: '读取当前目标的研究计划' },
]

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ResearchView 协调者工具清单', () => {
  it('工具按后端顺序展示，冻结/解冻相邻，并显示中文名与原始工具名', async () => {
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail())
      if (url.startsWith('/goals/4/graph')) return Promise.resolve({ goal_id: 4, mode: 'focus', nodes: [], edges: [], node_count: 0, hidden_count: 0, hist_count: 0, live_count: 0, ghost_count: 0 })
      if (url === '/goals/4/coordinator/messages')
        return Promise.resolve({
          messages: [],
          notices: [],
          agent_ready: true,
          system_prompt: '你是协调者',
          available_tools: TOOLS,
        })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    await wrapper.find('[data-testid="goal-chat-tools-toggle"]').trigger('click')
    const panel = wrapper.find('[data-testid="goal-chat-tools"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('可用工具（3）')

    const items = panel.findAll('.tool-item')
    expect(items.length).toBe(3)
    expect(items[0].text()).toContain('冻结槽位')
    expect(items[1].text()).toContain('解冻槽位')
    // 原始工具名保留为副标签，便于对照模型输出
    expect(items[0].find('.tool-id').text()).toBe('freeze_slot')
    expect(items[1].find('.tool-id').text()).toBe('release_slot')
    // 中文名优先，不再直接显示英文名作为标题
    expect(items[2].find('.tool-title').text()).toBe('读取本目标计划')

    wrapper.unmount()
  })

  it('ask_user 工具卡片直接展示问题与选项', async () => {
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail())
      if (url.startsWith('/goals/4/graph')) return Promise.resolve({ goal_id: 4, mode: 'focus', nodes: [], edges: [], node_count: 0, hidden_count: 0, hist_count: 0, live_count: 0, ghost_count: 0 })
      if (url === '/goals/4/coordinator/messages')
        return Promise.resolve({
          messages: [{
            id: 9,
            role: 'assistant',
            content: '',
            created_at: '2026-12-24 15:00:00',
            tools: [{
              name: 'ask_user',
              ok: true,
              purpose: '确认评估口径',
              summary: '已向用户提出 1 个问题，等待回答',
              args: {
                questions: [{
                  question: '本轮以哪个测试集为准？',
                  options: [{ label: '基准测试集' }, { label: '唤醒测试集', description: '只看唤醒率' }],
                }],
              },
            }],
          }],
          notices: [],
          agent_ready: true,
          system_prompt: '你是协调者',
          available_tools: TOOLS,
        })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })

    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    const card = wrapper.find('[data-testid="goal-chat-ask-questions"]')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('本轮以哪个测试集为准？')
    expect(card.text()).toContain('基准测试集')
    expect(card.text()).toContain('唤醒测试集')
    wrapper.unmount()
  })
})
