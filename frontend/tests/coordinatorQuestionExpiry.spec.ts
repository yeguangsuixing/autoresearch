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

import { api, steerCoordinatorMessage, streamGet, streamRequest } from '../src/api/client'
import type { CoordinatorHistory } from '../src/api/types'
import CoordinatorChatPanel from '../src/components/CoordinatorChatPanel.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue
        ? h('div', { class: 'el-dialog', 'data-testid': 'el-dialog' }, [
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

const QUESTIONS = [
  {
    id: 'q1',
    question: '本轮以哪个测试集为准？',
    options: [
      { label: '基准测试集', description: '' },
      { label: '唤醒测试集', description: '只看唤醒率' },
    ],
  },
  { id: 'q2', question: '最多跑几轮？', options: [] },
]

const PENDING = {
  id: 'q1',
  status: 'pending',
  purpose: '确认评估口径',
  created_at: '2026-12-24 20:10:00',
  questions: QUESTIONS,
}

const EXPIRED_409_DETAIL = '该问题已过期或已被新问题替代，请刷新后重新作答'

const ASK_USER_ASSISTANT = {
  id: 2,
  role: 'assistant',
  content: '需要确认两点',
  tools: [
    {
      name: 'ask_user',
      ok: true,
      summary: '已向用户提出 2 个问题，等待回答',
      purpose: '确认评估口径',
      args: { purpose: '确认评估口径', questions: QUESTIONS },
    },
  ],
  created_at: '2026-12-24 20:01:00',
}

const USER_BEFORE = { id: 1, role: 'user', content: '现在进展如何？', tools: [], created_at: '2026-12-24 20:00:00' }

function lastExpired(reason: string): any {
  return {
    id: 'q1',
    status: 'expired',
    reason,
    expired_at: '2026-12-24 20:30:00',
    purpose: '确认评估口径',
    questions: QUESTIONS,
  }
}

function history(overrides: Partial<CoordinatorHistory> = {}): CoordinatorHistory {
  return { messages: [], notices: [], agent_ready: true, ...overrides }
}

function errWithStatus(status: number, detail: string): any {
  const e: any = new Error(detail)
  e.status = status
  e.detail = detail
  return e
}

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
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

/** GET /goals/4/coordinator/messages 依次返回 handler 列表（用尽后重复最后一个） */
function mockHistory(...responses: Array<CoordinatorHistory | (() => CoordinatorHistory)>) {
  let idx = 0
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url.startsWith('/goals/4/coordinator/messages')) {
      const cur = responses[Math.min(idx, responses.length - 1)]
      idx += 1
      return Promise.resolve(typeof cur === 'function' ? cur() : cur)
    }
    if (url.startsWith('/goals/4/coordinator/summary')) {
      return Promise.resolve({ has_summary: false, summary: '', covered_id: null, model: '', updated_at: null, summary_tokens: 0 })
    }
    return Promise.resolve({})
  })
}

function messageCalls(): string[] {
  return vi
    .mocked(api.get)
    .mock.calls.map((c) => String(c[0]))
    .filter((u) => u.startsWith('/goals/4/coordinator/messages'))
}

