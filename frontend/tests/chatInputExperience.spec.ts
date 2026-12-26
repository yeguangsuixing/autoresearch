import { flushPromises, mount } from '@vue/test-utils'
import { openCoordinatorWindow } from './coordinatorWindow'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h, nextTick, reactive } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  interveneGoal: vi.fn(),
  listTrainingEnvs: vi.fn(),
  createTrainingEnv: vi.fn(),
  updateTrainingEnv: vi.fn(),
  deleteTrainingEnv: vi.fn(),
  testTrainingEnv: vi.fn(),
  bindProjectEnv: vi.fn(),
  bindProjectTestEnv: vi.fn(),
  bindProjectBreedEnvs: vi.fn(),
  bindDraftBreedEnvs: vi.fn(),
  validateDraftContract: vi.fn(),
  exportDraftChat: vi.fn(),
  exportExperimentAgent: vi.fn(),
  exportExperimentReport: vi.fn(),
  exportSubagent: vi.fn(),
  cancelExperimentAgentMessage: vi.fn(),
  requestExperimentAgentCompact: vi.fn(),
  getExperimentAgentLlmRequests: vi.fn(),
  steerExperimentAgentMessage: vi.fn(),
  stopExperimentAgent: vi.fn(),
  getDraftLlmRequests: vi.fn(),
  getCoordinatorLlmRequests: vi.fn(),
  getDirectorLlmRequests: vi.fn(),
  getSubagentLlmRequests: vi.fn(),
  getCoordinatorSummary: vi.fn(),
  getDirectorSummary: vi.fn(),
  compactCoordinator: vi.fn(),
  compactDirector: vi.fn(),
  exportCoordinatorChat: vi.fn(),
  exportDirectorChat: vi.fn(),
  streamGet: vi.fn(),
  streamRequest: vi.fn(),
  steerCoordinatorMessage: vi.fn(),
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
  getGoalHypotheses: vi.fn().mockResolvedValue({ hypotheses: [], counts: { total: 0, open: 0, testing: 0, supported: 0, refuted: 0, inconclusive: 0, dropped: 0 } }),
  concludeGoalHypothesis: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn(), prompt: vi.fn() },
}))

const route = reactive({ params: { id: '4', draftId: '1' } as Record<string, string> })

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn() }),
}))

import {
  api,
  compactCoordinator,
  compactDirector,
  exportCoordinatorChat,
  exportDirectorChat,
  listTrainingEnvs,
  requestExperimentAgentCompact,
  steerExperimentAgentMessage,
  streamGet,
  streamRequest,
} from '../src/api/client'
import { ElMessage, } from 'element-plus/es/components/message/index'
import CoordinatorChatPanel from '../src/components/CoordinatorChatPanel.vue'
import DirectorChatPanel from '../src/components/DirectorChatPanel.vue'
import ExperimentAgentDialog from '../src/components/ExperimentAgentDialog.vue'
import ResearchView from '../src/views/ResearchView.vue'
import ChatView from '../src/views/ChatView.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue
        ? h('div', { class: 'el-dialog' }, [
            h('h3', { 'data-testid': 'dialog-title' }, props.title || ''),
            slots.default ? slots.default() : null,
          ])
        : null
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
  ContextMeter: true,
  LlmRequestDialog: true,
  AskDetail: true,
  teleport: true,
  'el-dialog': ElDialogStub,
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
}

const wrappers: any[] = []

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function coordinatorHistory(messages: any[] = []) {
  return { messages, notices: [], agent_ready: true }
}

function makeTrace(overrides: Record<string, any> = {}): any {
  return {
    experiment_id: 123,
    serial: 5,
    status: 'running',
    active: true,
    model: 'gpt-test',
    started_at: '2026-12-23T07:00:00',
    finished_at: null,
    summary: '',
    error: '',
    events: [
      { seq: 1, type: 'user', content: '开始实验', status: 'sent' },
      { seq: 2, type: 'assistant', content: '正在运行中。' },
    ],
    ...overrides,
  }
}

