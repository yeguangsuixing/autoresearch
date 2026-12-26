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
  exportCoordinatorChat: vi.fn(),
  exportDirectorChat: vi.fn(),
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
  getGoalHypotheses: vi.fn().mockResolvedValue({ hypotheses: [], counts: { total: 0, open: 0, testing: 0, supported: 0, refuted: 0, inconclusive: 0, dropped: 0 } }),
  concludeGoalHypothesis: vi.fn(),
  ApiError: class ApiError extends Error {
    status: number
    detail: any
    constructor(status: number, detail: any) {
      super(typeof detail === 'string' ? detail : JSON.stringify(detail))
      this.status = status
      this.detail = detail
    }
  },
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

import { ElMessage } from 'element-plus/es/components/message/index'
import { ApiError, api, exportCoordinatorChat, exportDirectorChat } from '../src/api/client'
import { downloadTextFile, sanitizeFilename } from '../src/utils/download'
import ResearchView from '../src/views/ResearchView.vue'
import DirectorChatPanel from '../src/components/DirectorChatPanel.vue'

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function readBlob(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(blob)
  })
}

let createObjectURLSpy: ReturnType<typeof vi.fn>
let revokeObjectURLSpy: ReturnType<typeof vi.fn>
let clickSpy: ReturnType<typeof vi.spyOn>
let clickedDownload: string[] = []

beforeEach(() => {
  vi.clearAllMocks()
  clickedDownload = []
  createObjectURLSpy = vi.fn(() => 'blob:chat-export-1')
  revokeObjectURLSpy = vi.fn()
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: createObjectURLSpy })
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: revokeObjectURLSpy })
  clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    clickedDownload.push(this.download)
  })
  route.params.id = '4'
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
})

afterEach(() => {
  vi.useRealTimers()
  clickSpy.mockRestore()
})

