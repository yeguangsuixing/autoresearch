import { flushPromises, mount } from '@vue/test-utils'
import { openCoordinatorWindow } from './coordinatorWindow'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h, reactive } from 'vue'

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

import { api, streamRequest } from '../src/api/client'
import ResearchView from '../src/views/ResearchView.vue'

function goalDetail(id = 4, overrides: Record<string, any> = {}): any {
  return {
    id,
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
    mine: true,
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
    ...overrides,
  }
}

function graphData(goalId = 4): any {
  return { goal_id: goalId, mode: 'focus', hist_count: 0, live_count: 0, ghost_count: 0, node_count: 0, hidden_count: 0, nodes: [], edges: [] }
}

const PENDING = {
  purpose: '确认评估口径',
  created_at: '2026-12-24 20:10:00',
  questions: [
    {
      id: 'q1',
      question: '本轮以哪个测试集为准？',
      options: [
        { label: '基准测试集', description: '' },
        { label: '唤醒测试集', description: '只看唤醒率' },
      ],
    },
    { id: 'q2', question: '最多跑几轮？', options: [] },
  ],
}

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: { type: Boolean, default: false }, title: { type: String, default: '' } },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () => (props.modelValue ? h('div', { class: 'el-dialog' }, [h('h3', props.title || ''), slots.default ? slots.default() : null]) : null)
  },
})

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
  'el-dialog': ElDialogStub,
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
}

function mockApi(history: () => Promise<any>) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
    if (url === '/goals/4/coordinator/messages') return history()
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.resolve({})
  })
}

function dialog(wrapper: any) {
  return wrapper.find('[data-testid="goal-chat-question-dialog"]')
}

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
})

afterEach(() => {
  vi.useRealTimers()
})