function draftDto(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    kind: 'new',
    project_id: null,
    env_id: 1,
    env: { id: 1, name: '训练机A', host: '10.0.0.1', port: 22, username: 'trainer', remote_root: '/tmp/a', reference_dir: '/data/ref' },
    test_env_id: null,
    test_env: null,
    breed_env_ids: [],
    breed_envs: [],
    values: ['声学项目', '语音降噪', '运行环境', '数据', '指标', '约束'],
    rows: [],
    tests: [],
    messages: [],
    index: -1,
    ready: false,
    test_kind_options: [],
    task_type: 'generic',
    context: null,
    contract: null,
    ...overrides,
  }
}

function goalDetail(overrides: Record<string, any> = {}): any {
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
    tests: [],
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

const MENTION_EXPERIMENTS = [
  { serial: 27, title: '学习率扫描', kind_name: '调参', status: '完成' },
  { serial: 28, title: '数据增强', kind_name: '数据', status: '运行中' },
]

async function mountCoordinator(props: Record<string, any> = {}) {
  const initialMessages = Array.isArray(props.initialMessages) ? props.initialMessages : []
  const panelProps: Record<string, any> = { ...props }
  delete panelProps.initialMessages
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url.startsWith('/goals/4/coordinator/messages')) return Promise.resolve(coordinatorHistory(initialMessages))
    if (url.startsWith('/goals/4/coordinator/summary')) return Promise.resolve({ summary: '', upto: 0, total: 0 })
    return Promise.reject(new Error('unexpected ' + url))
  })
  vi.mocked(streamRequest).mockResolvedValue(undefined as any)
  const wrapper = mount(CoordinatorChatPanel, {
    props: {
      goalId: 4,
      sessionId: 1,
      projectId: 7,
      sessionTitle: '与协调者对话',
      isDefault: false,
      goalMine: true,
      ...panelProps,
    },
    global: { stubs },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

async function mountDirector(props: Record<string, any> = {}) {
  const initialMessages = Array.isArray(props.initialMessages) ? props.initialMessages : []
  const panelProps: Record<string, any> = { ...props }
  delete panelProps.initialMessages
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url.startsWith('/projects/7/director/messages')) {
      return Promise.resolve({
        messages: initialMessages,
        generating: false,
        available_tools: [],
        system_prompt: '',
        agent_ready: true,
        can_send: true,
      })
    }
    return Promise.reject(new Error('unexpected ' + url))
  })
  vi.mocked(streamRequest).mockResolvedValue(undefined as any)
  const wrapper = mount(DirectorChatPanel, {
    props: { projectId: 7, ...panelProps },
    global: { stubs },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

async function mountChat(draft: any = draftDto()) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url.startsWith('/projects/chat-drafts/1')) return Promise.resolve(JSON.parse(JSON.stringify(draft)))
    return Promise.reject(new Error('unexpected ' + url))
  })
  vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
  vi.mocked(streamRequest).mockResolvedValue(undefined as any)
  const wrapper = mount(ChatView, { global: { stubs } })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

async function mountExperimentDialog(trace: any = makeTrace(), props: Record<string, any> = {}) {
  vi.mocked(api.get).mockResolvedValue(trace)
  vi.mocked(api.post).mockResolvedValue({ ok: true, seq: 9 } as any)
  vi.mocked(steerExperimentAgentMessage).mockResolvedValue({ ok: true, steered: true, seq: 9 })
  const wrapper = mount(ExperimentAgentDialog, {
    props: { modelValue: true, experimentId: 123, serial: 5, ...props },
    global: { stubs },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

async function press(target: any, key: string, extra: Record<string, any> = {}) {
  await target.trigger('keydown', { key, ...extra })
  await flushPromises()
}

beforeAll(() => {
  if (!(URL as any).createObjectURL) (URL as any).createObjectURL = vi.fn(() => 'blob:mock')
  if (!(URL as any).revokeObjectURL) (URL as any).revokeObjectURL = vi.fn()
})

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  route.params.id = '4'
  route.params.draftId = '1'
  setActivePinia(createPinia())
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
    configurable: true,
    writable: true,
    value: vi.fn(),
  })
})

