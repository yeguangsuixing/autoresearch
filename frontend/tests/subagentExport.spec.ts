import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import type { Subagent, SubagentEvent, SubagentEventsResult } from '../src/api/types'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  exportSubagent: vi.fn(),
  getSubagentLlmRequests: vi.fn(),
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
import { ApiError, api, exportSubagent } from '../src/api/client'
import SubagentDialog from '../src/components/SubagentDialog.vue'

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

function makeSubagent(overrides: Partial<Subagent> = {}): Subagent {
  return {
    id: 9,
    goal_id: 4,
    title: '调研数据清洗',
    objective: '检查数据集中异常样本并给出处理建议',
    mode: 'background',
    status: 'done',
    summary: '发现 3 个异常样本',
    error: '',
    created_at: '2026-12-24 10:00:00',
    started_at: '2026-12-24 10:00:01',
    finished_at: '2026-12-24 10:05:00',
    updated_at: '2026-12-24 10:05:00',
    events_count: 1,
    last_event_at: null,
    ...overrides,
  }
}

function ev(seq: number, type: string, data: any): SubagentEvent {
  return { seq, type, data, created_at: '2026-12-24 10:00:01' }
}

function eventsRes(items: SubagentEvent[], status = 'done', summary = ''): SubagentEventsResult {
  return { items, status, summary }
}

function exportResult(overrides: Record<string, any> = {}): any {
  return {
    filename: 'subagent-9-export.md',
    content: '# 子 Agent 记录\n\n- 用户: 请调研数据集',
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

/** 便捷 mock：详情 + after_seq=0 事件响应（按 goalId/subagentId 动态路由） */
function mockDetail(gid = 4, sid = 9, detail: Subagent = makeSubagent({ id: sid, goal_id: gid })) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === `/goals/${gid}/subagents/${sid}`) return Promise.resolve(detail as any)
    if (url === `/goals/${gid}/subagents/${sid}/events?after_seq=0`) {
      return Promise.resolve(eventsRes([ev(1, 'user', { text: '请调研数据集' })]) as any)
    }
    return Promise.reject(new Error('unexpected ' + url))
  })
}

