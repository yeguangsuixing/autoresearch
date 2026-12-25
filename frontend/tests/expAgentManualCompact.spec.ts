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

import { ApiError, api, requestExperimentAgentCompact } from '../src/api/client'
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
    started_at: '2026-12-23T07:00:00',
    finished_at: null,
    summary: '',
    error: '',
    context: { total: 32000, used: 12000, percent: 37.5, compact_ratio: 0.75, compact_trigger: 22000, compactions: 1 },
    events: [
      { seq: 1, type: 'user', content: '开始实验', status: 'sent' },
      { seq: 2, type: 'assistant', content: '正在运行中。' },
    ],
    ...overrides,
  }
}

function compactResult(seq = 9, overrides: Record<string, any> = {}): any {
  return { ok: true, queued: true, seq, ...overrides }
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

describe('ExperimentAgentDialog 手动压缩上下文', () => {
  it('运行中的 trace（active）在头部显示压缩上下文按钮，默认可用', async () => {
    const wrapper = await mountDialogReady()
    const btn = wrapper.find('.exp-agent-meta [data-testid="exp-agent-compact-btn"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toBe('压缩上下文')
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="exp-agent-export"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="exp-agent-compact-hint"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-compact-error"]').exists()).toBe(false)
  })

  it('trace 未在运行（active=false）时不显示压缩按钮', async () => {
    const wrapper = await mountDialogReady(makeTrace({ active: false, status: 'done' }))
    expect(wrapper.find('[data-testid="exp-agent-compact-btn"]').exists()).toBe(false)
  })

  it('无 trace（加载失败）时不显示压缩按钮', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('网络错误'))
    const wrapper = mount(ExperimentAgentDialog, {
      props: { modelValue: true, experimentId: 123, serial: 5 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-load-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="exp-agent-compact-btn"]').exists()).toBe(false)
  })

  it('点击以当前实验 id 调用 requestExperimentAgentCompact，成功后显示提示并保持可再次请求', async () => {
    vi.mocked(requestExperimentAgentCompact).mockResolvedValue(compactResult())
    const wrapper = await mountDialogReady()

    await wrapper.find('[data-testid="exp-agent-compact-btn"]').trigger('click')
    await flushPromises()

    expect(requestExperimentAgentCompact).toHaveBeenCalledTimes(1)
    expect(requestExperimentAgentCompact).toHaveBeenCalledWith(123)
    const hint = wrapper.find('[data-testid="exp-agent-compact-hint"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toBe('已请求压缩上下文，将在下一轮模型请求前执行')
    expect(wrapper.find('[data-testid="exp-agent-compact-error"]').exists()).toBe(false)
    const btn = wrapper.find('[data-testid="exp-agent-compact-btn"]')
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('压缩上下文')
  })

  it('请求进行中禁用按钮并显示「请求中…」，重复点击不会再次调用 API，完成后恢复', async () => {
    const pending = deferred<any>()
    vi.mocked(requestExperimentAgentCompact).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady()
    const btn = () => wrapper.find('[data-testid="exp-agent-compact-btn"]')

    await btn().trigger('click')
    await flushPromises()
    expect(requestExperimentAgentCompact).toHaveBeenCalledTimes(1)
    expect(btn().attributes('disabled')).toBeDefined()
    expect(btn().text()).toBe('请求中…')

    await btn().trigger('click')
    await flushPromises()
    expect(requestExperimentAgentCompact).toHaveBeenCalledTimes(1)

    pending.resolve(compactResult())
    await flushPromises()
    expect(btn().attributes('disabled')).toBeUndefined()
    expect(btn().text()).toBe('压缩上下文')
    expect(wrapper.find('[data-testid="exp-agent-compact-hint"]').exists()).toBe(true)
  })

  it('请求失败且无 detail 时显示通用错误条，不抛出未捕获异常并重新启用按钮', async () => {
    vi.mocked(requestExperimentAgentCompact).mockRejectedValueOnce(new Error(''))
    const wrapper = await mountDialogReady()

    await wrapper.find('[data-testid="exp-agent-compact-btn"]').trigger('click')
    await flushPromises()

    const err = wrapper.find('[data-testid="exp-agent-compact-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toBe('请求压缩失败，请稍后重试')
    expect(err.attributes('role')).toBe('alert')
    expect(wrapper.find('[data-testid="exp-agent-compact-hint"]').exists()).toBe(false)
    const btn = wrapper.find('[data-testid="exp-agent-compact-btn"]')
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('压缩上下文')
  })

  it('409 detail 错误直接显示后端 detail 文案', async () => {
    vi.mocked(requestExperimentAgentCompact).mockRejectedValueOnce(new ApiError(409, 'Agent 未在运行，无法压缩'))
    const wrapper = await mountDialogReady()

    await wrapper.find('[data-testid="exp-agent-compact-btn"]').trigger('click')
    await flushPromises()

    const err = wrapper.find('[data-testid="exp-agent-compact-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toBe('Agent 未在运行，无法压缩')
    expect(wrapper.find('[data-testid="exp-agent-compact-btn"]').attributes('disabled')).toBeUndefined()
  })

  it('失败后重试成功会清除错误条并显示成功提示', async () => {
    vi.mocked(requestExperimentAgentCompact).mockRejectedValueOnce(new ApiError(500, '服务器错误'))
    const wrapper = await mountDialogReady()

    await wrapper.find('[data-testid="exp-agent-compact-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-compact-error"]').text()).toBe('服务器错误')

    vi.mocked(requestExperimentAgentCompact).mockResolvedValueOnce(compactResult())
    await wrapper.find('[data-testid="exp-agent-compact-btn"]').trigger('click')
    await flushPromises()
    expect(requestExperimentAgentCompact).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="exp-agent-compact-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-compact-hint"]').text()).toBe('已请求压缩上下文，将在下一轮模型请求前执行')
  })

  it('请求返回前关闭弹窗时忽略过期成功结果，重新打开不显示旧提示', async () => {
    const pending = deferred<any>()
    vi.mocked(requestExperimentAgentCompact).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady()
    await wrapper.find('[data-testid="exp-agent-compact-btn"]').trigger('click')
    await flushPromises()
    expect(requestExperimentAgentCompact).toHaveBeenCalledTimes(1)

    await wrapper.setProps({ modelValue: false })
    await flushPromises()
    pending.resolve(compactResult())
    await flushPromises()

    vi.mocked(api.get).mockResolvedValue(makeTrace())
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-compact-hint"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-compact-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-compact-btn"]').attributes('disabled')).toBeUndefined()
  })

  it('请求返回前关闭弹窗时忽略过期失败结果，不显示错误条', async () => {
    const pending = deferred<any>()
    vi.mocked(requestExperimentAgentCompact).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady()
    await wrapper.find('[data-testid="exp-agent-compact-btn"]').trigger('click')
    await flushPromises()

    await wrapper.setProps({ modelValue: false })
    await flushPromises()
    pending.reject(new ApiError(409, 'Agent 未在运行，无法压缩'))
    await flushPromises()

    vi.mocked(api.get).mockResolvedValue(makeTrace())
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-compact-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-compact-btn"]').attributes('disabled')).toBeUndefined()
  })

  it('请求返回前切换实验时忽略旧成功结果，新实验不显示旧提示', async () => {
    const pending = deferred<any>()
    vi.mocked(requestExperimentAgentCompact).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady(makeTrace({ experiment_id: 123, serial: 5 }))
    await wrapper.find('[data-testid="exp-agent-compact-btn"]').trigger('click')
    await flushPromises()
    expect(requestExperimentAgentCompact).toHaveBeenCalledWith(123)

    vi.mocked(api.get).mockResolvedValue(makeTrace({ experiment_id: 456, serial: 6 }))
    await wrapper.setProps({ experimentId: 456, serial: 6 })
    await flushPromises()
    pending.resolve(compactResult())
    await flushPromises()

    expect(wrapper.find('[data-testid="exp-agent-compact-hint"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-compact-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-compact-btn"]').attributes('disabled')).toBeUndefined()
  })

  it('请求返回前切换实验时忽略旧失败结果，不污染新实验', async () => {
    const pending = deferred<any>()
    vi.mocked(requestExperimentAgentCompact).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady(makeTrace({ experiment_id: 123, serial: 5 }))
    await wrapper.find('[data-testid="exp-agent-compact-btn"]').trigger('click')
    await flushPromises()

    vi.mocked(api.get).mockResolvedValue(makeTrace({ experiment_id: 456, serial: 6 }))
    await wrapper.setProps({ experimentId: 456, serial: 6 })
    await flushPromises()
    pending.reject(new ApiError(409, 'Agent 未在运行，无法压缩'))
    await flushPromises()

    expect(wrapper.find('[data-testid="exp-agent-compact-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-compact-btn"]').attributes('disabled')).toBeUndefined()
  })

  it('切换实验时清除旧实验的成功提示与错误', async () => {
    vi.mocked(requestExperimentAgentCompact).mockResolvedValueOnce(compactResult())
    const wrapper = await mountDialogReady(makeTrace({ experiment_id: 123, serial: 5 }))
    await wrapper.find('[data-testid="exp-agent-compact-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-compact-hint"]').exists()).toBe(true)

    vi.mocked(api.get).mockResolvedValue(makeTrace({ experiment_id: 456, serial: 6 }))
    await wrapper.setProps({ experimentId: 456, serial: 6 })
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-compact-hint"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-compact-error"]').exists()).toBe(false)

    vi.mocked(requestExperimentAgentCompact).mockRejectedValueOnce(new ApiError(409, 'Agent 未在运行，无法压缩'))
    await wrapper.find('[data-testid="exp-agent-compact-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-compact-error"]').exists()).toBe(true)

    vi.mocked(api.get).mockResolvedValue(makeTrace({ experiment_id: 789, serial: 7 }))
    await wrapper.setProps({ experimentId: 789, serial: 7 })
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-compact-error"]').exists()).toBe(false)
  })
})