describe('downloadTextFile 下载工具', () => {
  it('创建 Blob（内容与类型）、生成 ObjectURL、点击临时 a[download] 并 revoke', async () => {
    downloadTextFile('对话导出.md', '# 标题\n内容')

    expect(createObjectURLSpy).toHaveBeenCalledTimes(1)
    const blob = createObjectURLSpy.mock.calls[0][0] as Blob
    expect(blob).toBeInstanceOf(Blob)
    expect(blob.type).toBe('text/markdown;charset=utf-8')
    expect(await readBlob(blob)).toBe('# 标题\n内容')

    expect(clickSpy).toHaveBeenCalledTimes(1)
    expect(clickedDownload).toEqual(['对话导出.md'])
    expect(revokeObjectURLSpy).toHaveBeenCalledWith('blob:chat-export-1')
    // 临时节点已清理
    expect(document.querySelectorAll('a[download]').length).toBe(0)
  })

  it('支持自定义 MIME 类型', async () => {
    downloadTextFile('a.txt', 'plain', 'text/plain;charset=utf-8')
    const blob = createObjectURLSpy.mock.calls[0][0] as Blob
    expect(blob.type).toBe('text/plain;charset=utf-8')
    expect(await readBlob(blob)).toBe('plain')
  })

  it('点击抛错时仍移除临时节点并 revoke', () => {
    clickSpy.mockImplementation(() => {
      throw new Error('click failed')
    })
    expect(() => downloadTextFile('x.md', 'x')).toThrow('click failed')
    expect(revokeObjectURLSpy).toHaveBeenCalledTimes(1)
    expect(document.querySelectorAll('a[download]').length).toBe(0)
  })

  it('sanitizeFilename 去掉路径与非法字符，空名回退默认名', () => {
    expect(sanitizeFilename('../../etc/passwd.md')).toBe('passwd.md')
    expect(sanitizeFilename('C:\\Users\\a\\report.md')).toBe('report.md')
    expect(sanitizeFilename('对话:why?.md')).toBe('对话_why_.md')
    expect(sanitizeFilename('', 'fallback.md')).toBe('fallback.md')
    expect(sanitizeFilename('   ', 'fallback.md')).toBe('fallback.md')
    expect(sanitizeFilename('..', 'fallback.md')).toBe('fallback.md')
    expect(sanitizeFilename('///', 'fallback.md')).toBe('fallback.md')
  })

  it('downloadTextFile 清洗文件名并在空名时回退默认名', () => {
    downloadTextFile('../dir/ok.md', 'x')
    expect(clickedDownload[0]).toBe('ok.md')
    downloadTextFile('', 'x')
    expect(clickedDownload[1]).toBe('conversation.md')
    downloadTextFile('   ', 'x')
    expect(clickedDownload[2]).toBe('conversation.md')
    downloadTextFile('..', 'x')
    expect(clickedDownload[3]).toBe('conversation.md')
  })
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
  'el-dialog': true,
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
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

function graphData(): any {
  return { goal_id: 4, mode: 'focus', hist_count: 0, live_count: 0, ghost_count: 0, node_count: 0, hidden_count: 0, nodes: [], edges: [] }
}

function coordinatorMessages(): any[] {
  return [
    { id: 1, role: 'user', content: '现在进展如何？', tools: [], created_at: '2026-12-23 10:00:00' },
    { id: 2, role: 'assistant', content: '进展顺利，准确率提升到 91%。', tools: [], created_at: '2026-12-23 10:01:00' },
  ]
}

function chatHistory(messages: any[]) {
  return { messages, notices: [], agent_ready: true }
}

function mockResearchApi(historyHandler: () => Promise<any>) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
    if (url === '/goals/4/coordinator/messages') return historyHandler()
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
}

async function mountResearch() {
  const wrapper = mount(ResearchView, { global: { stubs } })
  await flushPromises()
  await openCoordinatorWindow(wrapper)
  return wrapper
}

function exportResult(overrides: Record<string, any> = {}): any {
  return { filename: 'goal-4-coordinator-chat.md', content: '# 协调者对话\n\n- 消息 1', format: 'markdown', message_count: 2, ...overrides }
}

describe('协调者对话导出（ResearchView）', () => {
  it('空对话时导出按钮禁用；有消息时可点击', async () => {
    mockResearchApi(() => Promise.resolve(chatHistory([])))
    const empty = await mountResearch()
    await flushPromises()
    const emptyBtn = empty.find('[data-testid="goal-chat-export"]')
    expect(emptyBtn.exists()).toBe(true)
    expect(emptyBtn.attributes('disabled')).toBeDefined()
    expect(emptyBtn.text()).toContain('导出')
    empty.unmount()

    mockResearchApi(() => Promise.resolve(chatHistory(coordinatorMessages())))
    const wrapper = await mountResearch()
    await flushPromises()
    const btn = wrapper.find('[data-testid="goal-chat-export"]')
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.attributes('title')).toContain('Markdown')
    wrapper.unmount()
  })

  it('点击成功：调用 exportCoordinatorChat(goalId)、下载文件并提示成功，保留消息与搜索状态', async () => {
    mockResearchApi(() => Promise.resolve(chatHistory(coordinatorMessages())))
    vi.mocked(exportCoordinatorChat).mockResolvedValue(exportResult())
    const wrapper = await mountResearch()
    await flushPromises()
    await wrapper.find('[data-testid="goal-chat-search-toggle"]').trigger('click')

    const searchInput = wrapper.find('[data-testid="goal-chat-search-input"]')
    await searchInput.setValue('进展')

    await wrapper.find('[data-testid="goal-chat-export"]').trigger('click')
    await flushPromises()

    expect(exportCoordinatorChat).toHaveBeenCalledTimes(1)
    expect(exportCoordinatorChat).toHaveBeenCalledWith(4)
    expect(clickedDownload).toEqual(['goal-4-coordinator-chat.md'])
    const blob = createObjectURLSpy.mock.calls[0][0] as Blob
    expect(await readBlob(blob)).toBe('# 协调者对话\n\n- 消息 1')
    expect(revokeObjectURLSpy).toHaveBeenCalledWith('blob:chat-export-1')
    expect(ElMessage.success).toHaveBeenCalledWith('已导出对话')
    expect(wrapper.find('[data-testid="goal-chat-export-error"]').exists()).toBe(false)
    // 消息与搜索输入保持不变
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]')).toHaveLength(2)
    expect(wrapper.find('[data-testid="goal-chat-search-input"]').element).toBe(searchInput.element)
    expect((wrapper.find('[data-testid="goal-chat-search-input"]').element as HTMLInputElement).value).toBe('进展')
    wrapper.unmount()
  })

  it('后端未返回文件名时使用默认文件名', async () => {
    mockResearchApi(() => Promise.resolve(chatHistory(coordinatorMessages())))
    vi.mocked(exportCoordinatorChat).mockResolvedValue(exportResult({ filename: '' }))
    const wrapper = await mountResearch()
    await flushPromises()
    await wrapper.find('[data-testid="goal-chat-export"]').trigger('click')
    await flushPromises()
    expect(clickedDownload).toEqual(['goal-4-coordinator-chat.md'])
    wrapper.unmount()
  })

  it('失败（500/403/网络错误与 detail）显示错误条，不下载不提示成功', async () => {
    mockResearchApi(() => Promise.resolve(chatHistory(coordinatorMessages())))
    vi.mocked(exportCoordinatorChat).mockRejectedValueOnce(new ApiError(403, '仅目标创建者可导出对话'))
    const wrapper = await mountResearch()
    await flushPromises()
    await wrapper.find('[data-testid="goal-chat-export"]').trigger('click')
    await flushPromises()
    const err = wrapper.find('[data-testid="goal-chat-export-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('仅目标创建者可导出对话')
    expect(clickedDownload).toEqual([])
    expect(ElMessage.success).not.toHaveBeenCalled()
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]')).toHaveLength(2)

    vi.mocked(exportCoordinatorChat).mockRejectedValueOnce(new Error('网络错误'))
    await wrapper.find('[data-testid="goal-chat-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-export-error"]').text()).toContain('网络错误')
    wrapper.unmount()
  })

  it('导出中禁用按钮并显示「导出中…」，防止重复点击', async () => {
    mockResearchApi(() => Promise.resolve(chatHistory(coordinatorMessages())))
    const pending = deferred<any>()
    vi.mocked(exportCoordinatorChat).mockReturnValue(pending.promise)
    const wrapper = await mountResearch()
    await flushPromises()

    const btn = wrapper.find('[data-testid="goal-chat-export"]')
    await btn.trigger('click')
    await flushPromises()
    expect(exportCoordinatorChat).toHaveBeenCalledTimes(1)
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.text()).toContain('导出中…')
    await btn.trigger('click')
    await flushPromises()
    expect(exportCoordinatorChat).toHaveBeenCalledTimes(1)

    pending.resolve(exportResult())
    await flushPromises()
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toContain('导出对话')
    expect(clickedDownload).toEqual(['goal-4-coordinator-chat.md'])
    wrapper.unmount()
  })
})

