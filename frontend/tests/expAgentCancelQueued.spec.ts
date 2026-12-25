import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import type { ExperimentAgentTrace } from '../src/api/types'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  exportExperimentAgent: vi.fn(),
  exportExperimentReport: vi.fn(),
  cancelExperimentAgentMessage: vi.fn(),
  requestExperimentAgentCompact: vi.fn(),
  getExperimentAgentLlmRequests: vi.fn(),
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

import { ApiError, api, cancelExperimentAgentMessage } from '../src/api/client'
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
    active: false,
    model: 'gpt-test',
    started_at: '2026-12-23T07:00:00',
    finished_at: null,
    summary: '',
    error: '',
    context: { total: 32000, used: 12000, percent: 37.5, compact_ratio: 0.75, compact_trigger: 22000, compactions: 1 },
    events: [
      { seq: 1, type: 'user', content: '开始实验', status: 'sent' },
      { seq: 2, type: 'user', content: '先暂停训练，检查日志', status: 'queued' },
      { seq: 3, type: 'user', content: '继续训练', status: 'sent' },
    ],
    ...overrides,
  }
}

function cancelResult(seq = 2, overrides: Record<string, any> = {}): any {
  return { ok: true, seq, status: 'cancelled', ...overrides }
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

function userEvents(wrapper: any) {
  return wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')
}

function queuedUserEvent(wrapper: any) {
  return userEvents(wrapper).find((w: any) => w.find('[data-testid="exp-agent-queued"]').exists())
}

beforeEach(() => {
  vi.clearAllMocks()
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
})

describe('ExperimentAgentDialog 撤回排队消息', () => {
  it('仅 queued 用户事件显示撤回按钮，sent / expired 不显示', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        events: [
          { seq: 1, type: 'user', content: '已发送', status: 'sent' },
          { seq: 2, type: 'user', content: '排队中', status: 'queued' },
          { seq: 3, type: 'user', content: '已过期', status: 'expired' },
        ],
      }),
    )
    const events = userEvents(wrapper)
    expect(events).toHaveLength(3)
    // 排队中的用户消息统一排在时间线末尾，其余消息保持原顺序
    expect(events[2].text()).toContain('排队中')
    expect(events[2].find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(true)
    expect(events[2].find('[data-testid="exp-agent-cancel-queued"]').text()).toBe('撤回')
    expect(events[2].find('[data-testid="exp-agent-cancel-queued"]').attributes('disabled')).toBeUndefined()
    expect(events[0].find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(false)
    expect(events[1].find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(false)
    // 既有排队标签保持不变
    expect(events[2].find('[data-testid="exp-agent-queued"]').text()).toBe('排队中 · 下一次模型请求前发送')
  })

  it('点击撤回以当前实验 id 与事件 seq 调用 cancelExperimentAgentMessage', async () => {
    vi.mocked(cancelExperimentAgentMessage).mockResolvedValue(cancelResult(2))
    const wrapper = await mountDialogReady()
    const ev = queuedUserEvent(wrapper)
    await ev.find('[data-testid="exp-agent-cancel-queued"]').trigger('click')
    await flushPromises()
    expect(cancelExperimentAgentMessage).toHaveBeenCalledTimes(1)
    expect(cancelExperimentAgentMessage).toHaveBeenCalledWith(123, 2)
  })

  it('撤回成功：排队标签变为已撤回，撤回按钮消失，气泡内容保留', async () => {
    vi.mocked(cancelExperimentAgentMessage).mockResolvedValue(cancelResult(2))
    const wrapper = await mountDialogReady()
    const ev = queuedUserEvent(wrapper)
    await ev.find('[data-testid="exp-agent-cancel-queued"]').trigger('click')
    await flushPromises()

    const updated = userEvents(wrapper).find((w: any) => w.text().includes('先暂停训练，检查日志'))!
    expect(updated.find('[data-testid="exp-agent-queued"]').exists()).toBe(false)
    expect(updated.find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(false)
    const chip = updated.find('[data-testid="exp-agent-cancelled"]')
    expect(chip.exists()).toBe(true)
    expect(chip.text()).toBe('已撤回')
    expect(updated.text()).toContain('先暂停训练，检查日志')
    expect(updated.find('[data-testid="exp-agent-cancel-error"]').exists()).toBe(false)
    // 其他用户事件不受影响
    const others = userEvents(wrapper).filter((w: any) => !w.text().includes('先暂停训练，检查日志'))
    expect(others).toHaveLength(2)
    others.forEach((w: any) => {
      expect(w.find('[data-testid="exp-agent-queued"]').exists()).toBe(false)
      expect(w.find('[data-testid="exp-agent-cancelled"]').exists()).toBe(false)
    })
  })

  it('撤回失败（409 detail）：显示 exp-agent-cancel-error，保留排队标签与按钮并重新启用', async () => {
    vi.mocked(cancelExperimentAgentMessage).mockRejectedValueOnce(new ApiError(409, '消息已发送，无法撤回'))
    const wrapper = await mountDialogReady()
    const ev = queuedUserEvent(wrapper)
    await ev.find('[data-testid="exp-agent-cancel-queued"]').trigger('click')
    await flushPromises()

    const updated = userEvents(wrapper).find((w: any) => w.text().includes('先暂停训练，检查日志'))!
    const err = updated.find('[data-testid="exp-agent-cancel-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toBe('消息已发送，无法撤回')
    expect(err.attributes('role')).toBe('alert')
    expect(updated.find('[data-testid="exp-agent-queued"]').exists()).toBe(true)
    expect(updated.find('[data-testid="exp-agent-cancelled"]').exists()).toBe(false)
    const btn = updated.find('[data-testid="exp-agent-cancel-queued"]')
    expect(btn.exists()).toBe(true)
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('撤回')
  })

  it('撤回失败（无 detail）：显示通用提示 撤回失败，请稍后重试，且不抛出未捕获异常', async () => {
    vi.mocked(cancelExperimentAgentMessage).mockRejectedValueOnce(new Error(''))
    const wrapper = await mountDialogReady()
    await queuedUserEvent(wrapper).find('[data-testid="exp-agent-cancel-queued"]').trigger('click')
    await flushPromises()
    const err = wrapper.find('[data-testid="exp-agent-cancel-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toBe('撤回失败，请稍后重试')
    expect(wrapper.find('[data-testid="exp-agent-queued"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="exp-agent-cancel-queued"]').attributes('disabled')).toBeUndefined()
  })

  it('撤回请求进行中禁用按钮并显示「撤回中…」，重复点击不会再次调用 API', async () => {
    const pending = deferred<any>()
    vi.mocked(cancelExperimentAgentMessage).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady()
    const btn = () => wrapper.find('[data-testid="exp-agent-cancel-queued"]')

    await btn().trigger('click')
    await flushPromises()
    expect(cancelExperimentAgentMessage).toHaveBeenCalledTimes(1)
    expect(btn().attributes('disabled')).toBeDefined()
    expect(btn().text()).toBe('撤回中…')

    await btn().trigger('click')
    await flushPromises()
    expect(cancelExperimentAgentMessage).toHaveBeenCalledTimes(1)

    pending.resolve(cancelResult(2))
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-cancelled"]').exists()).toBe(true)
  })

  it('trace 中状态为 cancelled 的用户事件直接显示已撤回，不显示排队标签和撤回按钮', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        events: [
          { seq: 1, type: 'user', content: '已撤回的消息', status: 'cancelled' },
          { seq: 2, type: 'user', content: '已发送的消息', status: 'sent' },
        ],
      }),
    )
    const events = userEvents(wrapper)
    expect(events).toHaveLength(2)
    expect(events[0].find('[data-testid="exp-agent-queued"]').exists()).toBe(false)
    expect(events[0].find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(false)
    const chip = events[0].find('[data-testid="exp-agent-cancelled"]')
    expect(chip.exists()).toBe(true)
    expect(chip.text()).toBe('已撤回')
    expect(events[1].find('[data-testid="exp-agent-cancelled"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(false)
  })

  it('失败后再次撤回成功会清除错误条并变为已撤回', async () => {
    vi.mocked(cancelExperimentAgentMessage).mockRejectedValueOnce(new ApiError(500, '服务器错误'))
    const wrapper = await mountDialogReady()

    await wrapper.find('[data-testid="exp-agent-cancel-queued"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-cancel-error"]').text()).toBe('服务器错误')
    expect(wrapper.find('[data-testid="exp-agent-cancel-queued"]').attributes('disabled')).toBeUndefined()

    vi.mocked(cancelExperimentAgentMessage).mockResolvedValueOnce(cancelResult(2))
    await wrapper.find('[data-testid="exp-agent-cancel-queued"]').trigger('click')
    await flushPromises()
    expect(cancelExperimentAgentMessage).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="exp-agent-cancel-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-queued"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-cancelled"]').text()).toBe('已撤回')
  })

  it('请求返回前关闭弹窗时忽略过期结果', async () => {
    const pending = deferred<any>()
    vi.mocked(cancelExperimentAgentMessage).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady()
    await wrapper.find('[data-testid="exp-agent-cancel-queued"]').trigger('click')
    await flushPromises()
    expect(cancelExperimentAgentMessage).toHaveBeenCalledTimes(1)

    await wrapper.setProps({ modelValue: false })
    await flushPromises()

    pending.resolve(cancelResult(2))
    await flushPromises()

    // 重新打开（加载仍为 queued 的 trace），旧结果不应把消息标成已撤回或报错
    vi.mocked(api.get).mockResolvedValue(makeTrace())
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-queued"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="exp-agent-cancelled"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-cancel-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-cancel-queued"]').attributes('disabled')).toBeUndefined()
  })

  it('请求返回前切换实验时忽略过期结果，不污染新实验同 seq 的排队事件', async () => {
    const pending = deferred<any>()
    vi.mocked(cancelExperimentAgentMessage).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady(makeTrace({ experiment_id: 123, serial: 5 }))
    await wrapper.find('[data-testid="exp-agent-cancel-queued"]').trigger('click')
    await flushPromises()
    expect(cancelExperimentAgentMessage).toHaveBeenCalledWith(123, 2)

    const otherTrace = makeTrace({
      experiment_id: 456,
      serial: 6,
      events: [{ seq: 2, type: 'user', content: '新实验的排队消息', status: 'queued' }],
    })
    vi.mocked(api.get).mockResolvedValue(otherTrace)
    await wrapper.setProps({ experimentId: 456, serial: 6 })
    await flushPromises()

    pending.resolve(cancelResult(2))
    await flushPromises()

    expect(wrapper.find('[data-testid="exp-agent-queued"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="exp-agent-cancelled"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-cancel-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-cancel-queued"]').attributes('disabled')).toBeUndefined()
  })

  it('切换实验后旧实验的失败结果不会在新实验中显示错误条', async () => {
    const pending = deferred<any>()
    vi.mocked(cancelExperimentAgentMessage).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady(makeTrace({ experiment_id: 123, serial: 5 }))
    await wrapper.find('[data-testid="exp-agent-cancel-queued"]').trigger('click')
    await flushPromises()

    const otherTrace = makeTrace({
      experiment_id: 456,
      serial: 6,
      events: [{ seq: 2, type: 'user', content: '新实验的排队消息', status: 'queued' }],
    })
    vi.mocked(api.get).mockResolvedValue(otherTrace)
    await wrapper.setProps({ experimentId: 456, serial: 6 })
    await flushPromises()

    pending.reject(new ApiError(404, '消息不存在'))
    await flushPromises()

    expect(wrapper.find('[data-testid="exp-agent-cancel-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-queued"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="exp-agent-cancel-queued"]').attributes('disabled')).toBeUndefined()
  })

  it('多条排队消息：只撤回被点击的那一条', async () => {
    vi.mocked(cancelExperimentAgentMessage).mockResolvedValue(cancelResult(4))
    const wrapper = await mountDialogReady(
      makeTrace({
        events: [
          { seq: 2, type: 'user', content: '第一条排队', status: 'queued' },
          { seq: 4, type: 'user', content: '第二条排队', status: 'queued' },
        ],
      }),
    )
    const events = userEvents(wrapper)
    await events[1].find('[data-testid="exp-agent-cancel-queued"]').trigger('click')
    await flushPromises()
    expect(cancelExperimentAgentMessage).toHaveBeenCalledWith(123, 4)

    const after = userEvents(wrapper)
    const kept = after.find((w: any) => w.text().includes('第一条排队'))!
    const cancelled = after.find((w: any) => w.text().includes('第二条排队'))!
    expect(kept.find('[data-testid="exp-agent-queued"]').exists()).toBe(true)
    expect(kept.find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(true)
    expect(cancelled.find('[data-testid="exp-agent-cancelled"]').exists()).toBe(true)
    expect(cancelled.find('[data-testid="exp-agent-queued"]').exists()).toBe(false)
    expect(cancelled.find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(false)
  })

  it('排队中的用户消息固定显示在时间线末尾，后续 status/助手事件不会把它挤到中间', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        events: [
          { seq: 1, type: 'user', content: '已发送的消息', status: 'sent' },
          { seq: 2, type: 'user', content: '排队消息', status: 'queued' },
          { seq: 3, type: 'status', content: '正在执行第 2 步' },
          { seq: 4, type: 'assistant', content: '阶段回复' },
        ],
      }),
    )
    const rows = wrapper.findAll('[data-testid="exp-agent-event"]')
    expect(rows).toHaveLength(4)
    expect(rows.slice(0, 3).map((r: any) => r.attributes('data-type'))).toEqual(['user', 'status', 'assistant'])
    const last = rows[rows.length - 1]
    expect(last.attributes('data-type')).toBe('user')
    expect(last.text()).toContain('排队消息')
    expect(last.find('[data-testid="exp-agent-queued"]').exists()).toBe(true)
    expect(last.find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(true)
  })
})
