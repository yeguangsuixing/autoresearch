import { flushPromises, mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h, reactive } from 'vue'

vi.mock('../src/api/client', async () =>
  (await import('./helpers/mockApiClient')).apiClientMock({
    getGoalHypotheses: vi.fn().mockResolvedValue({ hypotheses: [], counts: { total: 0, open: 0, testing: 0, supported: 0, refuted: 0, inconclusive: 0, dropped: 0 } }),
    apiErrorDetail: vi.fn((e: any, fallback = '操作失败') => {
      const detail = e && typeof e === 'object' ? e.detail : null
      if (typeof detail === 'string' && detail.trim()) return detail.trim()
      if (typeof e === 'string' && e.trim()) return e
      if (e instanceof Error && e.message) return e.message
      return fallback
    }),
  }),
)

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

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
  listTrainingEnvs,
  releaseUploadBlobUrl,
  resolveUploadBlobUrl,
  steerCoordinatorMessage,
  steerExperimentAgentMessage,
  stopExperimentAgent,
  streamGet,
  streamRequest,
  uploadChatFile,
} from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
import type { ChatAttachment, ExperimentAgentTrace } from '../src/api/types'
import ChatView from '../src/views/ChatView.vue'
import DirectorChatPanel from '../src/components/DirectorChatPanel.vue'
import CoordinatorChatPanel from '../src/components/CoordinatorChatPanel.vue'
import ExperimentAgentDialog from '../src/components/ExperimentAgentDialog.vue'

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
  ContextMeter: true,
  LlmRequestDialog: true,
  AskDetail: true,
  DatasetEditorDialog: true,
  ToolList: true,
  teleport: true,
  'el-dialog': ElDialogStub,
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

function imageAtt(id: number, filename = `img-${id}.png`): ChatAttachment {
  return { id, filename, mime: 'image/png', size: 64, url: `/api/v1/uploads/${id}`, kind: 'image' }
}

function textAtt(id: number, filename = `notes-${id}.md`): ChatAttachment {
  return { id, filename, mime: 'text/markdown', size: 32, url: `/api/v1/uploads/${id}`, kind: 'text' }
}

function makeFile(name: string, type = 'image/png', content = 'x'): File {
  return new File([content], name, { type })
}

function errWithStatus(status: number, detail: string): any {
  const e: any = new Error(detail)
  e.status = status
  e.detail = detail
  return e
}

/* ---------------- fixtures ---------------- */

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

function directorHistory(messages: any[] = []): any {
  return {
    messages,
    generating: false,
    available_tools: [],
    system_prompt: '',
    agent_ready: true,
    can_send: true,
  }
}

function coordinatorHistory(messages: any[] = []): any {
  return { messages, notices: [], agent_ready: true }
}

function makeTrace(overrides: Record<string, any> = {}): ExperimentAgentTrace {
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
  } as ExperimentAgentTrace
}

/* ---------------- mutable state per mount ---------------- */

let chatDraft: any = draftDto()
let directorMessages: any[] = []
let coordinatorMessages: any[] = []
let experimentTrace: ExperimentAgentTrace = makeTrace()

async function mountChat(draft: any = draftDto(), extraStubs: Record<string, any> = {}) {
  chatDraft = JSON.parse(JSON.stringify(draft))
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url.startsWith('/projects/chat-drafts/1')) return Promise.resolve(JSON.parse(JSON.stringify(chatDraft)))
    return Promise.reject(new Error('unexpected ' + url))
  })
  vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
  const wrapper = mount(ChatView, { global: { stubs: { ...stubs, ...extraStubs } } })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

async function mountDirector(messages: any[] = directorMessages, extraStubs: Record<string, any> = {}) {
  directorMessages = JSON.parse(JSON.stringify(messages))
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url.startsWith('/projects/7/director/messages')) {
      return Promise.resolve({ ...directorHistory(JSON.parse(JSON.stringify(directorMessages))) })
    }
    return Promise.reject(new Error('unexpected ' + url))
  })
  const wrapper = mount(DirectorChatPanel, { props: { projectId: 7 }, global: { stubs: { ...stubs, ...extraStubs } } })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

async function mountCoordinator(messages: any[] = coordinatorMessages, extraStubs: Record<string, any> = {}) {
  coordinatorMessages = JSON.parse(JSON.stringify(messages))
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url.startsWith('/goals/4/coordinator/messages')) {
      return Promise.resolve(coordinatorHistory(JSON.parse(JSON.stringify(coordinatorMessages))))
    }
    if (url.startsWith('/goals/4/coordinator/summary')) {
      return Promise.resolve({ has_summary: false, summary: '', covered_id: null, model: '', updated_at: null, summary_tokens: 0 })
    }
    return Promise.reject(new Error('unexpected ' + url))
  })
  const wrapper = mount(CoordinatorChatPanel, {
    props: { goalId: 4, sessionId: 1, projectId: 7, sessionTitle: '与协调者对话', isDefault: false, goalMine: true },
    global: { stubs: { ...stubs, ...extraStubs } },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

async function mountExperiment(trace: ExperimentAgentTrace = makeTrace()) {
  experimentTrace = JSON.parse(JSON.stringify(trace))
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url.startsWith('/experiments/123/agent-trace')) return Promise.resolve(JSON.parse(JSON.stringify(experimentTrace)))
    return Promise.reject(new Error('unexpected ' + url))
  })
  const wrapper = mount(ExperimentAgentDialog, {
    props: { modelValue: true, experimentId: 123, serial: 5 },
    global: { stubs },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

async function pickFiles(input: any, files: File[]) {
  Object.defineProperty(input.element, 'files', { value: files, configurable: true })
  await input.trigger('change')
  await flushPromises()
}

function dispatchPaste(target: Element, files: File[]) {
  const ev = new Event('paste', { bubbles: true, cancelable: true })
  Object.defineProperty(ev, 'clipboardData', { value: { files } })
  target.dispatchEvent(ev)
}

function dispatchDrop(target: Element, files: File[]) {
  const ev = new Event('drop', { bubbles: true, cancelable: true })
  Object.defineProperty(ev, 'dataTransfer', { value: { files, types: ['Files'] } })
  target.dispatchEvent(ev)
}

function streamCapture() {
  const stream = deferred<void>()
  let onEvent: ((ev: any) => void) | null = null
  vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
    onEvent = cb
    return stream.promise
  }) as any)
  return { stream, emit: (ev: any) => onEvent && onEvent(ev) }
}