describe('目标页协调者 Question Tool', () => {
  it('loadChat 返回 pending_question：自动弹窗展示问题与选项', async () => {
    mockApi(() => Promise.resolve({ messages: [], notices: [], agent_ready: true, pending_question: PENDING }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    expect(dialog(wrapper).exists()).toBe(true)
    expect(dialog(wrapper).text()).toContain('协调者提问')
    expect(wrapper.find('[data-testid="goal-chat-question-purpose"]').text()).toContain('确认评估口径')
    expect(wrapper.find('[data-testid="goal-chat-question-text"]').text()).toContain('本轮以哪个测试集为准？')
    expect(wrapper.find('[data-testid="goal-chat-question-text-1"]').text()).toContain('最多跑几轮？')
    expect(wrapper.find('[data-testid="goal-chat-question-option-0-1"]').text()).toContain('唤醒测试集')
    expect(wrapper.find('[data-testid="goal-chat-question-option-0-1"]').text()).toContain('只看唤醒率')
    // 两个问题都有输入框，默认未回答时不能提交
    expect(wrapper.find('[data-testid="goal-chat-question-answer"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-question-answer-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-question-submit"]').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('关闭弹窗后显示待回答横幅，可重新打开；选项点击回填答案', async () => {
    mockApi(() => Promise.resolve({ messages: [], notices: [], agent_ready: true, pending_question: PENDING }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    await wrapper.find('[data-testid="goal-chat-question-later"]').trigger('click')
    await flushPromises()
    expect(dialog(wrapper).exists()).toBe(false)
    const banner = wrapper.find('[data-testid="goal-chat-pending-question"]')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('2 个待回答的问题')
    expect(banner.text()).toContain('本轮以哪个测试集为准？')

    await wrapper.find('[data-testid="goal-chat-question-reopen"]').trigger('click')
    await flushPromises()
    expect(dialog(wrapper).exists()).toBe(true)

    await wrapper.find('[data-testid="goal-chat-question-option-0-1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-question-option-0-1"]').classes()).toContain('selected')
    wrapper.unmount()
  })

  it('逐题回答后提交为一条用户消息，并清空弹窗与横幅', async () => {
    let chatCalls = 0
    mockApi(() => {
      chatCalls += 1
      // 提交后后端已清空 pending，刷新不再恢复弹窗
      return Promise.resolve({ messages: chatCalls === 1 ? [] : [], notices: [], agent_ready: true, pending_question: chatCalls === 1 ? PENDING : null })
    })
    vi.mocked(streamRequest).mockResolvedValue(undefined as any)
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    await wrapper.find('[data-testid="goal-chat-question-option-0-0"]').trigger('click')
    await wrapper.find('[data-testid="goal-chat-question-answer-1"]').setValue('5 轮')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-question-submit"]').attributes('disabled')).toBeUndefined()
    await wrapper.find('[data-testid="goal-chat-question-submit"]').trigger('click')
    await flushPromises()

    expect(streamRequest).toHaveBeenCalledTimes(1)
    const [path, body] = vi.mocked(streamRequest).mock.calls[0] as any[]
    expect(path).toBe('/goals/4/coordinator/messages/stream')
    expect(body.text).toContain('问题1：本轮以哪个测试集为准？\n回答：基准测试集')
    expect(body.text).toContain('问题2：最多跑几轮？\n回答：5 轮')
    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-pending-question"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('回答输入框中按 Ctrl+Enter 提交问题回答', async () => {
    let chatCalls = 0
    mockApi(() => {
      chatCalls += 1
      return Promise.resolve({ messages: [], notices: [], agent_ready: true, pending_question: chatCalls === 1 ? PENDING : null })
    })
    vi.mocked(streamRequest).mockResolvedValue(undefined as any)
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    await wrapper.find('[data-testid="goal-chat-question-option-0-0"]').trigger('click')
    const answer1 = wrapper.find('[data-testid="goal-chat-question-answer-1"]')
    await answer1.setValue('3 轮')
    await flushPromises()
    // 第二个回答框 Ctrl+Enter 触发提交整个问题答案
    await answer1.trigger('keydown', { key: 'Enter', ctrlKey: true })
    await flushPromises()

    expect(streamRequest).toHaveBeenCalledTimes(1)
    const [path, body] = vi.mocked(streamRequest).mock.calls[0] as any[]
    expect(path).toBe('/goals/4/coordinator/messages/stream')
    expect(body.text).toContain('回答：基准测试集')
    expect(body.text).toContain('3 轮')
    expect(dialog(wrapper).exists()).toBe(false)
    wrapper.unmount()
  })

  it('旧数据/刷新恢复：历史最后一条 assistant 的 ask_user 工具调用恢复弹窗', async () => {
    mockApi(() =>
      Promise.resolve({
        messages: [
          { id: 1, role: 'user', content: '现在进展如何？', tools: [], created_at: '2026-12-24 20:00:00' },
          {
            id: 2,
            role: 'assistant',
            content: '需要确认两点',
            tools: [{ name: 'ask_user', ok: true, summary: '已向用户提出 2 个问题，等待回答', purpose: '确认评估口径', args: { purpose: '确认评估口径', questions: PENDING.questions } }],
            created_at: '2026-12-24 20:01:00',
          },
        ],
        notices: [],
        agent_ready: true,
      }),
    )
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    expect(dialog(wrapper).exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-question-text"]').text()).toContain('本轮以哪个测试集为准？')
    // 工具卡片仍保留问题展示
    expect(wrapper.find('[data-testid="goal-chat-ask-questions"]').text()).toContain('本轮以哪个测试集为准？')
    wrapper.unmount()
  })

  it('共享查看者（非所有者）不自动弹窗，也不能提交答案', async () => {
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail(4, { mine: false, share: true }))
      if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
      if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [], notices: [], agent_ready: true, pending_question: PENDING })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.resolve({})
    })
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)
    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-pending-question"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('流式 question 事件弹出问题弹窗，done 后仍保持待回答', async () => {
    let chatCalls = 0
    mockApi(() => {
      chatCalls += 1
      // 首次进入没有待回答；提问回合结束后后端已落库 pending_question
      return Promise.resolve({ messages: [], notices: [], agent_ready: true, pending_question: chatCalls === 1 ? null : PENDING })
    })
    let onEvent: ((ev: any) => void) | null = null
    let finish: (() => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return new Promise<void>((resolve) => {
        finish = resolve
      })
    }) as any)
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    await wrapper.find('[data-testid="goal-chat-input"]').setValue('下一步怎么做？')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    expect(dialog(wrapper).exists()).toBe(false)

    onEvent!({ type: 'tool_call', id: 'c1', name: 'ask_user', arguments: { purpose: '确认评估口径', questions: PENDING.questions }, purpose: '确认评估口径' })
    onEvent!({ type: 'question', purpose: '确认评估口径', questions: PENDING.questions })
    await flushPromises()
    expect(dialog(wrapper).exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-question-purpose"]').text()).toContain('确认评估口径')

    onEvent!({ type: 'done', message: { id: 9, role: 'assistant', content: '', tools: [], created_at: '2026-12-24 20:20:00' }, pending_question: PENDING })
    finish!()
    await flushPromises()
    // done 里仍带 pending：弹窗保持
    expect(dialog(wrapper).exists()).toBe(true)
    wrapper.unmount()
  })
})
