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

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

import { ElMessage } from 'element-plus/es/components/message/index'
import { ApiError, api, exportExperimentAgent } from '../src/api/client'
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
    status: 'done',
    active: false,
    model: 'gpt-test',
    started_at: '2026-12-23T07:00:00',
    finished_at: '2026-12-23T07:05:00',
    summary: '',
    error: '',
    context: { total: 32000, used: 12000, percent: 37.5, compact_ratio: 0.75, compact_trigger: 22000, compactions: 1 },
    events: [
      { seq: 1, type: 'user', content: '开始实验', status: 'sent' },
      { seq: 2, type: 'assistant', content: '实验已完成。' },
    ],
    ...overrides,
  }
}

function exportResult(overrides: Record<string, any> = {}): any {
  return {
    filename: 'experiment-123-agent-export.md',
    content: '# 执行者 Agent 记录\n\n- 用户: 开始实验',
    format: 'markdown',
    message_count: 2,
    ...overrides,
  }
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
  clickedDownload = []
  createObjectURLSpy = vi.fn(() => 'blob:exp-agent-export-1')
  revokeObjectURLSpy = vi.fn()
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: createObjectURLSpy })
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: revokeObjectURLSpy })
  clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    clickedDownload.push(this.download)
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
  wrappers = []
  clickSpy.mockRestore()
})