afterEach(() => {
  wrappers.forEach((w) => {
    try {
      w.unmount()
    } catch {
      /* already unmounted */
    }
  })
  wrappers.length = 0
})

/* ------------------------------------------------------------------ */
/* 1. 协调者 @ 提及                                                     */
/* ------------------------------------------------------------------ */

describe('对话输入：@ 提及（协调者）', () => {
  it('输入 @ 弹出当前目标实验列表（EXP serial + 标题/类型）', async () => {
    const wrapper = await mountCoordinator({ mentionExperiments: MENTION_EXPERIMENTS })
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    await input.setValue('@')
    await flushPromises()

    expect(wrapper.find('[data-testid="chat-mention-panel"]').exists()).toBe(true)
    const items = wrapper.findAll('[data-testid="chat-mention-item"]')
    expect(items.length).toBe(2)
    expect(items[0].text()).toContain('EXP-27')
    expect(items[0].text()).toContain('学习率扫描')
    expect(items[1].text()).toContain('EXP-28')
    expect(items[1].text()).toContain('数据增强')
  })

  it('输入 @ 后按实验过滤（serial 或标题）', async () => {
    const wrapper = await mountCoordinator({ mentionExperiments: MENTION_EXPERIMENTS })
    const input = wrapper.find('[data-testid="goal-chat-input"]')

    await input.setValue('@28')
    await flushPromises()
    let items = wrapper.findAll('[data-testid="chat-mention-item"]')
    expect(items.length).toBe(1)
    expect(items[0].text()).toContain('EXP-28')

    await input.setValue('@学习')
    await flushPromises()
    items = wrapper.findAll('[data-testid="chat-mention-item"]')
    expect(items.length).toBe(1)
    expect(items[0].text()).toContain('EXP-27')
  })

  it('↑↓ + Enter 选中并插入 @EXP-28，插入后关闭候选面板', async () => {
    const wrapper = await mountCoordinator({ mentionExperiments: MENTION_EXPERIMENTS })
    const input = wrapper.find('[data-testid="goal-chat-input"]')

    await input.setValue('对比 @')
    await flushPromises()
    expect(wrapper.findAll('[data-testid="chat-mention-item"]').length).toBe(2)

    await press(input, 'ArrowDown')
    await press(input, 'Enter')

    expect((input.element as HTMLTextAreaElement).value).toBe('对比 @EXP-28')
    expect(wrapper.find('[data-testid="chat-mention-panel"]').exists()).toBe(false)
    // 选中后不会误触发发送
    expect(streamRequest).not.toHaveBeenCalled()
  })

  it('Esc 关闭 @ 提及面板且不改动已输入文本、不触发停止', async () => {
    const wrapper = await mountCoordinator({ mentionExperiments: MENTION_EXPERIMENTS })
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    await input.setValue('看看 @')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-mention-panel"]').exists()).toBe(true)

    await press(input, 'Escape')
    expect(wrapper.find('[data-testid="chat-mention-panel"]').exists()).toBe(false)
    expect((input.element as HTMLTextAreaElement).value).toBe('看看 @')
    // Esc 只关闭弹层，不打开停止弹窗
    expect(wrapper.find('[data-testid="dialog-title"]').exists()).toBe(false)
  })

  it('鼠标点击候选项也可插入提及文本', async () => {
    const wrapper = await mountCoordinator({ mentionExperiments: MENTION_EXPERIMENTS })
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    await input.setValue('@')
    await flushPromises()

    await wrapper.findAll('[data-testid="chat-mention-item"]')[0].trigger('click')
    await flushPromises()
    expect((input.element as HTMLTextAreaElement).value).toBe('@EXP-27')
  })

  it('无数据源时输入 @ 不弹提及面板', async () => {
    const wrapper = await mountCoordinator()
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    await input.setValue('@')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-mention-panel"]').exists()).toBe(false)
    expect((input.element as HTMLTextAreaElement).value).toBe('@')
  })

  it('ResearchView 将当前目标图谱实验传给协调者作为 @ 候选', async () => {
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail())
      if (url.startsWith('/goals/4/graph')) {
        return Promise.resolve({
          goal_id: 4,
          mode: 'focus',
          hist_count: 2,
          live_count: 0,
          ghost_count: 0,
          node_count: 2,
          hidden_count: 0,
          nodes: [
            { key: 'exp-12', type: 'exp', serial: 12, label: 'EXP-12', title: '基线复现', kind_name: '基线', status: 'done', status_text: '完成', primary_value: '80' },
            { key: 'exp-13', type: 'exp', serial: 13, label: 'EXP-13', title: '学习率搜索', kind_name: '调参', status: 'running', status_text: '运行中', primary_value: '' },
          ],
          edges: [],
        })
      }
      if (url.startsWith('/goals/4/coordinator/messages')) return Promise.resolve(coordinatorHistory())
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = mount(ResearchView, { global: { stubs } })
    wrappers.push(wrapper)
    await flushPromises()
    await openCoordinatorWindow(wrapper)

    const input = wrapper.find('[data-testid="goal-chat-input"]')
    expect(input.exists()).toBe(true)
    await input.setValue('@')
    await flushPromises()
    const items = wrapper.findAll('[data-testid="chat-mention-item"]')
    expect(items.length).toBe(2)
    expect(items[0].text()).toContain('EXP-12')
    expect(items[0].text()).toContain('基线复现')
    expect(items[1].text()).toContain('EXP-13')
  })
})

