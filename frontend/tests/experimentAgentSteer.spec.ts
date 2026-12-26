import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import type { ChatAttachment, ExperimentAgentTrace } from '../src/api/types'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  exportExperimentAgent: vi.fn(),
  exportExperimentReport: vi.fn(),
  cancelExperimentAgentMessage: vi.fn(),
  requestExperimentAgentCompact: vi.fn(),
  getExperimentAgentLlmRequests: vi.fn(),
  steerExperimentAgentMessage: vi.fn(),
  stopExperimentAgent: vi.fn(),
  uploadChatFile: vi.fn(),
  resolveUploadBlobUrl: vi.fn(() => Promise.resolve('blob:mock')),
  releaseUploadBlobUrl: vi.fn(),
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

import { ApiError, api, resolveUploadBlobUrl, steerExperimentAgentMessage, uploadChatFile } from '../src/api/client'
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

function makeTrace(overrides: Partial<ExperimentAgentTrace> = {}): ExperimentAgentTrace {
  return {
    experiment_id: 123,
    serial: 5,
    status: 'running',
    active: true,
    model: 'gpt-test',
    started_at: '2026-12-26T09:00:00',
    finished_at: null,
    summary: '',
    error: '',
    context: { total: 32000, used: 12000, percent: 37.5, compact_ratio: 0.75, compact_trigger: 22000, compactions: 0 },
    events: [
      { seq: 1, type: 'user', content: '开始实验', status: 'sent' },
      { seq: 2, type: 'assistant', content: '正在生成第一版分析…', partial: true, meta: { steered: true } },
    ],
    ...overrides,
  }
}