describe('ExperimentAgentDialog 导出 Markdown', () => {
  it('trace 加载后头部显示导出按钮，默认可用且标题说明 Markdown', async () => {
    const wrapper = await mountDialogReady()
    const btn = wrapper.find('[data-testid="exp-agent-export"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toBe('导出 Markdown')
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.attributes('title')).toContain('Markdown')
    // 与运行信息按钮同在头部元信息行
    expect(wrapper.find('.exp-agent-meta [data-testid="exp-agent-info-toggle"]').exists()).toBe(true)
    expect(wrapper.find('.exp-agent-meta [data-testid="exp-agent-export"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="exp-agent-export-error"]').exists()).toBe(false)
  })

  it('trace 加载失败时不显示导出按钮', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('网络错误'))
    const wrapper = mount(ExperimentAgentDialog, {
      props: { modelValue: true, experimentId: 123, serial: 5 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-load-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="exp-agent-export"]').exists()).toBe(false)
  })

  it('点击成功：以当前实验 id 调用 exportExperimentAgent，下载文件并提示成功，时间线保持不变', async () => {
    vi.mocked(exportExperimentAgent).mockResolvedValue(exportResult())
    const wrapper = await mountDialogReady()
    const eventsBefore = wrapper.findAll('[data-testid="exp-agent-event"]').length

    await wrapper.find('[data-testid="exp-agent-export"]').trigger('click')
    await flushPromises()

    expect(exportExperimentAgent).toHaveBeenCalledTimes(1)
    expect(exportExperimentAgent).toHaveBeenCalledWith(123)
    expect(clickedDownload).toEqual(['experiment-123-agent-export.md'])
    const blob = createObjectURLSpy.mock.calls[0][0] as Blob
    expect(blob.type).toBe('text/markdown;charset=utf-8')
    expect(await readBlob(blob)).toBe('# 执行者 Agent 记录\n\n- 用户: 开始实验')
    expect(revokeObjectURLSpy).toHaveBeenCalledWith('blob:exp-agent-export-1')
    expect(ElMessage.success).toHaveBeenCalledWith('已导出对话')
    expect(wrapper.find('[data-testid="exp-agent-export-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="exp-agent-event"]')).toHaveLength(eventsBefore)
    expect(wrapper.find('[data-testid="exp-agent-export"]').attributes('disabled')).toBeUndefined()
  })

  it('后端未返回文件名时使用默认文件名', async () => {
    vi.mocked(exportExperimentAgent).mockResolvedValue(exportResult({ filename: '' }))
    const wrapper = await mountDialogReady()
    await wrapper.find('[data-testid="exp-agent-export"]').trigger('click')
    await flushPromises()
    expect(clickedDownload).toEqual(['experiment-123-agent-export.md'])
  })

  it('导出中禁用按钮并显示「导出中…」，防止重复点击，完成后恢复', async () => {
    const pending = deferred<any>()
    vi.mocked(exportExperimentAgent).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady()
    const btn = wrapper.find('[data-testid="exp-agent-export"]')

    await btn.trigger('click')
    await flushPromises()
    expect(exportExperimentAgent).toHaveBeenCalledTimes(1)
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.text()).toBe('导出中…')
    expect(btn.attributes('title')).toContain('正在导出')

    await btn.trigger('click')
    await flushPromises()
    expect(exportExperimentAgent).toHaveBeenCalledTimes(1)

    pending.resolve(exportResult())
    await flushPromises()
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('导出 Markdown')
    expect(clickedDownload).toEqual(['experiment-123-agent-export.md'])
  })

  it('失败（403 detail / 网络错误）显示 exp-agent-export-error，不下载不提示成功，并重新启用按钮', async () => {
    vi.mocked(exportExperimentAgent).mockRejectedValueOnce(new ApiError(403, '仅实验所属目标创建者可导出记录'))
    const wrapper = await mountDialogReady()

    await wrapper.find('[data-testid="exp-agent-export"]').trigger('click')
    await flushPromises()

    const err = wrapper.find('[data-testid="exp-agent-export-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toBe('仅实验所属目标创建者可导出记录')
    expect(err.attributes('role')).toBe('alert')
    expect(clickedDownload).toEqual([])
    expect(ElMessage.success).not.toHaveBeenCalled()
    const btn = wrapper.find('[data-testid="exp-agent-export"]')
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('导出 Markdown')
    // 时间线仍正常显示
    expect(wrapper.findAll('[data-testid="exp-agent-event"]')).toHaveLength(2)

    vi.mocked(exportExperimentAgent).mockRejectedValueOnce(new Error('网络错误'))
    await btn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-export-error"]').text()).toBe('网络错误')
    expect(wrapper.find('[data-testid="exp-agent-export"]').attributes('disabled')).toBeUndefined()
  })

  it('失败后再次导出成功会清除错误条', async () => {
    vi.mocked(exportExperimentAgent).mockRejectedValueOnce(new ApiError(500, '服务器错误'))
    const wrapper = await mountDialogReady()

    await wrapper.find('[data-testid="exp-agent-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-export-error"]').text()).toBe('服务器错误')

    vi.mocked(exportExperimentAgent).mockResolvedValueOnce(exportResult())
    await wrapper.find('[data-testid="exp-agent-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-export-error"]').exists()).toBe(false)
    expect(clickedDownload).toEqual(['experiment-123-agent-export.md'])
  })

  it('后端返回缺少 content 的结果时报「导出结果为空」，不下载', async () => {
    vi.mocked(exportExperimentAgent).mockResolvedValueOnce({ filename: 'x.md', content: undefined } as any)
    const wrapper = await mountDialogReady()
    await wrapper.find('[data-testid="exp-agent-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-export-error"]').text()).toBe('导出结果为空')
    expect(clickedDownload).toEqual([])
    expect(wrapper.find('[data-testid="exp-agent-export"]').attributes('disabled')).toBeUndefined()
  })

  it('导出请求返回前切换实验时忽略旧结果，不下载', async () => {
    const pending = deferred<any>()
    vi.mocked(exportExperimentAgent).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady(makeTrace({ experiment_id: 123, serial: 5 }))

    await wrapper.find('[data-testid="exp-agent-export"]').trigger('click')
    await flushPromises()
    expect(exportExperimentAgent).toHaveBeenCalledWith(123)

    vi.mocked(api.get).mockResolvedValue(makeTrace({ experiment_id: 456, serial: 6 }))
    await wrapper.setProps({ experimentId: 456, serial: 6 })
    await flushPromises()

    pending.resolve(exportResult())
    await flushPromises()
    expect(clickedDownload).toEqual([])
    expect(wrapper.find('[data-testid="exp-agent-export-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-export"]').attributes('disabled')).toBeUndefined()
  })
})