/* ------------------------------------------------------------------ */
/* 2. / 命令面板                                                       */
/* ------------------------------------------------------------------ */

describe('对话输入：/ 命令面板', () => {
  it('输入 / 弹出带中文说明的命令列表（含 compact/clear/export/stop/help）', async () => {
    const wrapper = await mountCoordinator()
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    await input.setValue('/')
    await flushPromises()

    expect(wrapper.find('[data-testid="chat-command-panel"]').exists()).toBe(true)
    const items = wrapper.findAll('[data-testid="chat-command-item"]')
    const text = items.map((i) => i.text()).join('\n')
    for (const name of ['/compact', '/clear', '/export', '/stop', '/help']) {
      expect(text).toContain(name)
    }
    expect(text).toContain('压缩')
    expect(text).toContain('导出')
    expect(text).toContain('清空输入框')
  })

  it('Enter 执行 /clear 清空输入框，且不发送消息', async () => {
    const wrapper = await mountCoordinator()
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    await input.setValue('/clear')
    await flushPromises()

    await press(input, 'Enter')
    expect((input.element as HTMLTextAreaElement).value).toBe('')
    expect(streamRequest).not.toHaveBeenCalled()
    expect(api.post).not.toHaveBeenCalled()
  })

  it('/compact 调用协调者流式压缩接口（mock 断言）', async () => {
    const stream = deferred<void>()
    vi.mocked(streamRequest).mockImplementation(((path: string, _body: any, cb: (ev: any) => void) => {
      cb({ type: 'compaction', manual: true, compacted: true, summary: '较早对话摘要', compression: { compacted: true } })
      cb({ type: 'compaction_done', compacted: true, continuing: false })
      cb({ type: 'done', compacted: true })
      return stream.promise
    }) as any)
    const wrapper = await mountCoordinator()
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    await input.setValue('/compact')
    await flushPromises()

    await press(input, 'Enter')
    await flushPromises()
    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect(vi.mocked(streamRequest).mock.calls[0][0]).toBe('/goals/4/coordinator/compact/stream?session_id=1')
    expect(compactCoordinator).not.toHaveBeenCalled()
    expect((input.element as HTMLTextAreaElement).value).toBe('')
    stream.resolve()
    await flushPromises()
  })

  it('/export 调用导出接口', async () => {
    vi.mocked(exportCoordinatorChat).mockResolvedValue({ filename: 'goal-4.md', content: '# 对话' } as any)
    const wrapper = await mountCoordinator({
      initialMessages: [{ id: 1, role: 'user', content: '历史问题', tools: [], created_at: '2026-12-23 10:00:00' }],
    })
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    await input.setValue('/export')
    await flushPromises()

    await press(input, 'Enter')
    expect(exportCoordinatorChat).toHaveBeenCalledWith(4, 1)
    expect((input.element as HTMLTextAreaElement).value).toBe('')
  })

  it('/help 显示命令说明面板，Esc 关闭且不发送消息', async () => {
    const wrapper = await mountCoordinator()
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    await input.setValue('/help')
    await flushPromises()

    await press(input, 'Enter')
    expect(wrapper.find('[data-testid="chat-help-panel"]').exists()).toBe(true)
    const help = wrapper.find('[data-testid="chat-help-panel"]').text()
    expect(help).toContain('/compact')
    expect(help).toContain('/clear')
    expect(help).toContain('/export')
    expect(help).toContain('/stop')
    expect(help).toContain('/help')
    expect(help).toContain('压缩')

    await press(input, 'Escape')
    expect(wrapper.find('[data-testid="chat-help-panel"]').exists()).toBe(false)
    expect(streamRequest).not.toHaveBeenCalled()
  })

  it('Esc 关闭命令面板且不发送消息、不触发停止', async () => {
    const wrapper = await mountCoordinator()
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    await input.setValue('/')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-command-panel"]').exists()).toBe(true)

    await press(input, 'Escape')
    expect(wrapper.find('[data-testid="chat-command-panel"]').exists()).toBe(false)
    expect(streamRequest).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="dialog-title"]').exists()).toBe(false)
    expect((input.element as HTMLTextAreaElement).value).toBe('/')
  })

  it('↑↓ 选择命令 + Enter 执行（/clear），鼠标点击也可执行', async () => {
    const wrapper = await mountCoordinator()
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    await input.setValue('/cle')
    await flushPromises()
    // 过滤后只剩 clear 命令
    const items = wrapper.findAll('[data-testid="chat-command-item"]')
    expect(items.length).toBe(1)
    expect(items[0].text()).toContain('/clear')

    await input.setValue('/')
    await flushPromises()
    // 第 2 项为 /clear（第 1 项为 /help）
    await press(input, 'ArrowDown')
    await press(input, 'Enter')
    expect((input.element as HTMLTextAreaElement).value).toBe('')
    expect(streamRequest).not.toHaveBeenCalled()

    await input.setValue('/help')
    await flushPromises()
    await wrapper.find('[data-testid="chat-command-item"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-help-panel"]').exists()).toBe(true)
  })
})