beforeAll(() => {
  if (!(URL as any).createObjectURL) (URL as any).createObjectURL = vi.fn(() => 'blob:mock')
  if (!(URL as any).revokeObjectURL) (URL as any).revokeObjectURL = vi.fn()
})

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  localStorage.clear()
  route.params.id = '4'
  route.params.draftId = '1'
  vi.mocked(streamRequest).mockReset().mockResolvedValue(undefined as any)
  vi.mocked(streamGet).mockReset().mockResolvedValue(undefined as any)
  vi.mocked(api.get).mockReset()
  vi.mocked(api.post).mockReset().mockResolvedValue({ ok: true, active: true } as any)
  vi.mocked(steerCoordinatorMessage).mockReset().mockResolvedValue({ ok: true, steered: true, active: true, message_id: 0, session_id: 1, queued: true })
  vi.mocked(api.del).mockReset().mockResolvedValue({ ok: true, cancelled: true, status: 'cancelled' } as any)
  vi.mocked(uploadChatFile).mockReset()
  vi.mocked(resolveUploadBlobUrl).mockReset().mockImplementation((att: any) => Promise.resolve(`blob:${att && typeof att === 'object' ? att.id : att}`))
  vi.mocked(releaseUploadBlobUrl).mockReset()
  vi.mocked(stopExperimentAgent).mockReset()
})

afterEach(() => {
  vi.useRealTimers()
  wrappers.splice(0).forEach((w) => {
    try {
      w.unmount()
    } catch {
      /* already unmounted */
    }
  })
})

/* ================================================================== */
/* A. 停止按钮                                                         */
/* ================================================================== */