function mountDialog(props: Record<string, any> = {}) {
  const wrapper = mount(SubagentDialog, {
    props: { modelValue: true, goalId: 4, subagentId: 9, ...props },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
  wrappers.push(wrapper)
  return wrapper
}

async function mountDialogReady(props: Record<string, any> = {}) {
  mockDetail(props.goalId ?? 4, props.subagentId ?? 9)
  const wrapper = mountDialog(props)
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  clickedDownload = []
  createObjectURLSpy = vi.fn(() => 'blob:subagent-export-1')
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

describe('SubagentDialog 导出 Markdown', () => {
  it('子 Agent 加载后头部显示导出按钮，默认可用且位于头部元信息行', async () => {
    const wrapper = await mountDialogReady()
    const btn = wrapper.find('[data-testid="subagent-export"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toBe('导出 Markdown')
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.attributes('title')).toContain('Markdown')
    expect(wrapper.find('.subagent-meta [data-testid="subagent-export"]').exists()).toBe(true)
    expect(wrapper.find('.subagent-meta [data-testid="subagent-title"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="subagent-export-error"]').exists()).toBe(false)
  })

  it('加载中 / 缺少 id 时导出按钮禁用', async () => {
    const detailD = deferred<Subagent>()
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4/subagents/9') return detailD.promise as any
      if (url === '/goals/4/subagents/9/events?after_seq=0') return Promise.resolve(eventsRes([]) as any)
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = mountDialog()
    const btn = wrapper.find('[data-testid="subagent-export"]')
    expect(btn.exists()).toBe(true)
    expect(btn.attributes('disabled')).toBeDefined()

    detailD.resolve(makeSubagent())
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-export"]').attributes('disabled')).toBeUndefined()
  })

  it('点击成功：以当前 goalId / subagentId 调用 exportSubagent，下载文件并提示成功，时间线保持不变', async () => {
    vi.mocked(exportSubagent).mockResolvedValue(exportResult())
    const wrapper = await mountDialogReady()
    const eventsBefore = wrapper.findAll('[data-testid="subagent-event"]').length

    await wrapper.find('[data-testid="subagent-export"]').trigger('click')
    await flushPromises()

    expect(exportSubagent).toHaveBeenCalledTimes(1)
    expect(exportSubagent).toHaveBeenCalledWith(4, 9)
    expect(clickedDownload).toEqual(['subagent-9-export.md'])
    const blob = createObjectURLSpy.mock.calls[0][0] as Blob
    expect(blob.type).toBe('text/markdown;charset=utf-8')
    expect(await readBlob(blob)).toBe('# 子 Agent 记录\n\n- 用户: 请调研数据集')
    expect(revokeObjectURLSpy).toHaveBeenCalledWith('blob:subagent-export-1')
    expect(ElMessage.success).toHaveBeenCalledWith('已导出对话')
    expect(wrapper.find('[data-testid="subagent-export-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="subagent-event"]')).toHaveLength(eventsBefore)
    expect(wrapper.find('[data-testid="subagent-export"]').attributes('disabled')).toBeUndefined()
  })

  it('后端未返回文件名时使用默认文件名 subagent-export.md', async () => {
    vi.mocked(exportSubagent).mockResolvedValue(exportResult({ filename: '' }))
    const wrapper = await mountDialogReady()
    await wrapper.find('[data-testid="subagent-export"]').trigger('click')
    await flushPromises()
    expect(clickedDownload).toEqual(['subagent-export.md'])
  })

  it('导出中禁用按钮并显示「导出中…」，防止重复点击，完成后恢复', async () => {
    const pending = deferred<any>()
    vi.mocked(exportSubagent).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady()
    const btn = wrapper.find('[data-testid="subagent-export"]')

    await btn.trigger('click')
    await flushPromises()
    expect(exportSubagent).toHaveBeenCalledTimes(1)
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.text()).toBe('导出中…')
    expect(btn.attributes('title')).toContain('正在导出')

    await btn.trigger('click')
    await flushPromises()
    expect(exportSubagent).toHaveBeenCalledTimes(1)

    pending.resolve(exportResult())
    await flushPromises()
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('导出 Markdown')
    expect(clickedDownload).toEqual(['subagent-9-export.md'])
  })

  it('失败（403 detail / 网络错误）显示 subagent-export-error，不下载不提示成功，并重新启用按钮', async () => {
    vi.mocked(exportSubagent).mockRejectedValueOnce(new ApiError(403, '仅目标创建者可导出子 Agent 记录'))
    const wrapper = await mountDialogReady()

    await wrapper.find('[data-testid="subagent-export"]').trigger('click')
    await flushPromises()

    const err = wrapper.find('[data-testid="subagent-export-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toBe('仅目标创建者可导出子 Agent 记录')
    expect(err.attributes('role')).toBe('alert')
    expect(clickedDownload).toEqual([])
    expect(ElMessage.success).not.toHaveBeenCalled()
    const btn = wrapper.find('[data-testid="subagent-export"]')
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('导出 Markdown')
    // 时间线仍正常显示
    expect(wrapper.findAll('[data-testid="subagent-event"]')).toHaveLength(1)

    vi.mocked(exportSubagent).mockRejectedValueOnce(new Error('网络错误'))
    await btn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-export-error"]').text()).toBe('网络错误')
    expect(wrapper.find('[data-testid="subagent-export"]').attributes('disabled')).toBeUndefined()
  })

  it('后端返回缺少或空 content 时报「导出结果为空」，不下载并重新启用按钮', async () => {
    vi.mocked(exportSubagent).mockResolvedValueOnce(exportResult({ content: '' }))
    const wrapper = await mountDialogReady()
    await wrapper.find('[data-testid="subagent-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-export-error"]').text()).toBe('导出结果为空')
    expect(clickedDownload).toEqual([])
    expect(ElMessage.success).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="subagent-export"]').attributes('disabled')).toBeUndefined()

    vi.mocked(exportSubagent).mockResolvedValueOnce({ filename: 'x.md', content: undefined } as any)
    await wrapper.find('[data-testid="subagent-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-export-error"]').text()).toBe('导出结果为空')
    expect(clickedDownload).toEqual([])
    expect(wrapper.find('[data-testid="subagent-export"]').attributes('disabled')).toBeUndefined()
  })

  it('失败后再次导出成功会清除错误条', async () => {
    vi.mocked(exportSubagent).mockRejectedValueOnce(new ApiError(500, '服务器错误'))
    const wrapper = await mountDialogReady()

    await wrapper.find('[data-testid="subagent-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-export-error"]').text()).toBe('服务器错误')

    vi.mocked(exportSubagent).mockResolvedValueOnce(exportResult())
    await wrapper.find('[data-testid="subagent-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-export-error"]').exists()).toBe(false)
    expect(clickedDownload).toEqual(['subagent-9-export.md'])
  })

  it('关闭弹窗后旧导出响应被忽略，不下载不提示不报错；重新打开不残留错误', async () => {
    const pending = deferred<any>()
    vi.mocked(exportSubagent).mockReturnValue(pending.promise)
    const wrapper = await mountDialogReady()

    await wrapper.find('[data-testid="subagent-export"]').trigger('click')
    await flushPromises()
    expect(exportSubagent).toHaveBeenCalledWith(4, 9)

    await wrapper.setProps({ modelValue: false })
    await flushPromises()

    pending.resolve(exportResult())
    await flushPromises()
    expect(clickedDownload).toEqual([])
    expect(ElMessage.success).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="subagent-export-error"]').exists()).toBe(false)

    mockDetail()
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-export-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="subagent-export"]').attributes('disabled')).toBeUndefined()
    expect(clickedDownload).toEqual([])
  })

  it('导出请求返回前切换到另一个子 Agent 时忽略旧结果，且新弹窗可正常导出', async () => {
    const pending = deferred<any>()
    vi.mocked(exportSubagent).mockReturnValueOnce(pending.promise)
    const wrapper = await mountDialogReady()

    await wrapper.find('[data-testid="subagent-export"]').trigger('click')
    await flushPromises()
    expect(exportSubagent).toHaveBeenCalledWith(4, 9)

    mockDetail(4, 10, makeSubagent({ id: 10, goal_id: 4, title: '另一个子 Agent' }))
    await wrapper.setProps({ subagentId: 10 })
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-title"]').text()).toBe('另一个子 Agent')

    pending.resolve(exportResult())
    await flushPromises()
    expect(clickedDownload).toEqual([])
    expect(ElMessage.success).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="subagent-export-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="subagent-export"]').attributes('disabled')).toBeUndefined()

    vi.mocked(exportSubagent).mockResolvedValueOnce(exportResult({ filename: 'subagent-10-export.md' }))
    await wrapper.find('[data-testid="subagent-export"]').trigger('click')
    await flushPromises()
    expect(exportSubagent).toHaveBeenLastCalledWith(4, 10)
    expect(clickedDownload).toEqual(['subagent-10-export.md'])
  })
})
