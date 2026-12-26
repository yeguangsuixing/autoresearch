import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  compactCoordinator: vi.fn(),
  exportCoordinatorChat: vi.fn(),
  getCoordinatorLlmRequests: vi.fn(),
  getCoordinatorSummary: vi.fn(),
  steerCoordinatorMessage: vi.fn(),
  streamGet: vi.fn(),
  streamRequest: vi.fn(),
  uploadChatFile: vi.fn(),
  resolveUploadBlobUrl: vi.fn(() => Promise.resolve('blob:mock')),
  releaseUploadBlobUrl: vi.fn(),
  releaseUploadBlobUrls: vi.fn(),
  apiErrorDetail: vi.fn((e: any, fallback = '操作失败') => {
    const detail = e && typeof e === 'object' ? e.detail : null
    if (typeof detail === 'string' && detail.trim()) return detail.trim()
    if (e instanceof Error && e.message) return e.message
    return fallback
  }),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn(), prompt: vi.fn() },
}))

import {
  api,
  resolveUploadBlobUrl,
  steerCoordinatorMessage,
  streamGet,
  streamRequest,
  uploadChatFile,
} from '../src/api/client'
import type { ChatAttachment, CoordinatorHistory } from '../src/api/types'
import CoordinatorChatPanel from '../src/components/CoordinatorChatPanel.vue'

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

function history(messages: any[] = []): CoordinatorHistory {
  return { messages, notices: [], agent_ready: true }
}