describe('A. 停止按钮（草稿 / 模型训练专家 / 执行者 Agent）', () => {
  it('草稿生成中显示 btn-stop-chat；点击调用 stop，按钮变「停止中…」禁用，done 后恢复', async () => {
    const { stream, emit } = streamCapture()
    vi.mocked(api.post).mockImplementation(((url: string) => {
      if (url === '/projects/chat-drafts/1/stop') return Promise.resolve({ ok: true, active: true, stopping: true })
      return Promise.resolve({ ok: true, active: true, queued: 1 })
    }) as any)
    const wrapper = await mountChat()
    expect(wrapper.find('[data-testid="btn-stop-chat"]').exists()).toBe(false)

    await wrapper.find('[data-testid="chat-input"]').setValue('第一条')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-streaming"]').exists()).toBe(true)

    const stop = wrapper.find('[data-testid="btn-stop-chat"]')
    expect(stop.exists()).toBe(true)
    expect(stop.text()).toBe('停止')
    await stop.trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith('/projects/chat-drafts/1/stop', {
      reason_code: 'other',
      reason_label: '用户主动停止',
      note: '',
    })
    const stopping = wrapper.find('[data-testid="btn-stop-chat"]')
    expect(stopping.text()).toBe('停止中…')
    expect(stopping.attributes('disabled')).toBeDefined()

    emit({ type: 'done' })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="btn-stop-chat"]').exists()).toBe(false)
  })

  it('草稿非生成中不显示停止按钮；draft.generating=true 时（重连后台回合）显示', async () => {
    const idle = await mountChat()
    expect(idle.find('[data-testid="btn-stop-chat"]').exists()).toBe(false)
    idle.unmount()

    const reconnect = deferred<void>()
    vi.mocked(streamGet).mockReturnValue(reconnect.promise as any)
    const wrapper = await mountChat(draftDto({ generating: true }))
    expect(wrapper.find('[data-testid="btn-stop-chat"]').exists()).toBe(true)
    reconnect.resolve()
    await flushPromises()
  })

  it('草稿 stop 返回 active=false 时提示「当前没有进行中的回合」且不进入停止中', async () => {
    const { stream } = streamCapture()
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: false } as any)
    const wrapper = await mountChat()
    await wrapper.find('[data-testid="chat-input"]').setValue('第一条')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()

    await wrapper.find('[data-testid="btn-stop-chat"]').trigger('click')
    await flushPromises()
    expect(ElMessage.info).toHaveBeenCalledWith('当前没有进行中的回合')
    expect(wrapper.find('[data-testid="btn-stop-chat"]').text()).toBe('停止')
    expect(wrapper.find('[data-testid="btn-stop-chat"]').attributes('disabled')).toBeUndefined()
    stream.resolve()
    await flushPromises()
  })

  it('模型训练专家流式中显示 btn-stop-director；点击调用 stop，按钮「停止中…」禁用，done 后恢复', async () => {
    const { stream, emit } = streamCapture()
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: true, stopping: true } as any)
    const wrapper = await mountDirector([])
    expect(wrapper.find('[data-testid="btn-stop-director"]').exists()).toBe(false)

    await wrapper.find('[data-testid="director-chat-input"]').setValue('分析停滞原因')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="dir-chat-streaming"], [data-testid="director-chat-streaming"]').exists()).toBe(true)

    const stop = wrapper.find('[data-testid="btn-stop-director"]')
    expect(stop.exists()).toBe(true)
    await stop.trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/projects/7/director-chat/stop', {
      reason_code: 'other',
      reason_label: '用户主动停止',
      note: '',
    })
    expect(wrapper.find('[data-testid="btn-stop-director"]').text()).toBe('停止中…')
    expect(wrapper.find('[data-testid="btn-stop-director"]').attributes('disabled')).toBeDefined()

    emit({ type: 'done', message: { id: 31, role: 'assistant', content: '结论', tools: [], created_at: '2026-12-23 10:31:00' } })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="btn-stop-director"]').exists()).toBe(false)
  })

  it('模型训练专家 stop 返回 active=false 提示无进行中回合；非流式不显示按钮', async () => {
    const wrapper = await mountDirector([])
    expect(wrapper.find('[data-testid="btn-stop-director"]').exists()).toBe(false)

    const { stream } = streamCapture()
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: false } as any)
    await wrapper.find('[data-testid="director-chat-input"]').setValue('问题')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="btn-stop-director"]').trigger('click')
    await flushPromises()
    expect(ElMessage.info).toHaveBeenCalledWith('当前没有进行中的回合')
    expect(wrapper.find('[data-testid="btn-stop-director"]').text()).toBe('停止')
    stream.resolve()
    await flushPromises()
  })

  it('执行者 Agent 运行中显示 btn-stop-exp-agent；点击调 stopExperimentAgent，轮询到 stopped 后恢复', async () => {
    vi.useFakeTimers()
    vi.mocked(stopExperimentAgent).mockResolvedValue({ ok: true, active: true, stopping: true } as any)
    const wrapper = await mountExperiment()
    const stop = wrapper.find('[data-testid="btn-stop-exp-agent"]')
    expect(stop.exists()).toBe(true)
    expect(stop.text()).toBe('停止')

    await stop.trigger('click')
    await flushPromises()
    expect(stopExperimentAgent).toHaveBeenCalledWith(123, {
      reason_code: 'other',
      reason_label: '用户主动停止',
      note: '',
    })
    expect(wrapper.find('[data-testid="btn-stop-exp-agent"]').text()).toBe('停止中…')
    expect(wrapper.find('[data-testid="btn-stop-exp-agent"]').attributes('disabled')).toBeDefined()

    // 协作式取消：轮询到会话停止（status=stopped / active=false）后按钮消失
    experimentTrace = { ...makeTrace(), status: 'stopped', active: false, finished_at: '2026-12-23T07:01:00' }
    await vi.advanceTimersByTimeAsync(1100)
    await flushPromises()
    expect(wrapper.find('[data-testid="btn-stop-exp-agent"]').exists()).toBe(false)
  })

  it('执行者 Agent 停止失败 toast 错误并恢复按钮；非运行中不显示停止按钮', async () => {
    const wrapper = await mountExperiment()
    vi.mocked(stopExperimentAgent).mockRejectedValue(errWithStatus(500, '停止失败原因'))
    await wrapper.find('[data-testid="btn-stop-exp-agent"]').trigger('click')
    await flushPromises()
    expect(ElMessage.error).toHaveBeenCalledWith('停止失败原因')
    expect(wrapper.find('[data-testid="btn-stop-exp-agent"]').text()).toBe('停止')
    expect(wrapper.find('[data-testid="btn-stop-exp-agent"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()

    const done = await mountExperiment(makeTrace({ status: 'done', active: false }))
    expect(done.find('[data-testid="btn-stop-exp-agent"]').exists()).toBe(false)
  })

  it('执行者 Agent stop 返回 active=false 时提示「当前没有进行中的回合」', async () => {
    vi.mocked(stopExperimentAgent).mockResolvedValue({ ok: true, active: false } as any)
    const wrapper = await mountExperiment()
    await wrapper.find('[data-testid="btn-stop-exp-agent"]').trigger('click')
    await flushPromises()
    expect(ElMessage.info).toHaveBeenCalledWith('当前没有进行中的回合')
    expect(wrapper.find('[data-testid="btn-stop-exp-agent"]').text()).toBe('停止')
  })
})

/* ================================================================== */
/* B. 排队消息撤回                                                     */
/* ================================================================== */