function directorHistory(overrides: Record<string, any> = {}): any {
  return {
    messages: [
      { id: 1, role: 'user', content: '项目为什么连续停滞？', tools: [], created_at: '2026-12-23 10:00:00' },
      { id: 2, role: 'assistant', content: '我查看了最近十次实验与当前战略。', tools: [], created_at: '2026-12-23 10:01:00' },
    ],
    generating: false,
    available_tools: [],
    system_prompt: '',
    agent_ready: true,
    can_send: true,
    ...overrides,
  }
}

function mountPanel(projectId = 7, extra: Record<string, any> = {}) {
  return mount(DirectorChatPanel, {
    props: { projectId, ...extra },
    global: { stubs: { teleport: true } },
  })
}

describe('模型训练专家对话导出（DirectorChatPanel）', () => {
  it('成功：调用 exportDirectorChat(projectId)、下载并提示，保留消息', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory())
    vi.mocked(exportDirectorChat).mockResolvedValue(exportResult({ filename: 'project-7-director-chat.md', content: '# 模型训练专家对话' }))
    const wrapper = mountPanel(7)
    await flushPromises()

    const btn = wrapper.find('[data-testid="director-chat-export"]')
    expect(btn.exists()).toBe(true)
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.attributes('title')).toContain('Markdown')

    await btn.trigger('click')
    await flushPromises()

    expect(exportDirectorChat).toHaveBeenCalledTimes(1)
    expect(exportDirectorChat).toHaveBeenCalledWith(7)
    expect(clickedDownload).toEqual(['project-7-director-chat.md'])
    const blob = createObjectURLSpy.mock.calls[0][0] as Blob
    expect(await readBlob(blob)).toBe('# 模型训练专家对话')
    expect(revokeObjectURLSpy).toHaveBeenCalledWith('blob:chat-export-1')
    expect(ElMessage.success).toHaveBeenCalledWith('已导出对话')
    expect(wrapper.find('[data-testid="director-chat-export-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="director-chat-msg"]')).toHaveLength(2)
    wrapper.unmount()
  })

  it('无权限（can_send=false）或无项目时按钮禁用且不触发导出', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory({ can_send: false }))
    const readonly = mountPanel(7)
    await flushPromises()
    const readonlyBtn = readonly.find('[data-testid="director-chat-export"]')
    expect(readonlyBtn.attributes('disabled')).toBeDefined()
    await readonlyBtn.trigger('click')
    await flushPromises()
    expect(exportDirectorChat).not.toHaveBeenCalled()
    readonly.unmount()

    vi.mocked(api.get).mockResolvedValue(directorHistory())
    const noProject = mountPanel(0)
    await flushPromises()
    const noProjectBtn = noProject.find('[data-testid="director-chat-export"]')
    expect(noProjectBtn.attributes('disabled')).toBeDefined()
    await noProjectBtn.trigger('click')
    await flushPromises()
    expect(exportDirectorChat).not.toHaveBeenCalled()
    noProject.unmount()
  })

  it('空对话时禁用', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory({ messages: [] }))
    const wrapper = mountPanel(7)
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-export"]').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('失败显示 director-chat-export-error（含 403 detail）', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory())
    vi.mocked(exportDirectorChat).mockRejectedValueOnce(new ApiError(403, '仅项目创建者可导出对话'))
    const wrapper = mountPanel(7)
    await flushPromises()
    await wrapper.find('[data-testid="director-chat-export"]').trigger('click')
    await flushPromises()
    const err = wrapper.find('[data-testid="director-chat-export-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('仅项目创建者可导出对话')
    expect(clickedDownload).toEqual([])
    expect(wrapper.findAll('[data-testid="director-chat-msg"]')).toHaveLength(2)

    vi.mocked(exportDirectorChat).mockRejectedValueOnce(new ApiError(404, '项目不存在'))
    await wrapper.find('[data-testid="director-chat-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="director-chat-export-error"]').text()).toContain('项目不存在')
    wrapper.unmount()
  })

  it('导出中禁用防重复点击，完成后恢复', async () => {
    vi.mocked(api.get).mockResolvedValue(directorHistory())
    const pending = deferred<any>()
    vi.mocked(exportDirectorChat).mockReturnValue(pending.promise)
    const wrapper = mountPanel(7)
    await flushPromises()

    const btn = wrapper.find('[data-testid="director-chat-export"]')
    await btn.trigger('click')
    await flushPromises()
    expect(exportDirectorChat).toHaveBeenCalledTimes(1)
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.text()).toContain('导出中…')
    await btn.trigger('click')
    await flushPromises()
    expect(exportDirectorChat).toHaveBeenCalledTimes(1)

    pending.resolve(exportResult({ filename: '' }))
    await flushPromises()
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(clickedDownload).toEqual(['project-7-director-chat.md'])
    wrapper.unmount()
  })
})