/* ------------------------------------------------------------------ */
/* 3. 草稿本地保留                                                      */
/* ------------------------------------------------------------------ */

describe('对话输入：草稿本地保留', () => {
  it('输入写入 localStorage，重建组件后自动恢复，清空后删除 key', async () => {
    const wrapper = await mountChat()
    const input = wrapper.find('[data-testid="chat-input"]')
    await input.setValue('还没发出去的草稿')
    await flushPromises()
    expect(localStorage.getItem('orbit.inputDraft.draft.1')).toBe('还没发出去的草稿')

    wrapper.unmount()
    wrappers.length = 0

    const again = await mountChat()
    const input2 = again.find('[data-testid="chat-input"]')
    expect((input2.element as HTMLTextAreaElement).value).toBe('还没发出去的草稿')

    await input2.setValue('')
    await flushPromises()
    expect(localStorage.getItem('orbit.inputDraft.draft.1')).toBeNull()
  })

  it('发送成功后清除草稿 key，并记录输入历史', async () => {
    const wrapper = await mountChat()
    const input = wrapper.find('[data-testid="chat-input"]')
    await input.setValue('发送后应该清掉')
    await flushPromises()
    expect(localStorage.getItem('orbit.inputDraft.draft.1')).toBe('发送后应该清掉')

    await press(input, 'Enter')
    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect(localStorage.getItem('orbit.inputDraft.draft.1')).toBeNull()
    expect(localStorage.getItem('orbit.inputDraft.draft.1')).toBeNull()
    expect(localStorage.getItem('orbit.inputHistory.draft.1')).toContain('发送后应该清掉')
  })

  it('DirectorChatPanel 草稿按项目 id 隔离并恢复', async () => {
    const first = await mountDirector()
    const input = first.find('[data-testid="director-chat-input"]')
    await input.setValue('模型训练专家对话草稿')
    await flushPromises()
    expect(localStorage.getItem('orbit.inputDraft.director.7')).toBe('模型训练专家对话草稿')
    first.unmount()
    wrappers.length = 0

    const second = await mountDirector()
    expect((second.find('[data-testid="director-chat-input"]').element as HTMLTextAreaElement).value).toBe('模型训练专家对话草稿')
  })

  it('ExperimentAgentDialog 草稿按实验 id 保存并恢复', async () => {
    const first = await mountExperimentDialog()
    const input = first.find('[data-testid="exp-agent-input"]')
    await input.setValue('执行者 Agent 草稿')
    await flushPromises()
    expect(localStorage.getItem('orbit.inputDraft.experiment.123')).toBe('执行者 Agent 草稿')
    first.unmount()
    wrappers.length = 0

    const second = await mountExperimentDialog()
    expect((second.find('[data-testid="exp-agent-input"]').element as HTMLTextAreaElement).value).toBe('执行者 Agent 草稿')
  })
})