describe('B. 排队消息撤回', () => {
  it('协调者：历史排队消息点击撤回调 DELETE（带 session_id），成功后移除气泡', async () => {
    vi.mocked(api.del).mockResolvedValue({ ok: true, cancelled: true, id: 42, status: 'cancelled' } as any)
    const wrapper = await mountCoordinator([
      { id: 42, role: 'user', content: '排队的问题', tools: [], status: 'queued', created_at: '2026-12-23 10:00:00' },
    ])
    const queued = wrapper.find('[data-testid="goal-chat-queued-list"]')
    expect(queued.exists()).toBe(true)
    const btn = queued.find('[data-testid="btn-cancel-queued"]')
    expect(btn.exists()).toBe(true)
    expect(btn.attributes('aria-label')).toBe('撤回排队消息')

    await btn.trigger('click')
    await flushPromises()
    expect(api.del).toHaveBeenCalledWith('/goals/4/coordinator/messages/42/queue?session_id=1')
    expect(wrapper.find('[data-testid="goal-chat-queued-list"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('排队的问题')
    expect(ElMessage.success).toHaveBeenCalledWith('已撤回排队消息')
  })

  it('协调者：撤回返回 409 时显示错误提示并移除排队气泡（消息已进入本轮）', async () => {
    vi.mocked(api.del).mockRejectedValue(errWithStatus(409, '消息已进入本轮请求，无法撤回'))
    const wrapper = await mountCoordinator([
      { id: 42, role: 'user', content: '排队的问题', tools: [], status: 'queued', created_at: '2026-12-23 10:00:00' },
    ])
    // 409：该消息已进入本轮，刷新历史后为已送达消息
    coordinatorMessages = [
      { id: 42, role: 'user', content: '排队的问题', tools: [], status: 'sent', created_at: '2026-12-23 10:00:00' },
    ]
    await wrapper.find('[data-testid="btn-cancel-queued"]').trigger('click')
    await flushPromises()
    expect(ElMessage.error).toHaveBeenCalledWith('消息已进入本轮请求，无法撤回')
    const err = wrapper.find('[data-testid="goal-chat-queue-cancel-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toBe('消息已进入本轮请求，无法撤回')
    expect(wrapper.find('[data-testid="goal-chat-queued-list"]').exists()).toBe(false)
  })

  it('协调者：生成中发送走插队接口（不再排队），新消息进队列区标记「已插队」并可按真实 id 撤回', async () => {
    const { stream } = streamCapture()
    vi.mocked(api.post).mockResolvedValue({ ok: true, steered: true, active: true, message_id: 42, session_id: 1, queued: true } as any)
    vi.mocked(steerCoordinatorMessage).mockResolvedValue({ ok: true, steered: true, active: true, message_id: 42, session_id: 1, queued: true })
    vi.mocked(api.del).mockResolvedValue({ ok: true, cancelled: true, id: 42, status: 'cancelled' } as any)
    const wrapper = await mountCoordinator([])
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('第一问')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    // 插队接口成功后后端已把新消息以 queued 状态写入：立即刷新历史带回
    coordinatorMessages = [
      { id: 42, role: 'user', content: '插队的问题', tools: [], status: 'queued', created_at: '2026-12-23 10:00:00' },
    ]
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('插队的问题')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    expect(steerCoordinatorMessage).toHaveBeenCalledWith(4, 1, { text: '插队的问题' })
    expect(api.post).not.toHaveBeenCalledWith('/goals/4/coordinator/messages/queue?session_id=1', expect.anything())

    const queued = wrapper.find('[data-testid="goal-chat-queued-list"]')
    expect(queued.exists()).toBe(true)
    expect(queued.find('[data-testid="goal-chat-queued"]').text()).toBe('已插队 · 即将发送')
    await queued.find('[data-testid="btn-cancel-queued"]').trigger('click')
    await flushPromises()
    expect(api.del).toHaveBeenCalledWith('/goals/4/coordinator/messages/42/queue?session_id=1')
    expect(wrapper.find('[data-testid="goal-chat-queued-list"]').exists()).toBe(false)
    stream.resolve()
    await flushPromises()
  })

  it('模型训练专家：历史排队消息点击撤回调 DELETE /projects/{pid}/director/messages/{id}/queue，成功后移除', async () => {
    vi.mocked(api.del).mockResolvedValue({ ok: true, cancelled: true, id: 42, status: 'cancelled' } as any)
    const wrapper = await mountDirector([
      { id: 42, role: 'user', content: '排队的问题', tools: [], status: 'queued', created_at: '2026-12-23 10:00:00' },
    ])
    const btn = wrapper.find('[data-testid="btn-cancel-queued"]')
    expect(btn.exists()).toBe(true)
    await btn.trigger('click')
    await flushPromises()
    expect(api.del).toHaveBeenCalledWith('/projects/7/director/messages/42/queue')
    expect(wrapper.find('[data-testid="director-chat-queued"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('排队的问题')
    expect(ElMessage.success).toHaveBeenCalledWith('已撤回排队消息')
  })

  it('模型训练专家：撤回返回 409 时显示错误提示并移除排队气泡', async () => {
    vi.mocked(api.del).mockRejectedValue(errWithStatus(409, '消息已进入本轮请求，无法撤回'))
    const wrapper = await mountDirector([
      { id: 42, role: 'user', content: '排队的问题', tools: [], status: 'queued', created_at: '2026-12-23 10:00:00' },
    ])
    directorMessages = [
      { id: 42, role: 'user', content: '排队的问题', tools: [], status: 'sent', created_at: '2026-12-23 10:00:00' },
    ]
    await wrapper.find('[data-testid="btn-cancel-queued"]').trigger('click')
    await flushPromises()
    expect(ElMessage.error).toHaveBeenCalledWith('消息已进入本轮请求，无法撤回')
    const err = wrapper.find('[data-testid="director-chat-queue-cancel-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toBe('消息已进入本轮请求，无法撤回')
    expect(wrapper.find('[data-testid="director-chat-queued"]').exists()).toBe(false)
  })

  it('草稿：生成中排队的消息点击撤回调 DELETE /projects/chat-drafts/{id}/messages/{index}/queue 并移除气泡', async () => {
    const { stream } = streamCapture()
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: true, queued: 1 } as any)
    vi.mocked(api.del).mockImplementation((async () => {
      chatDraft.messages = []
      return { ok: true, cancelled: true, id: 0, status: 'cancelled' }
    }) as any)
    const wrapper = await mountChat()
    await wrapper.find('[data-testid="chat-input"]').setValue('第一条')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="chat-input"]').setValue('排队补充')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()

    // 服务端占位（draft.messages 下标 0）
    chatDraft.messages = [{ role: 'user', content: '排队补充', status: 'queued' }]
    const bubble = wrapper.find('[data-testid="chat-queued-user"]')
    expect(bubble.exists()).toBe(true)
    const btn = bubble.find('[data-testid="btn-cancel-queued"]')
    expect(btn.exists()).toBe(true)
    expect(btn.classes()).toContain('btn-cancel-queued')
    await btn.trigger('click')
    await flushPromises()
    expect(api.del).toHaveBeenCalledWith('/projects/chat-drafts/1/messages/0/queue')
    expect(wrapper.find('[data-testid="chat-queued-user"]').exists()).toBe(false)
    expect(ElMessage.success).toHaveBeenCalledWith('已撤回排队消息')
    stream.resolve()
    await flushPromises()
  })

  it('草稿：撤回返回 409 时显示错误提示并移除排队气泡（已进入本轮）', async () => {
    const { stream } = streamCapture()
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: true, queued: 1 } as any)
    vi.mocked(api.del).mockImplementation((async () => {
      // 撤回时仍能定位到占位，但服务端已把它消费进本轮 → 409；此后刷新草稿为已送达消息
      chatDraft.messages = [{ role: 'user', content: '排队补充', status: 'sent' }]
      throw errWithStatus(409, '消息已进入本轮请求，无法撤回')
    }) as any)
    const wrapper = await mountChat()
    await wrapper.find('[data-testid="chat-input"]').setValue('第一条')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="chat-input"]').setValue('排队补充')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()

    // 服务端占位（draft.messages 下标 0）
    chatDraft.messages = [{ role: 'user', content: '排队补充', status: 'queued' }]
    await wrapper.find('[data-testid="chat-queued-user"] [data-testid="btn-cancel-queued"]').trigger('click')
    await flushPromises()
    expect(ElMessage.error).toHaveBeenCalledWith('消息已进入本轮请求，无法撤回')
    const err = wrapper.find('[data-testid="chat-queued-cancel-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toBe('消息已进入本轮请求，无法撤回')
    expect(wrapper.find('[data-testid="chat-queued-user"]').exists()).toBe(false)
    stream.resolve()
    await flushPromises()
  })
})

/* ================================================================== */
/* C. 附件选择与预览                                                   */
/* ================================================================== */

describe('C. 附件选择、上传与预览', () => {
  it('草稿：点击附件按钮/选择图片文件 → uploadChatFile → 出现 chip，点 × 移除', async () => {
    vi.mocked(uploadChatFile).mockResolvedValue(imageAtt(11, 'arch.png'))
    const wrapper = await mountChat()
    const attachBtn = wrapper.find('[data-testid="btn-chat-attach"]')
    expect(attachBtn.exists()).toBe(true)
    expect(attachBtn.attributes('aria-label')).toBe('添加附件')
    const input = wrapper.find('[data-testid="chat-attach-input"]')
    expect(input.attributes('type')).toBe('file')
    expect(input.attributes('accept')).toContain('.png')

    const file = makeFile('arch.png', 'image/png')
    await pickFiles(input, [file])
    expect(uploadChatFile).toHaveBeenCalledWith(file)
    const chips = wrapper.findAll('[data-testid="chat-attachment-chip"]')
    expect(chips.length).toBe(1)
    expect(chips[0].text()).toContain('arch.png')

    await chips[0].find('[data-testid="chat-attachment-remove"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-attachment-chip"]').exists()).toBe(false)
  })

  it('草稿：上传中显示「附件上传中…」，完成后 chip 出现', async () => {
    const upload = deferred<ChatAttachment>()
    vi.mocked(uploadChatFile).mockReturnValue(upload.promise)
    const wrapper = await mountChat()
    await pickFiles(wrapper.find('[data-testid="chat-attach-input"]'), [makeFile('slow.png', 'image/png')])
    expect(wrapper.find('[data-testid="chat-attachment-uploading"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-attachment-chip"]').exists()).toBe(false)

    upload.resolve(imageAtt(11, 'slow.png'))
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-attachment-uploading"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-attachment-chip"]').text()).toContain('slow.png')
  })

  it('草稿：发送时请求 body 含 attachments: [id1, id2]，发送后清空待发送列表', async () => {
    vi.mocked(uploadChatFile).mockResolvedValueOnce(imageAtt(11, 'a.png')).mockResolvedValueOnce(textAtt(12, 'b.md'))
    const wrapper = await mountChat()
    await pickFiles(wrapper.find('[data-testid="chat-attach-input"]'), [
      makeFile('a.png', 'image/png'),
      makeFile('b.md', 'text/markdown'),
    ])
    expect(wrapper.findAll('[data-testid="chat-attachment-chip"]').length).toBe(2)

    await wrapper.find('[data-testid="chat-input"]').setValue('带附件的问题')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()
    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect(vi.mocked(streamRequest).mock.calls[0][0]).toBe('/projects/chat-drafts/1/messages/stream')
    expect(vi.mocked(streamRequest).mock.calls[0][1]).toEqual({ text: '带附件的问题', attachments: [11, 12] })
    // 待发送列表已清空（输入区上方不再有 chip）
    expect(wrapper.find('[data-testid="chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(false)
  })

  it('草稿：生成中排队消息也携带 attachments', async () => {
    const { stream } = streamCapture()
    vi.mocked(api.post).mockImplementation(((url: string) => {
      if (url === '/projects/chat-drafts/1/messages/queue') return Promise.resolve({ ok: true, active: true, queued: 1 })
      return Promise.resolve({ ok: true, active: true })
    }) as any)
    vi.mocked(uploadChatFile).mockResolvedValue(textAtt(21, 'extra.md'))
    const wrapper = await mountChat()
    await wrapper.find('[data-testid="chat-input"]').setValue('第一条')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()
    await pickFiles(wrapper.find('[data-testid="chat-attach-input"]'), [makeFile('extra.md', 'text/markdown')])
    await wrapper.find('[data-testid="chat-input"]').setValue('排队带附件')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith('/projects/chat-drafts/1/messages/queue', {
      text: '排队带附件',
      attachments: [21],
    })
    const queued = wrapper.find('[data-testid="chat-queued-user"]')
    expect(queued.exists()).toBe(true)
    expect(queued.find('[data-testid="chat-attachment-chip"]').text()).toContain('extra.md')
    // 待发送列表已清空
    expect(wrapper.find('[data-testid="chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(false)
    stream.resolve()
    await flushPromises()
  })

  it('草稿：上传失败（415）用 ElMessage.error 显示后端 detail，chip 不出现', async () => {
    const detail = '不支持的文件类型：仅支持图片（png/jpeg/webp/gif）与文本 / 代码文件（txt/md/json 及常见代码扩展名）'
    vi.mocked(uploadChatFile).mockRejectedValue(errWithStatus(415, detail))
    const wrapper = await mountChat()
    // 扩展名在白名单内（能通过前端预校验），由服务端按实际内容拒绝
    await pickFiles(wrapper.find('[data-testid="chat-attach-input"]'), [makeFile('fake.png', 'image/png')])
    expect(uploadChatFile).toHaveBeenCalledTimes(1)
    expect(ElMessage.error).toHaveBeenCalledWith(detail)
    expect(wrapper.find('[data-testid="chat-attachment-chip"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-attachment-uploading"]').exists()).toBe(false)
  })

  it('草稿：前端预校验——非法扩展名 / 超过 10MB / 空文件均不调上传接口，直接提示', async () => {
    const wrapper = await mountChat()
    const input = wrapper.find('[data-testid="chat-attach-input"]')

    // 非法扩展名
    await pickFiles(input, [makeFile('script.exe', 'application/octet-stream')])
    expect(uploadChatFile).not.toHaveBeenCalled()
    expect(ElMessage.error).toHaveBeenCalledWith(expect.stringContaining('不支持的文件类型'))

    // 超过 10MB
    const big = makeFile('big.png', 'image/png')
    Object.defineProperty(big, 'size', { value: 10 * 1024 * 1024 + 1 })
    await pickFiles(input, [big])
    expect(uploadChatFile).not.toHaveBeenCalled()
    expect(ElMessage.error).toHaveBeenCalledWith(expect.stringContaining('10 MB'))

    // 空文件
    const empty = makeFile('empty.txt', 'text/plain', '')
    await pickFiles(input, [empty])
    expect(uploadChatFile).not.toHaveBeenCalled()
    expect(ElMessage.error).toHaveBeenCalledWith('文件内容为空')
    expect(wrapper.find('[data-testid="chat-attachment-chip"]').exists()).toBe(false)
  })

  it('草稿：粘贴图片（clipboardData.files）触发上传并出现 chip', async () => {
    vi.mocked(uploadChatFile).mockResolvedValue(imageAtt(31, 'clipboard.png'))
    const wrapper = await mountChat()
    const file = makeFile('clipboard.png', 'image/png')
    dispatchPaste(wrapper.find('[data-testid="chat-input"]').element, [file])
    await flushPromises()
    expect(uploadChatFile).toHaveBeenCalledWith(file)
    expect(wrapper.find('[data-testid="chat-attachment-chip"]').text()).toContain('clipboard.png')
  })

  it('草稿：拖拽文件到输入区（dataTransfer.files）触发上传', async () => {
    vi.mocked(uploadChatFile).mockResolvedValue(textAtt(32, 'dropped.log'))
    const wrapper = await mountChat()
    const file = makeFile('dropped.log', 'text/plain')
    dispatchDrop(wrapper.find('[data-testid="chat-attach-dropzone"]').element, [file])
    await flushPromises()
    expect(uploadChatFile).toHaveBeenCalledWith(file)
    expect(wrapper.find('[data-testid="chat-attachment-chip"]').text()).toContain('dropped.log')
  })

  it('草稿：历史 user 消息带 attachments 时渲染图片缩略图与文本 chip，点缩略图可预览，卸载释放 blob URL', async () => {
    vi.mocked(resolveUploadBlobUrl).mockImplementation((att: any) => Promise.resolve(`blob:${att.id}`))
    const wrapper = await mountChat(
      draftDto({
        messages: [
          {
            role: 'user',
            content: '看看这两个附件',
            created_at: '2026-12-23 10:00:00',
            attachments: [imageAtt(5, 'shot.png'), textAtt(6, 'notes.md')],
          },
        ],
      }),
    )
    await flushPromises()
    const chips = wrapper.findAll('[data-testid="chat-attachment-chip"]')
    expect(chips.length).toBe(2)
    expect(wrapper.text()).toContain('shot.png')
    expect(wrapper.text()).toContain('notes.md')
    const img = wrapper.find('[data-testid="chat-attachment-image"]')
    expect(img.exists()).toBe(true)
    expect(img.attributes('src')).toBe('blob:5')
    expect(resolveUploadBlobUrl).toHaveBeenCalledWith(expect.objectContaining({ id: 5, url: '/api/v1/uploads/5' }))

    await wrapper.find('.chat-att-thumb-btn').trigger('click')
    const preview = wrapper.find('[data-testid="chat-attachment-preview"]')
    expect(preview.exists()).toBe(true)
    expect(preview.find('img').attributes('src')).toBe('blob:5')

    wrapper.unmount()
    expect(releaseUploadBlobUrl).toHaveBeenCalledWith(expect.objectContaining({ id: 5 }))
  })

  it('执行者 Agent：历史 user 事件带 attachments 时渲染附件 chips 与缩略图', async () => {
    vi.mocked(resolveUploadBlobUrl).mockResolvedValue('blob:7')
    const wrapper = await mountExperiment(
      makeTrace({
        events: [
          { seq: 1, type: 'user', content: '看这张图', status: 'sent', attachments: [imageAtt(7, 'trace.png')] },
          { seq: 2, type: 'assistant', content: '收到' },
        ],
      }),
    )
    await flushPromises()
    const chip = wrapper.find('[data-testid="chat-attachment-chip"]')
    expect(chip.exists()).toBe(true)
    expect(chip.text()).toContain('trace.png')
    expect(wrapper.find('[data-testid="chat-attachment-image"]').attributes('src')).toBe('blob:7')
  })

  it('执行者 Agent：运行中发送消息时请求 body 含 attachments（支持仅附件消息，走插队接口）', async () => {
    vi.mocked(uploadChatFile).mockResolvedValue(imageAtt(41, 'only-image.png'))
    vi.mocked(api.post).mockReset().mockResolvedValue({ ok: true, steered: true, seq: 11 } as any)
    vi.mocked(steerExperimentAgentMessage).mockReset().mockResolvedValue({ ok: true, steered: true, seq: 11 })
    const wrapper = await mountExperiment()
    await pickFiles(wrapper.find('[data-testid="exp-agent-attach-input"]'), [makeFile('only-image.png', 'image/png')])
    expect(wrapper.find('[data-testid="exp-agent-send"]').attributes('disabled')).toBeUndefined()
    await wrapper.find('[data-testid="exp-agent-send"]').trigger('click')
    await flushPromises()
    expect(steerExperimentAgentMessage).toHaveBeenCalledWith(123, { text: '', attachments: [41] })
    expect(api.post).not.toHaveBeenCalledWith('/experiments/123/agent-messages', expect.anything())
    expect(wrapper.find('[data-testid="exp-agent-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(false)
  })

  it('模型训练专家：发送时请求 body 含 attachments，输入区显示待发送 chips', async () => {
    vi.mocked(uploadChatFile).mockResolvedValue(textAtt(51, 'strategy.md'))
    const wrapper = await mountDirector([])
    await pickFiles(wrapper.find('[data-testid="director-chat-attach-input"]'), [makeFile('strategy.md', 'text/markdown')])
    expect(wrapper.find('[data-testid="director-chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').text()).toContain('strategy.md')
    await wrapper.find('[data-testid="director-chat-input"]').setValue('参考附件')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()
    expect(streamRequest).toHaveBeenCalledWith(
      '/projects/7/director/messages/stream',
      { text: '参考附件', attachments: [51] },
      expect.any(Function),
      expect.anything(),
    )
    expect(wrapper.find('[data-testid="director-chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(false)
  })

  it('协调者：发送时请求 body 含 attachments（带 session_id 路由）', async () => {
    vi.mocked(uploadChatFile).mockResolvedValue(imageAtt(61, 'coord.png'))
    const wrapper = await mountCoordinator([])
    await pickFiles(wrapper.find('[data-testid="goal-chat-attach-input"]'), [makeFile('coord.png', 'image/png')])
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('看看图')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    expect(streamRequest).toHaveBeenCalledWith(
      '/goals/4/coordinator/messages/stream?session_id=1',
      { text: '看看图', attachments: [61] },
      expect.any(Function),
    )
    expect(wrapper.find('[data-testid="goal-chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(false)
  })

  it('协调者：窗口最小化卸载面板后重新打开，待发送附件会恢复；手动移除后不再恢复', async () => {
    vi.mocked(uploadChatFile).mockResolvedValue(imageAtt(62, 'keep.png'))
    const first = await mountCoordinator([])
    await pickFiles(first.find('[data-testid="goal-chat-attach-input"]'), [makeFile('keep.png', 'image/png')])
    expect(first.find('[data-testid="goal-chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').text()).toContain('keep.png')
    // 最小化会卸载窗口内面板
    first.unmount()

    const second = await mountCoordinator([])
    const chips = second.find('[data-testid="goal-chat-attach-dropzone"]').findAll('[data-testid="chat-attachment-chip"]')
    expect(chips.length).toBe(1)
    expect(chips[0].text()).toContain('keep.png')

    // 用户手动移除后，下次打开不再恢复
    await chips[0].find('[data-testid="chat-attachment-remove"]').trigger('click')
    await flushPromises()
    second.unmount()
    const third = await mountCoordinator([])
    expect(third.find('[data-testid="goal-chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(false)
  })

  it('协调者：不同会话的待发送附件互不影响', async () => {
    vi.mocked(uploadChatFile).mockResolvedValue(textAtt(63, 'only-s1.md'))
    const first = await mountCoordinator([])
    await pickFiles(first.find('[data-testid="goal-chat-attach-input"]'), [makeFile('only-s1.md', 'text/markdown')])
    first.unmount()
    // 同一会话重新打开可恢复
    const same = await mountCoordinator([])
    expect(same.find('[data-testid="goal-chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').text()).toContain('only-s1.md')
    same.unmount()
    // 另一个会话不恢复
    const other = mount(CoordinatorChatPanel, {
      props: { goalId: 4, sessionId: 2, projectId: 7, sessionTitle: '新会话', isDefault: false, goalMine: true },
      global: { stubs },
    })
    wrappers.push(other)
    await flushPromises()
    expect(other.find('[data-testid="goal-chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(false)
  })

  it('协调者：附件随消息发送成功后，窗口重开不再恢复已发送附件', async () => {
    vi.mocked(uploadChatFile).mockResolvedValue(imageAtt(64, 'sent.png'))
    const first = await mountCoordinator([])
    await pickFiles(first.find('[data-testid="goal-chat-attach-input"]'), [makeFile('sent.png', 'image/png')])
    await first.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    first.unmount()
    const second = await mountCoordinator([])
    expect(second.find('[data-testid="goal-chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(false)
  })

  it('草稿：附件区元素带 composer-attach-zone / composer-input-row / attach-btn / attach-input 类', async () => {
    const wrapper = await mountChat()
    const zone = wrapper.find('[data-testid="chat-attach-dropzone"]')
    expect(zone.exists()).toBe(true)
    expect(zone.classes()).toContain('composer-attach-zone')

    const attachBtn = wrapper.find('[data-testid="btn-chat-attach"]')
    expect(attachBtn.classes()).toContain('attach-btn')
    const attachInput = wrapper.find('[data-testid="chat-attach-input"]')
    expect(attachInput.classes()).toContain('attach-input')
    expect((attachInput.element.parentElement as HTMLElement).classList.contains('attach-btn')).toBe(true)
    expect(wrapper.find('.composer-input-row').exists()).toBe(true)
    expect(wrapper.find('.composer-action-row').exists()).toBe(true)
  })

  it('ChatView.vue：附件 / 撤回相关 CSS 位于 <style scoped> 块内，</style> 之后没有游离 CSS', () => {
    // vitest 以 frontend 为工作目录运行（tests → ../src/views/ChatView.vue）
    const sfc = readFileSync(resolve(process.cwd(), 'src/views/ChatView.vue'), 'utf8')
    const open = sfc.indexOf('<style scoped>')
    const close = sfc.lastIndexOf('</style>')
    expect(open).toBeGreaterThan(-1)
    expect(close).toBeGreaterThan(open)
    // 文件末尾不能有落在 </style> 之外的游离 CSS
    expect(sfc.slice(close + '</style>'.length).trim()).toBe('')
    const css = sfc.slice(open, close)
    for (const sel of [
      '.composer-attach-zone',
      '.composer-attachments',
      '.attach-uploading',
      '.composer-input-row',
      '.attach-btn',
      '.attach-input',
      '.composer-action-row',
      '.btn-cancel-queued',
    ]) {
      expect(css, sel).toContain(sel + ' ')
    }
  })
})


/* ================================================================== */
/* 协调者流式上下文统计实时刷新                                          */
/* ================================================================== */

function liveContextUsage(used: number, total = 256000): any {
  const parts = [
    { key: 'system', label: 'System Prompt', tokens: 1000, percent: 0.4 },
    { key: 'tools', label: '工具定义', tokens: 3000, percent: 1.2 },
    { key: 'context', label: '目标上下文', tokens: 500, percent: 0.2 },
    { key: 'summary', label: '压缩摘要', tokens: 0, percent: 0 },
    { key: 'messages', label: '对话消息', tokens: used - 4500, percent: 0 },
  ]
  return {
    configured: true,
    total,
    used,
    percent: Math.round((used / total) * 1000) / 10,
    free: Math.max(0, total - used),
    over: used > total,
    thinking_tokens: 0,
    budget: 200000,
    error: '',
    calc: null,
    compact_ratio: 0.8,
    compact_trigger: 160000,
    parts,
  }
}

describe('协调者流式上下文统计', () => {
  it('context 事件随工具调用实时刷新上下文占用，无需等整轮结束', async () => {
    const { stream, emit } = streamCapture()
    const wrapper = await mountCoordinator([], { ContextMeter: false })
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('查看进展')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-metrics"]').exists()).toBe(false)

    emit({ type: 'tool_call', id: 'c1', name: 'read_guidance', arguments: {} })
    emit({ type: 'tool_result', id: 'c1', name: 'read_guidance', ok: true, summary: '已读取' })
    emit({ type: 'context', context: liveContextUsage(25600) })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-metrics"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-context-collapsed"]').attributes('aria-label')).toContain('10%')

    emit({ type: 'context', context: liveContextUsage(128000) })
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-context-collapsed"]').attributes('aria-label')).toContain('50%')

    stream.resolve()
    await flushPromises()
  })
})


/* ================================================================== */
/* 其他对话框流式上下文统计实时刷新                                      */
/* ================================================================== */

describe('其他对话框流式上下文统计', () => {
  it('草稿：context 事件随工具调用实时刷新上下文占用，无需等整轮结束', async () => {
    const { stream, emit } = streamCapture()
    const wrapper = await mountChat(draftDto(), { ContextMeter: false })
    await wrapper.find('[data-testid="chat-input"]').setValue('核对档案')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-context-collapsed"]').exists()).toBe(false)

    emit({ type: 'tool_call', id: 'rp1', name: 'read_profile', arguments: {} })
    emit({ type: 'tool_result', id: 'rp1', name: 'read_profile', ok: true, summary: '已读取' })
    emit({ type: 'context', context: liveContextUsage(25600) })
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-context-collapsed"]').attributes('aria-label')).toContain('10%')

    emit({ type: 'context', context: liveContextUsage(128000) })
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-context-collapsed"]').attributes('aria-label')).toContain('50%')

    stream.resolve()
    await flushPromises()
  })

  it('模型训练专家：context 事件随工具调用实时刷新上下文占用，无需等 done', async () => {
    const { stream, emit } = streamCapture()
    const wrapper = await mountDirector([], { ContextMeter: false })
    await wrapper.find('[data-testid="director-chat-input"]').setValue('查看目标')
    await wrapper.find('[data-testid="director-chat-send"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-context-summary"]').exists()).toBe(false)

    emit({ type: 'tool_call', id: 'c1', name: 'list_goals', arguments: {} })
    emit({ type: 'tool_result', id: 'c1', name: 'list_goals', ok: true, summary: '已查询' })
    emit({ type: 'context', context: liveContextUsage(25600) })
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toContain('已用 25600 / 256000 tokens')

    emit({ type: 'context', context: liveContextUsage(128000) })
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toContain('已用 128000 / 256000 tokens')

    stream.resolve()
    await flushPromises()
  })
})