async function mountCoordinator() {
  const wrapper = mount(CoordinatorChatPanel, {
    props: { goalId: 4, sessionId: 1, projectId: 7, sessionTitle: '与协调者对话', isDefault: false, goalMine: true },
    global: { stubs },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

function dialog(wrapper: any) {
  return wrapper.find('[data-testid="goal-chat-question-dialog"]')
}

function expiredTip(wrapper: any) {
  return wrapper.find('[data-testid="goal-chat-question-expired"]')
}

async function fillAllAnswers(wrapper: any) {
  await wrapper.find('[data-testid="goal-chat-question-option-0-0"]').trigger('click')
  await wrapper.find('[data-testid="goal-chat-question-answer-1"]').setValue('5 轮')
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  localStorage.clear()
  vi.mocked(streamRequest).mockReset().mockResolvedValue(undefined as any)
  vi.mocked(streamGet).mockReset().mockResolvedValue(undefined as any)
  vi.mocked(api.post).mockReset().mockResolvedValue({ ok: true, active: true, queued: 1 })
  vi.mocked(steerCoordinatorMessage).mockReset().mockResolvedValue({
    ok: true,
    steered: true,
    active: true,
    message_id: 77,
    session_id: 1,
    queued: true,
  } as any)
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

describe('协调者提问过期处理', () => {
  it('pending_question 带 id：弹窗出现，作答走 stream 且 body 含 question_id', async () => {
    mockHistory(
      history({ messages: [], pending_question: PENDING as any }),
      history({ messages: [], pending_question: null, question_state: { pending: null, last_expired: lastExpired('answered'), answered: true } }),
    )
    const wrapper = await mountCoordinator()
    expect(dialog(wrapper).exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-question-purpose"]').text()).toContain('确认评估口径')

    await fillAllAnswers(wrapper)
    await wrapper.find('[data-testid="goal-chat-question-submit"]').trigger('click')
    await flushPromises()

    expect(streamRequest).toHaveBeenCalledTimes(1)
    const [path, body] = vi.mocked(streamRequest).mock.calls[0] as any[]
    expect(path).toBe('/goals/4/coordinator/messages/stream?session_id=1')
    expect(body.question_id).toBe('q1')
    expect(body.text).toContain('问题1：本轮以哪个测试集为准？\n回答：基准测试集')
    expect(body.text).toContain('问题2：最多跑几轮？\n回答：5 轮')
    expect(dialog(wrapper).exists()).toBe(false)
    // 作答后历史刷新带回 last_expired(answered)：显示已回答的过期提示
    const tip = expiredTip(wrapper)
    expect(tip.exists()).toBe(true)
    expect(tip.text()).toBe('该问题已过期：已回答')
  })

  it('生成中作答：走 queue 且 body 含 question_id', async () => {
    const cap = streamCapture()
    mockHistory(history({ messages: [] }))
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: true, queued: 1 } as any)
    const wrapper = await mountCoordinator()

    // 先发起一轮生成（stream 挂起 → 生成中）
    await wrapper.find('[data-testid="goal-chat-input"]').setValue('先推进一版')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-streaming"]').exists()).toBe(true)

    // 生成中协调者提问（question 事件带 id）→ 弹窗出现；此时作答走 queue 接口
    cap.emit({ type: 'question', id: 'q1', purpose: '确认评估口径', questions: QUESTIONS })
    await flushPromises()
    expect(dialog(wrapper).exists()).toBe(true)

    await fillAllAnswers(wrapper)
    await wrapper.find('[data-testid="goal-chat-question-submit"]').trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledTimes(1)
    const [url, body] = vi.mocked(api.post).mock.calls[0] as any[]
    expect(url).toBe('/goals/4/coordinator/messages/queue?session_id=1')
    expect(body.question_id).toBe('q1')
    expect(body.text).toContain('回答：基准测试集')
    expect(steerCoordinatorMessage).not.toHaveBeenCalled()
    cap.stream.resolve()
    await flushPromises()
  })

  it('pending_question 为 null 且 last_expired.reason=new_event：不弹窗、不回退历史，显示过期提示', async () => {
    mockHistory(
      history({
        messages: [USER_BEFORE, ASK_USER_ASSISTANT],
        pending_question: null,
        question_state: { pending: null, last_expired: lastExpired('new_event'), answered: false },
      }),
    )
    const wrapper = await mountCoordinator()
    // 不再从历史 ask_user 工具调用复活已过期的问题
    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-pending-question"]').exists()).toBe(false)
    const tip = expiredTip(wrapper)
    expect(tip.exists()).toBe(true)
    expect(tip.text()).toContain('已过期')
    expect(tip.text()).toContain('期间有新事件，协调者已继续推进')
    // 提示挂在最后一条带 ask_user 的助手消息下方（与工具卡片同一条消息内）
    const holder = tip.element.parentElement as HTMLElement
    expect(holder.querySelector('[data-testid="goal-chat-ask-questions"]')).not.toBeNull()
    wrapper.unmount()
  })

  it.each([
    ['answered', '已回答'],
    ['new_event', '期间有新事件，协调者已继续推进'],
    ['user_message', '你已发送新消息'],
    ['replaced', '已被新问题替代'],
    ['terminal', '目标已结束'],
    ['timeout', '等待超时'],
  ])('last_expired.reason=%s 映射为中文「%s」', async (reason, label) => {
    mockHistory(
      history({
        messages: [USER_BEFORE, ASK_USER_ASSISTANT],
        pending_question: null,
        question_state: { pending: null, last_expired: lastExpired(reason), answered: reason === 'answered' },
      }),
    )
    const wrapper = await mountCoordinator()
    expect(dialog(wrapper).exists()).toBe(false)
    const tip = expiredTip(wrapper)
    expect(tip.exists()).toBe(true)
    expect(tip.text()).toBe(`该问题已过期：${label}`)
  })

  it('done 事件 pending_question 为 null：关闭本地已打开的提问弹窗', async () => {
    const cap = streamCapture()
    mockHistory(history({ messages: [] }), history({ messages: [] }))
    const wrapper = await mountCoordinator()

    await wrapper.find('[data-testid="goal-chat-input"]').setValue('下一步怎么做？')
    await wrapper.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    expect(vi.mocked(streamRequest)).toHaveBeenCalledTimes(1)
    expect(vi.mocked(streamRequest).mock.calls[0][1]).not.toHaveProperty('question_id')

    cap.emit({ type: 'question', id: 'q9', purpose: '确认评估口径', questions: QUESTIONS })
    await flushPromises()
    expect(dialog(wrapper).exists()).toBe(true)

    cap.emit({ type: 'done', message: { id: 9, role: 'assistant', content: '好的', tools: [], created_at: '2026-12-24 20:20:00' }, pending_question: null })
    cap.stream.resolve()
    await flushPromises()

    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-pending-question"]').exists()).toBe(false)
  })

  it('409（stream 请求抛错）：关闭弹窗、错误区提示并刷新历史，不把答案回填输入框', async () => {
    mockHistory(
      history({ messages: [], pending_question: PENDING as any }),
      history({
        messages: [USER_BEFORE, ASK_USER_ASSISTANT],
        pending_question: null,
        question_state: { pending: null, last_expired: lastExpired('timeout'), answered: false },
      }),
    )
    vi.mocked(streamRequest).mockRejectedValue(errWithStatus(409, EXPIRED_409_DETAIL))
    const wrapper = await mountCoordinator()
    expect(dialog(wrapper).exists()).toBe(true)
    const before = messageCalls().length

    await fillAllAnswers(wrapper)
    await wrapper.find('[data-testid="goal-chat-question-submit"]').trigger('click')
    await flushPromises()

    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-pending-question"]').exists()).toBe(false)
    const err = wrapper.find('[data-testid="goal-chat-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain(EXPIRED_409_DETAIL)
    // 立即刷新历史，拿到 last_expired 并显示过期提示
    expect(messageCalls().length).toBeGreaterThan(before)
    expect(expiredTip(wrapper).text()).toBe('该问题已过期：等待超时')
    // 409 的答案不能回填到输入框，也不能自动重发
    expect((wrapper.find('[data-testid="goal-chat-input"]').element as HTMLTextAreaElement).value).toBe('')
    expect(streamRequest).toHaveBeenCalledTimes(1)
  })

  it('409（stream error 事件）：关闭弹窗、提示错误并刷新历史', async () => {
    mockHistory(
      history({ messages: [], pending_question: PENDING as any }),
      history({
        messages: [USER_BEFORE, ASK_USER_ASSISTANT],
        pending_question: null,
        question_state: { pending: null, last_expired: lastExpired('replaced'), answered: false },
      }),
    )
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return Promise.resolve().then(() => {
        cb({ type: 'error', status: 409, error: EXPIRED_409_DETAIL })
      })
    }) as any)
    const wrapper = await mountCoordinator()
    const before = messageCalls().length

    await fillAllAnswers(wrapper)
    await wrapper.find('[data-testid="goal-chat-question-submit"]').trigger('click')
    await flushPromises()

    expect(onEvent).not.toBeNull()
    expect(dialog(wrapper).exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-error"]').text()).toContain(EXPIRED_409_DETAIL)
    expect(messageCalls().length).toBeGreaterThan(before)
    expect(expiredTip(wrapper).text()).toBe('该问题已过期：已被新问题替代')
  })

  it('旧响应无 question_state 字段：仍走历史 ask_user 工具调用兜底恢复弹窗', async () => {
    mockHistory(
      history({
        messages: [USER_BEFORE, ASK_USER_ASSISTANT],
      }),
    )
    const wrapper = await mountCoordinator()
    expect(dialog(wrapper).exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-chat-question-text"]').text()).toContain('本轮以哪个测试集为准？')
    expect(expiredTip(wrapper).exists()).toBe(false)
  })
})