/* ------------------------------------------------------------------ */
/* 4. 输入历史                                                          */
/* ------------------------------------------------------------------ */

describe('对话输入：输入历史（↑↓ / Esc）', () => {
  async function sendCoordinatorText(wrapper: any, text: string) {
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    await input.setValue(text)
    await flushPromises()
    await press(input, 'Enter')
    expect(streamRequest).toHaveBeenCalled()
  }

  it('↑ 召回最近发送消息、再 ↑ 更早；↓ 前进并恢复未发送草稿', async () => {
    const wrapper = await mountCoordinator()
    await sendCoordinatorText(wrapper, '第一条消息')
    await sendCoordinatorText(wrapper, '第二条消息')
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    expect(localStorage.getItem('orbit.inputHistory.coordinator.4.1')).toContain('第二条消息')

    await input.setValue('正在写的草稿')
    await flushPromises()
    await press(input, 'ArrowUp')
    expect((input.element as HTMLTextAreaElement).value).toBe('第二条消息')

    await press(input, 'ArrowUp')
    expect((input.element as HTMLTextAreaElement).value).toBe('第一条消息')

    await press(input, 'ArrowDown')
    expect((input.element as HTMLTextAreaElement).value).toBe('第二条消息')

    await press(input, 'ArrowDown')
    expect((input.element as HTMLTextAreaElement).value).toBe('正在写的草稿')
  })

  it('历史模式中按 Esc 退出并恢复草稿，不触发停止也不发送', async () => {
    const wrapper = await mountCoordinator()
    await sendCoordinatorText(wrapper, '历史消息')
    const input = wrapper.find('[data-testid="goal-chat-input"]')
    await input.setValue('临时输入')
    await flushPromises()

    await press(input, 'ArrowUp')
    expect((input.element as HTMLTextAreaElement).value).toBe('历史消息')

    const callsBefore = vi.mocked(streamRequest).mock.calls.length
    await press(input, 'Escape')
    expect((input.element as HTMLTextAreaElement).value).toBe('临时输入')
    expect(vi.mocked(streamRequest).mock.calls.length).toBe(callsBefore)
    expect(ElMessage.info).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="dialog-title"]').exists()).toBe(false)
  })

  it('ExperimentAgentDialog 发送成功后记录历史，↑ 可召回', async () => {
    const wrapper = await mountExperimentDialog()
    const input = wrapper.find('[data-testid="exp-agent-input"]')
    await input.setValue('先检查训练日志')
    await flushPromises()
    await press(input, 'Enter')

    expect(steerExperimentAgentMessage).toHaveBeenCalledWith(123, { text: '先检查训练日志' })
    expect(api.post).not.toHaveBeenCalledWith('/experiments/123/agent-messages', expect.anything())
    expect(localStorage.getItem('orbit.inputHistory.experiment.123')).toContain('先检查训练日志')

    await press(input, 'ArrowUp')
    expect((input.element as HTMLTextAreaElement).value).toBe('先检查训练日志')
  })
})