function errWithStatus(status: number, detail: string): any {
  const e: any = new Error(detail)
  e.status = status
  e.detail = detail
  return e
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

async function mountCoordinator(messages: any[] = [], hist: (url: string) => any[] | null = () => null) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url.startsWith('/goals/4/coordinator/messages')) {
      const custom = hist(url)
      return Promise.resolve(history(JSON.parse(JSON.stringify(custom ?? messages))))
    }
    if (url.startsWith('/goals/4/coordinator/summary')) {
      return Promise.resolve({ has_summary: false, summary: '', covered_id: null, model: '', updated_at: null, summary_tokens: 0 })
    }
    return Promise.reject(new Error('unexpected ' + url))
  })
  const wrapper = mount(CoordinatorChatPanel, {
    props: { goalId: 4, sessionId: 1, projectId: 7, sessionTitle: '与协调者对话', isDefault: false, goalMine: true },
    global: { stubs },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

function sendBtn(wrapper: any) {
  return wrapper.find('[data-testid="goal-chat-send"]')
}

function messageCalls() {
  return vi
    .mocked(api.get)
    .mock.calls.map((c) => String(c[0]))
    .filter((u) => u.startsWith('/goals/4/coordinator/messages'))
}

/** 发起第一轮生成（POST SSE 挂起，isGenerating=true） */
async function startGenerating(wrapper: any, cap: ReturnType<typeof streamCapture>, text = '第一问') {
  await wrapper.find('[data-testid="goal-chat-input"]').setValue(text)
  await sendBtn(wrapper).trigger('click')
  await flushPromises()
  expect(vi.mocked(streamRequest)).toHaveBeenCalledTimes(1)
  expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(true)
  return cap
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  localStorage.clear()
  vi.mocked(streamRequest).mockReset().mockResolvedValue(undefined as any)
  vi.mocked(streamGet).mockReset().mockResolvedValue(undefined as any)
  vi.mocked(steerCoordinatorMessage).mockReset().mockResolvedValue({
    ok: true,
    steered: true,
    active: true,
    message_id: 77,
    session_id: 1,
    queued: true,
  })
  vi.mocked(resolveUploadBlobUrl).mockReset().mockResolvedValue('blob:mock')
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

describe('CoordinatorChatPanel 运行中发送直接插队', () => {
  it('生成中发送：走 steerCoordinatorMessage（goalId, sessionId, body），不调用旧排队接口，并立即刷新历史', async () => {
    const cap = streamCapture()
    let steerQueued: any[] = []
    vi.mocked(steerCoordinatorMessage).mockImplementation((async (_gid: number, _sid: any, payload: any) => {
      steerQueued = [{ id: 77, role: 'user', content: payload.text, tools: [], status: 'queued', created_at: '2026-12-26 10:00:00' }]
      return { ok: true, steered: true, active: true, message_id: 77, session_id: 1, queued: true }
    }) as any)
    const wrapper = await mountCoordinator([], () => steerQueued)
    await startGenerating(wrapper, cap)
    const callsBefore = messageCalls().length

    await wrapper.find('[data-testid="goal-chat-input"]').setValue('改为降低学习率')
    await sendBtn(wrapper).trigger('click')
    await flushPromises()

    expect(steerCoordinatorMessage).toHaveBeenCalledTimes(1)
    expect(steerCoordinatorMessage).toHaveBeenCalledWith(4, 1, { text: '改为降低学习率' })
    // 不再走普通排队接口
    expect(api.post).not.toHaveBeenCalledWith('/goals/4/coordinator/messages/queue?session_id=1', expect.anything())
    // 插队成功后立即刷新一次历史（不等 5 秒轮询），带回 queued 新消息
    expect(messageCalls().length).toBeGreaterThan(callsBefore)
    const queuedList = wrapper.find('[data-testid="goal-chat-queued-list"]')
    expect(queuedList.exists()).toBe(true)
    expect(queuedList.text()).toContain('改为降低学习率')
    expect(queuedList.find('[data-testid="goal-chat-queued"]').text()).toBe('已插队 · 即将发送')
    expect((wrapper.find('[data-testid="goal-chat-input"]').element as HTMLTextAreaElement).value).toBe('')
    cap.stream.resolve()
    await flushPromises()
  })

  it('插队请求进行中：发送按钮禁用并显示「插队中…」，重复点击不重复请求；成功后清空输入/草稿/待发送附件', async () => {
    const cap = streamCapture()
    const pending = deferred<any>()
    vi.mocked(steerCoordinatorMessage).mockReturnValue(pending.promise)
    vi.mocked(uploadChatFile).mockResolvedValue(imageAtt(41, 'shot.png'))
    const wrapper = await mountCoordinator([])
    await startGenerating(wrapper, cap)

    const fileInput = wrapper.find('[data-testid="goal-chat-attach-input"]')
    Object.defineProperty(fileInput.element, 'files', {
      value: [new File(['x'], 'shot.png', { type: 'image/png' })],
      configurable: true,
    })
    await fileInput.trigger('change')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(true)

    await wrapper.find('[data-testid="goal-chat-input"]').setValue('插队消息')
    await flushPromises()
    expect(localStorage.getItem('orbit.inputDraft.coordinator.4.1')).toContain('插队消息')

    expect(sendBtn(wrapper).text()).toBe('插队发送 ↑')
    await sendBtn(wrapper).trigger('click')
    await flushPromises()

    // 请求进行中：按钮禁用、文案「插队中…」，重复点击不发第二次请求
    expect(sendBtn(wrapper).attributes('disabled')).toBeDefined()
    expect(sendBtn(wrapper).text()).toBe('插队中…')
    await sendBtn(wrapper).trigger('click')
    await flushPromises()
    expect(steerCoordinatorMessage).toHaveBeenCalledTimes(1)

    pending.resolve({ ok: true, steered: true, active: true, message_id: 78, session_id: 1, queued: true })
    await flushPromises()

    expect((wrapper.find('[data-testid="goal-chat-input"]').element as HTMLTextAreaElement).value).toBe('')
    expect(wrapper.find('[data-testid="goal-chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(false)
    expect(localStorage.getItem('orbit.inputDraft.coordinator.4.1') || '').not.toContain('插队消息')
    expect(sendBtn(wrapper).text()).toBe('插队发送 ↑')
    expect(sendBtn(wrapper).attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="goal-chat-error"]').exists()).toBe(false)
    cap.stream.resolve()
    await flushPromises()
  })

  it('插队失败（409 未在运行）：错误显示在错误区，输入与草稿保留，不刷新历史', async () => {
    const cap = streamCapture()
    vi.mocked(steerCoordinatorMessage).mockRejectedValueOnce(errWithStatus(409, '协调者当前未在运行，无法插队发送'))
    const wrapper = await mountCoordinator([])
    await startGenerating(wrapper, cap)
    const callsBefore = messageCalls().length

    await wrapper.find('[data-testid="goal-chat-input"]').setValue('稍后再插队')
    await sendBtn(wrapper).trigger('click')
    await flushPromises()

    const err = wrapper.find('[data-testid="goal-chat-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toBe('协调者当前未在运行，无法插队发送')
    expect(err.attributes('role')).toBe('alert')
    expect((wrapper.find('[data-testid="goal-chat-input"]').element as HTMLTextAreaElement).value).toBe('稍后再插队')
    expect(localStorage.getItem('orbit.inputDraft.coordinator.4.1')).toContain('稍后再插队')
    expect(messageCalls().length).toBe(callsBefore)
    expect(sendBtn(wrapper).text()).toBe('插队发送 ↑')
    expect(sendBtn(wrapper).attributes('disabled')).toBeUndefined()
    cap.stream.resolve()
    await flushPromises()
  })

  it('非生成中发送仍走 POST SSE /messages/stream，不调用插队接口', async () => {
    streamCapture()
    const wrapper = await mountCoordinator([])
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('普通提问')
    expect(sendBtn(wrapper).text()).toBe('发送 ↑')
    await sendBtn(wrapper).trigger('click')
    await flushPromises()

    expect(steerCoordinatorMessage).not.toHaveBeenCalled()
    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect(vi.mocked(streamRequest).mock.calls[0][0]).toBe('/goals/4/coordinator/messages/stream?session_id=1')
    expect(vi.mocked(streamRequest).mock.calls[0][1]).toEqual({ text: '普通提问' })
    expect(api.post).not.toHaveBeenCalled()
  })

  it('提示文案与占位符包含「插队」「中止当前生成」；queued 气泡标签为「已插队 · 即将发送」且撤回按钮仍在', async () => {
    const wrapper = await mountCoordinator([
      { id: 42, role: 'user', content: '排队的问题', tools: [], status: 'queued', created_at: '2026-12-26 10:00:00' },
    ])
    const placeholder = wrapper.find('[data-testid="goal-chat-input"]').attributes('placeholder') || ''
    expect(placeholder).toContain('插队')
    expect(placeholder).toContain('中止当前生成')
    expect(placeholder).not.toContain('下一次模型请求前')

    const queued = wrapper.find('[data-testid="goal-chat-queued-list"]')
    expect(queued.exists()).toBe(true)
    const chip = queued.find('[data-testid="goal-chat-queued"]')
    expect(chip.exists()).toBe(true)
    expect(chip.text()).toBe('已插队 · 即将发送')
    expect(queued.find('.who').text()).toContain('我 · 已插队')
    const cancel = queued.find('[data-testid="btn-cancel-queued"]')
    expect(cancel.exists()).toBe(true)
    expect(cancel.text()).toBe('撤回')
  })

  it('SSE steered 事件：追加 goal-chat-steered 提示行且不结束生成中状态、不报错', async () => {
    const cap = streamCapture()
    const wrapper = await mountCoordinator([])
    await startGenerating(wrapper, cap)
    cap.emit({ type: 'text', text: '正在生成的旧内容' })
    await flushPromises()

    cap.emit({ type: 'steered', content: '用户新消息打断当前生成，开始新一轮', round: 1 })
    await flushPromises()

    const steered = wrapper.find('[data-testid="goal-chat-steered"]')
    expect(steered.exists()).toBe(true)
    expect(steered.text()).toContain('用户新消息打断当前生成，开始新一轮')
    // 不当作 error/done：生成态保持，不出现错误，流式块仍在
    expect(wrapper.find('[data-testid="goal-chat-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(true)
    expect(sendBtn(wrapper).text()).toBe('插队发送 ↑')
    // 旧轮次流式片段清空，新一轮从空白开始
    expect(wrapper.find('[data-testid="goal-chat-stream-text"]').exists()).toBe(false)

    cap.stream.resolve()
    await flushPromises()
  })

  it('SSE steered 事件无 content 时显示默认「已中断当前生成（插队）」；紧跟 done 之后也不误判为失败', async () => {
    const cap = streamCapture()
    const wrapper = await mountCoordinator([])
    await startGenerating(wrapper, cap)
    cap.emit({ type: 'done', message: { id: 90, role: 'assistant', content: '本轮已收尾', tools: [], created_at: '2026-12-26 10:00:00' } })
    cap.emit({ type: 'steered' })
    await flushPromises()

    const steered = wrapper.find('[data-testid="goal-chat-steered"]')
    expect(steered.exists()).toBe(true)
    expect(steered.text()).toContain('已中断当前生成（插队）')
    expect(wrapper.find('[data-testid="goal-chat-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(true)
    cap.stream.resolve()
    await flushPromises()
  })

  it('仅附件消息插队：body 为 { text: "", attachments: [id] }，成功后清空待发送附件', async () => {
    const cap = streamCapture()
    vi.mocked(uploadChatFile).mockResolvedValue(imageAtt(41, 'only-image.png'))
    const wrapper = await mountCoordinator([])
    await startGenerating(wrapper, cap)

    const fileInput = wrapper.find('[data-testid="goal-chat-attach-input"]')
    Object.defineProperty(fileInput.element, 'files', {
      value: [new File(['x'], 'only-image.png', { type: 'image/png' })],
      configurable: true,
    })
    await fileInput.trigger('change')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(true)
    // 附件上传后输入框为空也能发送（生成中仅附件 = 插队）
    expect(sendBtn(wrapper).attributes('disabled')).toBeUndefined()
    await sendBtn(wrapper).trigger('click')
    await flushPromises()

    expect(steerCoordinatorMessage).toHaveBeenCalledWith(4, 1, { text: '', attachments: [41] })
    expect(wrapper.find('[data-testid="goal-chat-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(false)
    cap.stream.resolve()
    await flushPromises()
  })

  it('历史助手消息带 partial/steered 标记时显示「已中止（插队）」，不残留「生成中」', async () => {
    const wrapper = await mountCoordinator([
      { id: 1, role: 'user', content: '开始', tools: [], created_at: '2026-12-26 10:00:00' },
      { id: 2, role: 'assistant', content: '被打断的部分正文', tools: [], partial: true, meta: { steered: true }, created_at: '2026-12-26 10:00:01' },
    ])
    const interrupted = wrapper.find('[data-testid="goal-chat-assistant-interrupted"]')
    expect(interrupted.exists()).toBe(true)
    expect(interrupted.text()).toBe('已中止（插队）')
    expect(wrapper.text()).not.toContain('实时生成中')
  })

  it('插队后旧 POST SSE 流随即结束：不误报「连接中断」，若后端新一轮仍在生成则自动重连', async () => {
    const cap = streamCapture()
    const reconnect = deferred<void>()
    vi.mocked(streamGet).mockReturnValue(reconnect.promise as any)
    const wrapper = await mountCoordinator([])
    await startGenerating(wrapper, cap)
    // 后端：新一轮仍在后台生成
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url.startsWith('/goals/4/coordinator/messages')) {
        return Promise.resolve({ messages: [], notices: [], agent_ready: true, generating: true })
      }
      if (url.startsWith('/goals/4/coordinator/summary')) {
        return Promise.resolve({ has_summary: false, summary: '', covered_id: null, model: '', updated_at: null, summary_tokens: 0 })
      }
      return Promise.reject(new Error('unexpected ' + url))
    })
    cap.emit({ type: 'steered', content: '用户新消息打断当前生成，开始新一轮' })
    await flushPromises()

    // 旧流结束（插队打断后后端继续新一轮，可能关掉旧连接）
    cap.stream.resolve()
    await flushPromises()

    expect(wrapper.find('[data-testid="goal-chat-steered"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-error"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('连接中断')
    // 按历史 generating 重连新一轮 GET 流：保持「生成中」
    expect(streamGet).toHaveBeenCalled()
    expect(String(vi.mocked(streamGet).mock.calls[0][0])).toBe('/goals/4/coordinator/stream?session_id=1')
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(true)
    expect(sendBtn(wrapper).text()).toBe('插队发送 ↑')
    reconnect.resolve()
    await flushPromises()
  })
})