function imageAtt(id: number, filename = `img-${id}.png`): ChatAttachment {
  return { id, filename, mime: 'image/png', size: 64, url: `/api/v1/uploads/${id}`, kind: 'image' }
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

let wrappers: any[] = []

function mountDialog(trace: ExperimentAgentTrace, props: Record<string, any> = {}) {
  vi.mocked(api.get).mockResolvedValue(trace)
  const wrapper = mount(ExperimentAgentDialog, {
    props: { modelValue: true, experimentId: trace.experiment_id, serial: trace.serial, ...props },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
  wrappers.push(wrapper)
  return wrapper
}

async function mountDialogReady(trace: ExperimentAgentTrace = makeTrace(), props: Record<string, any> = {}) {
  const wrapper = mountDialog(trace, props)
  await flushPromises()
  return wrapper
}

function sendBtn(wrapper: any) {
  return wrapper.find('[data-testid="exp-agent-send"]')
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  vi.mocked(steerExperimentAgentMessage).mockResolvedValue({ ok: true, steered: true, seq: 10 })
  vi.mocked(resolveUploadBlobUrl).mockResolvedValue('blob:mock')
})

afterEach(() => {
  wrappers.forEach((w) => {
    try {
      w.unmount()
    } catch {
      /* already unmounted */
    }
  })
  wrappers = []
  vi.useRealTimers()
})

describe('ExperimentAgentDialog 运行中发送直接插队', () => {
  it('运行中发送：走 steerExperimentAgentMessage（含附件 id），不调用旧排队接口', async () => {
    vi.mocked(uploadChatFile).mockResolvedValue(imageAtt(41, 'shot.png'))
    const updated = makeTrace({
      events: [
        { seq: 1, type: 'user', content: '开始实验', status: 'sent' },
        { seq: 10, type: 'user', content: '改为降低学习率', status: 'queued', attachments: [imageAtt(41, 'shot.png')] },
      ],
    })
    vi.mocked(api.get).mockResolvedValueOnce(makeTrace()).mockResolvedValue(updated)
    const wrapper = mountDialog(makeTrace())
    await flushPromises()

    const fileInput = wrapper.find('[data-testid="exp-agent-attach-input"]')
    Object.defineProperty(fileInput.element, 'files', {
      value: [new File(['x'], 'shot.png', { type: 'image/png' })],
      configurable: true,
    })
    await fileInput.trigger('change')
    await flushPromises()
    expect(
      wrapper.find('[data-testid="exp-agent-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists(),
    ).toBe(true)

    await wrapper.find('[data-testid="exp-agent-input"]').setValue('改为降低学习率')
    await sendBtn(wrapper).trigger('click')
    await flushPromises()

    expect(steerExperimentAgentMessage).toHaveBeenCalledTimes(1)
    expect(steerExperimentAgentMessage).toHaveBeenCalledWith(123, { text: '改为降低学习率', attachments: [41] })
    expect(api.post).not.toHaveBeenCalled()
    expect(api.post).not.toHaveBeenCalledWith('/experiments/123/agent-messages', expect.anything())
    // 插队接口成功后立即刷新一次 trace，新消息以 queued 状态出现在时间线
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(api.get).toHaveBeenLastCalledWith('/experiments/123/agent-trace')
  })

  it('插队成功：清空输入框与待发送附件、清草稿，按钮在请求期间禁用并显示「插队中…」', async () => {
    vi.mocked(uploadChatFile).mockResolvedValue(imageAtt(42, 'log.txt'))
    const pending = deferred<any>()
    vi.mocked(steerExperimentAgentMessage).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady()

    const fileInput = wrapper.find('[data-testid="exp-agent-attach-input"]')
    Object.defineProperty(fileInput.element, 'files', {
      value: [new File(['x'], 'log.txt', { type: 'text/plain' })],
      configurable: true,
    })
    await fileInput.trigger('change')
    await flushPromises()
    await wrapper.find('[data-testid="exp-agent-input"]').setValue('插队消息')
    await flushPromises()
    expect(localStorage.getItem('orbit.inputDraft.experiment.123')).toContain('插队消息')

    const btn = sendBtn(wrapper)
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('发送')
    await btn.trigger('click')
    await flushPromises()

    // 请求进行中：按钮禁用、文案「插队中…」，重复点击不发第二次请求
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.text()).toBe('插队中…')
    await btn.trigger('click')
    await flushPromises()
    expect(steerExperimentAgentMessage).toHaveBeenCalledTimes(1)

    pending.resolve({ ok: true, steered: true, seq: 11, queued: true })
    await flushPromises()

    expect((wrapper.find('[data-testid="exp-agent-input"]').element as HTMLTextAreaElement).value).toBe('')
    expect(wrapper.find('[data-testid="exp-agent-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(false)
    expect(localStorage.getItem('orbit.inputDraft.experiment.123') || '').not.toContain('插队消息')
    expect(btn.text()).toBe('发送')
    expect(wrapper.find('[data-testid="exp-agent-send-error"]').exists()).toBe(false)
  })

  it('插队失败（409 未运行）：错误显示在发送错误区，输入与附件保留，不刷新 trace', async () => {
    vi.mocked(uploadChatFile).mockResolvedValue(imageAtt(43, 'keep.png'))
    vi.mocked(steerExperimentAgentMessage).mockRejectedValueOnce(
      new ApiError(409, '执行者 Agent 当前未在运行，无法插队发送'),
    )
    const wrapper = await mountDialogReady()
    const fileInput = wrapper.find('[data-testid="exp-agent-attach-input"]')
    Object.defineProperty(fileInput.element, 'files', {
      value: [new File(['x'], 'keep.png', { type: 'image/png' })],
      configurable: true,
    })
    await fileInput.trigger('change')
    await flushPromises()
    await wrapper.find('[data-testid="exp-agent-input"]').setValue('稍后再插队')
    await sendBtn(wrapper).trigger('click')
    await flushPromises()

    const err = wrapper.find('[data-testid="exp-agent-send-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toBe('执行者 Agent 当前未在运行，无法插队发送')
    expect(err.attributes('role')).toBe('alert')
    expect((wrapper.find('[data-testid="exp-agent-input"]').element as HTMLTextAreaElement).value).toBe('稍后再插队')
    expect(wrapper.find('[data-testid="exp-agent-attach-dropzone"] [data-testid="chat-attachment-chip"]').exists()).toBe(true)
    expect(api.get).toHaveBeenCalledTimes(1)
    expect(sendBtn(wrapper).text()).toBe('发送')
    expect(sendBtn(wrapper).attributes('disabled')).toBeUndefined()
  })

  it('非运行中：发送按钮禁用，点击不调用插队也不调用排队接口', async () => {
    const wrapper = await mountDialogReady(makeTrace({ status: 'done', active: false }))
    expect((wrapper.find('[data-testid="exp-agent-input"]').element as HTMLTextAreaElement).disabled).toBe(true)
    expect(sendBtn(wrapper).attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="exp-agent-send-hint"]').text()).toBe('Agent 未在运行，无法发送消息')
    await sendBtn(wrapper).trigger('click')
    await flushPromises()
    expect(steerExperimentAgentMessage).not.toHaveBeenCalled()
    expect(api.post).not.toHaveBeenCalled()
  })

  it('时间线：status=queued 的插队用户事件显示「已插队」标签与撤回按钮（排在末尾）', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        events: [
          { seq: 1, type: 'user', content: '开始实验', status: 'sent' },
          { seq: 2, type: 'assistant', content: '正在生成…', partial: true, meta: { steered: true } },
          { seq: 3, type: 'status', content: '用户新消息打断当前生成，开始新一轮', meta: { kind: 'steered' } },
          { seq: 4, type: 'user', content: '改为降低学习率', status: 'queued' },
        ],
      }),
    )
    const events = wrapper.findAll('[data-testid="exp-agent-event"]')
    const last = events[events.length - 1]
    expect(last.attributes('data-type')).toBe('user')
    expect(last.text()).toContain('改为降低学习率')
    const chip = last.find('[data-testid="exp-agent-queued"]')
    expect(chip.exists()).toBe(true)
    expect(chip.text()).toBe('已插队 · 即将发送')
    expect(chip.text()).toContain('插队')
    const cancel = last.find('[data-testid="exp-agent-cancel-queued"]')
    expect(cancel.exists()).toBe(true)
    expect(cancel.text()).toBe('撤回')

    // 被中止那一轮的 assistant 部分正文标记为已中止，不再显示「运行中…」逐字生成
    const assistant = wrapper.find('[data-testid="exp-agent-event"][data-type="assistant"]')
    expect(assistant.text()).toContain('正在生成')
    expect(assistant.find('[data-testid="exp-agent-assistant-interrupted"]').text()).toBe('已中止（插队）')

    // meta.kind==='steered' 的 status 渲染为插队提示行，而非普通 status 行
    const steered = wrapper.find('[data-testid="exp-agent-steered"]')
    expect(steered.exists()).toBe(true)
    expect(steered.text()).toBe('已中断当前生成（插队）')
    expect(wrapper.find('[data-testid="exp-agent-status-event"]').exists()).toBe(false)
  })

  it('时间线：普通 status 事件仍按原文渲染，不带插队标记', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        events: [
          { seq: 1, type: 'status', content: '正在执行第 2 步' },
          { seq: 2, type: 'assistant', content: '完成' },
        ],
      }),
    )
    const statusLine = wrapper.find('[data-testid="exp-agent-status-event"]')
    expect(statusLine.exists()).toBe(true)
    expect(statusLine.text()).toBe('正在执行第 2 步')
    expect(wrapper.find('[data-testid="exp-agent-steered"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-assistant-interrupted"]').exists()).toBe(false)
  })

  it('提示文案与占位符包含「插队」「中止当前生成」', async () => {
    const wrapper = await mountDialogReady()
    const hint = wrapper.find('[data-testid="exp-agent-send-hint"]')
    expect(hint.text()).toBe('Agent 运行中发送会立即插队：中止当前生成并马上带上你的新消息开始下一轮')
    expect(hint.text()).toContain('插队')
    expect(hint.text()).toContain('中止当前生成')
    const placeholder = wrapper.find('[data-testid="exp-agent-input"]').attributes('placeholder') || ''
    expect(placeholder).toContain('插队')
    expect(placeholder).toContain('中止当前生成')
  })

  it('轮询中（不等待下一个轮询间隔）：插队成功后立即拉取 agent-trace', async () => {
    vi.useFakeTimers()
    vi.mocked(api.get).mockResolvedValue(makeTrace())
    const wrapper = mount(ExperimentAgentDialog, {
      props: { modelValue: true, experimentId: 123, serial: 5 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await vi.advanceTimersByTimeAsync(0)
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(1)

    await wrapper.find('[data-testid="exp-agent-input"]').setValue('马上换方向')
    await sendBtn(wrapper).trigger('click')
    await flushPromises()

    expect(steerExperimentAgentMessage).toHaveBeenCalledWith(123, { text: '马上换方向' })
    // 未推进任何轮询定时器，已由插队成功路径触发了一次立即刷新
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(api.get).toHaveBeenLastCalledWith('/experiments/123/agent-trace')

    // 随后轮询继续按固定间隔进行
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(3)
  })
})