/* ------------------------------------------------------------------ */
/* 5. Esc 停止                                                         */
/* ------------------------------------------------------------------ */

describe('对话输入：Esc 停止', () => {
  it('ChatView 生成中按 Esc 触发停止接口，且不会把输入内容发送出去', async () => {
    const stream = deferred<void>()
    const wrapper = await mountChat()
    vi.mocked(streamRequest).mockReturnValue(stream.promise as any)
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: true } as any)
    const input = wrapper.find('[data-testid="chat-input"]')

    await input.setValue('第一条')
    await flushPromises()
    await press(input, 'Enter')
    expect(streamRequest).toHaveBeenCalledTimes(1)

    await input.setValue('正在输入但尚未发送')
    await flushPromises()
    await press(input, 'Escape')

    expect(api.post).toHaveBeenCalledWith('/projects/chat-drafts/1/stop', {
      reason_code: 'other',
      reason_label: '用户主动停止',
      note: '',
    })
    // Esc 不会触发新的发送
    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect((input.element as HTMLTextAreaElement).value).toBe('正在输入但尚未发送')

    stream.resolve()
    await flushPromises()
  })

  it('ChatView 停止接口 404 时优雅降级：提示暂不支持停止且保持生成态', async () => {
    const stream = deferred<void>()
    const wrapper = await mountChat()
    vi.mocked(streamRequest).mockReturnValue(stream.promise as any)
    vi.mocked(api.post).mockRejectedValue(Object.assign(new Error('Not Found'), { status: 404 }))
    const input = wrapper.find('[data-testid="chat-input"]')

    await input.setValue('先发一条')
    await flushPromises()
    await press(input, 'Enter')
    await input.setValue('草稿保留')
    await flushPromises()
    await press(input, 'Escape')

    expect(ElMessage.warning).toHaveBeenCalledWith('当前对话暂不支持停止')
    expect(wrapper.find('[data-testid="chat-streaming"]').exists()).toBe(true)
    expect((input.element as HTMLTextAreaElement).value).toBe('草稿保留')
    expect(streamRequest).toHaveBeenCalledTimes(1)

    stream.resolve()
    await flushPromises()
  })

  it('DirectorChatPanel 流式中按 Esc 调用 director-chat/stop 且不发送', async () => {
    const stream = deferred<void>()
    const wrapper = await mountDirector()
    vi.mocked(streamRequest).mockReturnValue(stream.promise as any)
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: true } as any)
    const input = wrapper.find('[data-testid="director-chat-input"]')

    await input.setValue('分析停滞原因')
    await flushPromises()
    await press(input, 'Enter')
    expect(streamRequest).toHaveBeenCalledTimes(1)

    await press(input, 'Escape')
    expect(api.post).toHaveBeenCalledWith('/projects/7/director-chat/stop', {
      reason_code: 'other',
      reason_label: '用户主动停止',
      note: '',
    })
    expect(streamRequest).toHaveBeenCalledTimes(1)

    stream.resolve()
    await flushPromises()
  })

  it('协调者生成中按 Esc 弹出停止原因确认框（复用现有停止流程）', async () => {
    const stream = deferred<void>()
    const wrapper = await mountCoordinator()
    vi.mocked(streamRequest).mockReturnValue(stream.promise as any)
    const input = wrapper.find('[data-testid="goal-chat-input"]')

    await input.setValue('看看进展')
    await flushPromises()
    await press(input, 'Enter')
    expect(streamRequest).toHaveBeenCalledTimes(1)

    await press(input, 'Escape')
    const title = wrapper.find('[data-testid="dialog-title"]')
    expect(title.exists()).toBe(true)
    expect(title.text()).toContain('停止协调者')
    expect(streamRequest).toHaveBeenCalledTimes(1)

    stream.resolve()
    await flushPromises()
  })

  it('输入法组合中（isComposing）不处理 Esc/Enter：既不发送也不触发停止', async () => {
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: true } as any)
    const wrapper = await mountChat()
    const input = wrapper.find('[data-testid="chat-input"]')

    await input.setValue('中文输入中')
    await flushPromises()
    await input.trigger('keydown', { key: 'Enter', isComposing: true })
    await input.trigger('keydown', { key: 'Escape', isComposing: true })
    await flushPromises()
    expect(streamRequest).not.toHaveBeenCalled()
    expect(api.post).not.toHaveBeenCalled()
  })
})

