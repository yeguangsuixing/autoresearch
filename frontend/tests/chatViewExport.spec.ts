import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  listTrainingEnvs: vi.fn(),
  createTrainingEnv: vi.fn(),
  updateTrainingEnv: vi.fn(),
  deleteTrainingEnv: vi.fn(),
  testTrainingEnv: vi.fn(),
  streamGet: vi.fn(),
  streamRequest: vi.fn(),
  bindProjectEnv: vi.fn(),
  bindProjectTestEnv: vi.fn(),
  bindProjectBreedEnvs: vi.fn(),
  bindDraftBreedEnvs: vi.fn(),
  validateDraftContract: vi.fn(),
  exportDraftChat: vi.fn(),
  getDraftLlmRequests: vi.fn(),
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
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { draftId: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { ElMessage } from 'element-plus/es/components/message/index'
import { ApiError, api, exportDraftChat, listTrainingEnvs, streamRequest } from '../src/api/client'
import ChatView from '../src/views/ChatView.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () => (props.modelValue ? h('div', { class: 'el-dialog' }, [slots.default ? slots.default() : []]) : null)
  },
})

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

function exportResult(overrides: Record<string, any> = {}): any {
  return {
    filename: 'draft-1-chat.md',
    content: '# 草稿对话\n\n- 用户: 你好',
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

async function mountChat(draft: any) {
  vi.mocked(api.get).mockResolvedValue(JSON.parse(JSON.stringify(draft)))
  vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
  const wrapper = mount(ChatView, {
    global: {
      stubs: {
        ContextMeter: true,
        DatasetEditorDialog: true,
        AskDetail: true,
        'el-dialog': ElDialogStub,
      },
    },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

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

describe('ChatView 导出 Markdown', () => {
  it('草稿加载后头部显示导出按钮，默认可用且与删除/暂存退出同处头部操作行', async () => {
    const wrapper = await mountChat(draftDto())
    const btn = wrapper.find('[data-testid="chat-export"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toBe('导出 Markdown')
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.attributes('title')).toContain('Markdown')
    const row = wrapper.find('.between .row')
    expect(row.find('[data-testid="chat-export"]').exists()).toBe(true)
    expect(row.find('[data-testid="chat-delete"]').exists()).toBe(true)
    expect(row.find('[data-testid="chat-pause-exit"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-export-error"]').exists()).toBe(false)
  })

  it('点击成功：以当前草稿 id 调用 exportDraftChat，下载返回的文件名与内容并提示成功', async () => {
    vi.mocked(exportDraftChat).mockResolvedValue(exportResult())
    const wrapper = await mountChat(draftDto({ id: 1 }))

    await wrapper.find('[data-testid="chat-export"]').trigger('click')
    await flushPromises()

    expect(exportDraftChat).toHaveBeenCalledTimes(1)
    expect(exportDraftChat).toHaveBeenCalledWith(1)
    expect(clickedDownload).toEqual(['draft-1-chat.md'])
    const blob = createObjectURLSpy.mock.calls[0][0] as Blob
    expect(blob.type).toBe('text/markdown;charset=utf-8')
    expect(await readBlob(blob)).toBe('# 草稿对话\n\n- 用户: 你好')
    expect(revokeObjectURLSpy).toHaveBeenCalledWith('blob:chat-export-1')
    expect(ElMessage.success).toHaveBeenCalledWith('已导出对话')
    expect(wrapper.find('[data-testid="chat-export-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-export"]').attributes('disabled')).toBeUndefined()
  })

  it('使用草稿 DTO 中的 id（非 1）调用导出接口', async () => {
    vi.mocked(exportDraftChat).mockResolvedValue(exportResult({ filename: 'draft-42-chat.md' }))
    const wrapper = await mountChat(draftDto({ id: 42 }))
    await wrapper.find('[data-testid="chat-export"]').trigger('click')
    await flushPromises()
    expect(exportDraftChat).toHaveBeenCalledWith(42)
    expect(clickedDownload).toEqual(['draft-42-chat.md'])
  })

  it('导出中禁用按钮并显示「导出中…」，完成后恢复并可再次导出', async () => {
    const pending = deferred<any>()
    vi.mocked(exportDraftChat).mockReturnValueOnce(pending.promise)
    const wrapper = await mountChat(draftDto())
    const btn = wrapper.find('[data-testid="chat-export"]')

    await btn.trigger('click')
    await flushPromises()
    expect(exportDraftChat).toHaveBeenCalledTimes(1)
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.text()).toBe('导出中…')
    expect(btn.attributes('title')).toContain('正在导出')

    pending.resolve(exportResult())
    await flushPromises()
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('导出 Markdown')
    expect(clickedDownload).toEqual(['draft-1-chat.md'])

    vi.mocked(exportDraftChat).mockResolvedValueOnce(exportResult({ filename: 'again.md' }))
    await btn.trigger('click')
    await flushPromises()
    expect(exportDraftChat).toHaveBeenCalledTimes(2)
    expect(clickedDownload).toEqual(['draft-1-chat.md', 'again.md'])
  })

  it('请求未返回时重复点击只触发一次导出（防抖/防重复点击）', async () => {
    const pending = deferred<any>()
    vi.mocked(exportDraftChat).mockReturnValue(pending.promise)
    const wrapper = await mountChat(draftDto())
    const btn = wrapper.find('[data-testid="chat-export"]')

    await btn.trigger('click')
    await btn.trigger('click')
    await btn.trigger('click')
    await flushPromises()
    expect(exportDraftChat).toHaveBeenCalledTimes(1)

    pending.resolve(exportResult())
    await flushPromises()
    expect(exportDraftChat).toHaveBeenCalledTimes(1)
    expect(clickedDownload).toEqual(['draft-1-chat.md'])
  })

  it('失败（403 detail）显示 chat-export-error 告警框，不下载不提示成功，并重新启用按钮', async () => {
    vi.mocked(exportDraftChat).mockRejectedValueOnce(new ApiError(403, '仅草稿创建者可导出对话'))
    const wrapper = await mountChat(draftDto())

    await wrapper.find('[data-testid="chat-export"]').trigger('click')
    await flushPromises()

    const err = wrapper.find('[data-testid="chat-export-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toBe('仅草稿创建者可导出对话')
    expect(err.attributes('role')).toBe('alert')
    expect(clickedDownload).toEqual([])
    expect(ElMessage.success).not.toHaveBeenCalled()
    const btn = wrapper.find('[data-testid="chat-export"]')
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('导出 Markdown')
  })

  it('失败（普通网络错误）同样显示错误信息并可重新点击', async () => {
    vi.mocked(exportDraftChat).mockRejectedValueOnce(new Error('网络错误'))
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-export-error"]').text()).toBe('网络错误')
    expect(wrapper.find('[data-testid="chat-export"]').attributes('disabled')).toBeUndefined()
    expect(clickedDownload).toEqual([])
  })

  it('失败后再次导出成功会清除错误条并正常下载', async () => {
    vi.mocked(exportDraftChat).mockRejectedValueOnce(new ApiError(500, '服务器错误'))
    const wrapper = await mountChat(draftDto())

    await wrapper.find('[data-testid="chat-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-export-error"]').text()).toBe('服务器错误')

    vi.mocked(exportDraftChat).mockResolvedValueOnce(exportResult())
    await wrapper.find('[data-testid="chat-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-export-error"]').exists()).toBe(false)
    expect(clickedDownload).toEqual(['draft-1-chat.md'])
    expect(ElMessage.success).toHaveBeenCalledWith('已导出对话')
  })

  it('后端未返回文件名时回退为 draft-chat.md', async () => {
    vi.mocked(exportDraftChat).mockResolvedValue(exportResult({ filename: '' }))
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-export"]').trigger('click')
    await flushPromises()
    expect(clickedDownload).toEqual(['draft-chat.md'])
    expect(await readBlob(createObjectURLSpy.mock.calls[0][0] as Blob)).toBe('# 草稿对话\n\n- 用户: 你好')
  })

  it('无论草稿是否有消息，导出按钮都存在', async () => {
    const empty = await mountChat(draftDto({ messages: [] }))
    expect(empty.find('[data-testid="chat-export"]').exists()).toBe(true)

    const withMsgs = await mountChat(
      draftDto({
        messages: [
          { role: 'user', content: '帮我建项目' },
          { role: 'assistant', content: '好的' },
        ],
      }),
    )
    expect(withMsgs.find('[data-testid="chat-export"]').exists()).toBe(true)
    expect(withMsgs.find('[data-testid="chat-export"]').attributes('disabled')).toBeUndefined()
  })

  it('页面提交锁定（pageLocked）时导出按钮仍可用，只读导出正常下载', async () => {
    vi.mocked(exportDraftChat).mockResolvedValue(exportResult({ filename: 'locked.md' }))
    const wrapper = await mountChat(draftDto({ status: 'confirming', confirming: true }))
    expect(wrapper.find('[data-testid="chat-confirm-locked-hint"]').exists()).toBe(true)
    const btn = wrapper.find('[data-testid="chat-export"]')
    expect(btn.attributes('disabled')).toBeUndefined()

    await btn.trigger('click')
    await flushPromises()
    expect(exportDraftChat).toHaveBeenCalledWith(1)
    expect(clickedDownload).toEqual(['locked.md'])
    expect(wrapper.find('[data-testid="chat-export-error"]').exists()).toBe(false)
  })

  it('发送消息流式响应进行中仍可导出（导出只读，不被发送状态禁用）', async () => {
    const stream = deferred<void>()
    vi.mocked(streamRequest).mockReturnValue(stream.promise as any)
    vi.mocked(exportDraftChat).mockResolvedValue(exportResult({ filename: 'sending.md' }))
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-input"]').setValue('帮我分析')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()
    const btn = wrapper.find('[data-testid="chat-export"]')
    expect(btn.attributes('disabled')).toBeUndefined()
    await btn.trigger('click')
    await flushPromises()
    expect(clickedDownload).toEqual(['sending.md'])
    stream.resolve()
    await flushPromises()
  })

  it('后端返回缺少 content 的结果时报「导出结果为空」，不下载并恢复按钮', async () => {
    vi.mocked(exportDraftChat).mockResolvedValueOnce({ filename: 'x.md', content: undefined } as any)
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-export"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-export-error"]').text()).toBe('导出结果为空')
    expect(clickedDownload).toEqual([])
    expect(wrapper.find('[data-testid="chat-export"]').attributes('disabled')).toBeUndefined()
  })

  it('导出请求返回前页面卸载时忽略结果，不下载不报错', async () => {
    const pending = deferred<any>()
    vi.mocked(exportDraftChat).mockReturnValue(pending.promise)
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-export"]').trigger('click')
    await flushPromises()
    wrapper.unmount()
    pending.resolve(exportResult())
    await flushPromises()
    expect(clickedDownload).toEqual([])
    expect(ElMessage.success).not.toHaveBeenCalled()
  })
})