/* ------------------------------------------------------------------ */
/* 6. 其他面板接入                                                      */
/* ------------------------------------------------------------------ */

describe('对话输入：其他面板接入', () => {
  it('DirectorChatPanel：输入 @ 不弹提及面板；/ 弹出命令；/compact 调用 compactDirector', async () => {
    vi.mocked(compactDirector).mockResolvedValue({ compression: { compacted: true } } as any)
    const wrapper = await mountDirector()
    const input = wrapper.find('[data-testid="director-chat-input"]')

    await input.setValue('@')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-mention-panel"]').exists()).toBe(false)

    await input.setValue('/compact')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-command-panel"]').exists()).toBe(true)
    await press(input, 'Enter')
    expect(compactDirector).toHaveBeenCalledWith(7)
    expect((input.element as HTMLTextAreaElement).value).toBe('')
  })

  it('DirectorChatPanel：/export 调用 exportDirectorChat；/clear 清空输入', async () => {
    vi.mocked(exportDirectorChat).mockResolvedValue({ filename: 'p7.md', content: '# 模型训练专家对话' } as any)
    const wrapper = await mountDirector({
      initialMessages: [{ id: 1, role: 'user', content: '模型训练专家历史问题', tools: [], created_at: '2026-12-23 10:00:00' }],
    })
    const input = wrapper.find('[data-testid="director-chat-input"]')

    await input.setValue('/export')
    await flushPromises()
    await press(input, 'Enter')
    expect(exportDirectorChat).toHaveBeenCalledWith(7)

    await input.setValue('/clear')
    await flushPromises()
    await press(input, 'Enter')
    expect((input.element as HTMLTextAreaElement).value).toBe('')
  })

  it('ExperimentAgentDialog：输入 @ 列出当前实验并可插入；/compact 调用压缩请求', async () => {
    vi.mocked(requestExperimentAgentCompact).mockResolvedValue({ ok: true, queued: true, seq: 9 } as any)
    const wrapper = await mountExperimentDialog()
    const input = wrapper.find('[data-testid="exp-agent-input"]')

    await input.setValue('@')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-mention-panel"]').exists()).toBe(true)
    const items = wrapper.findAll('[data-testid="chat-mention-item"]')
    expect(items.length).toBe(1)
    expect(items[0].text()).toContain('EXP-5')
    await press(input, 'Enter')
    expect((input.element as HTMLTextAreaElement).value).toBe('@EXP-5')

    await input.setValue('/compact')
    await flushPromises()
    await press(input, 'Enter')
    expect(requestExperimentAgentCompact).toHaveBeenCalledWith(123)
  })

  it('ExperimentAgentDialog：Shift+Enter 不发送、保留换行', async () => {
    const wrapper = await mountExperimentDialog()
    const input = wrapper.find('[data-testid="exp-agent-input"]')
    await input.setValue('第一行')
    await flushPromises()
    await press(input, 'Enter', { shiftKey: true })
    expect(api.post).not.toHaveBeenCalled()
  })
})
