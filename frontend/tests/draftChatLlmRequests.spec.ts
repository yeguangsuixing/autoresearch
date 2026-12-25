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
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { draftId: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, getDraftLlmRequests, listTrainingEnvs, streamRequest } from '../src/api/client'
import ChatView from '../src/views/ChatView.vue'
import LlmRequestDialog from '../src/components/LlmRequestDialog.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: { type: Boolean, default: false }, title: { type: String, default: '' } },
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

function baseMessages(): any[] {
  return [
    { role: 'user', content: '第一问', created_at: '2026-12-25 09:00:00' },
    { role: 'assistant', content: '回答一', created_at: '2026-12-25 09:01:00' },
    { role: 'user', content: '第二问', created_at: '2026-12-25 09:02:00' },
    { role: 'assistant', content: '回答二', created_at: '2026-12-25 09:03:00' },
  ]
}

function draftDto(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    kind: 'new',
    project_id: null,
    status: 'draft',
    confirming: false,
    env_id: 1,
    env: { id: 1, name: '训练机A', host: '10.0.0.1', port: 22, username: 'trainer', remote_root: '/tmp/a', reference_dir: '/data/ref' },
    test_env_id: null,
    test_env: null,
    breed_env_ids: [],
    breed_envs: [],
    values: ['声学项目', '语音降噪', '运行环境', '数据', '指标', '约束'],
    rows: [],
    tests: [],
    messages: baseMessages(),
    index: -1,
    ready: false,
    test_kind_options: [],
    task_type: 'generic',
    context: null,
    contract: null,
    ...overrides,
  }
}

function llmRequest(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    kind: 'chat',
    message_id: 0,
    turn_id: 1,
    round_no: 1,
    attempt_no: 1,
    status: 'success',
    model: 'gpt-test',
    provider: 'openai',
    base_url: 'https://api.example.com/v1',
    request_url: 'https://api.example.com/v1/chat/completions',
    request_headers: { Authorization: 'Bearer ***' },
    request_body: { model: 'gpt-test', messages: [] },
    prompt_segments: [
      { key: 'system_prompt', label: '系统提示词', source: 'system_prompt', text: '你是项目筹备助手。', empty: false },
    ],
    response_body: { content: '模型回答', finish_reason: 'stop', model: 'gpt-test' },
    error: '',
    duration_ms: 800,
    created_at: '2026-12-25 10:00:00',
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

interface MountOpts {
  /** 返回非 undefined 时覆盖默认草稿 GET 响应 */
  apiGet?: (url: string) => any
}

async function mountChat(draft: any = draftDto(), opts: MountOpts = {}) {
  vi.mocked(api.get).mockImplementation(async (url: string) => {
    if (opts.apiGet) {
      const custom = opts.apiGet(url)
      if (custom !== undefined) return JSON.parse(JSON.stringify(custom))
    }
    if (url === '/projects/chat-drafts/1') return JSON.parse(JSON.stringify(draft))
    return {}
  })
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
  await flushPromises()
  return wrapper
}

function captureStream() {
  const stream = deferred<void>()
  let onEvent: ((ev: any) => void) | null = null
  let lastPath = ''
  let lastBody: any = null
  let calls = 0
  vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
    calls += 1
    lastPath = path
    lastBody = body
    onEvent = cb
    return stream.promise
  }) as any)
  return {
    stream,
    emit: (ev: any) => onEvent?.(ev),
    path: () => lastPath,
    body: () => lastBody,
    calls: () => calls,
  }
}

function closeLlmDialog(wrapper: any) {
  const comp = wrapper.findComponent(LlmRequestDialog)
  comp.findComponent({ name: 'ElDialog' }).vm.$emit('update:modelValue', false)
}

function userMsgs(wrapper: any) {
  return wrapper.findAll('.msg.me')
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] })
  vi.mocked(getDraftLlmRequests).mockResolvedValue({ requests: [], turn_id: null, message_id: null, active: false } as any)
  vi.mocked(streamRequest).mockResolvedValue(undefined as any)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ChatView 消息 LLM 请求查看', () => {
  it('每条用户 / 助手消息下方都有查看 LLM 请求图标，时间仍保留', async () => {
    const wrapper = await mountChat()
    const msgs = wrapper.findAll('.msg')
    expect(msgs).toHaveLength(4)
    msgs.forEach((m) => {
      expect(m.find('[data-testid="chat-msg-time"]').exists()).toBe(true)
      const info = m.find('[data-testid="draft-chat-llm-info"]')
      expect(info.exists()).toBe(true)
      expect(info.attributes('aria-label')).toBe('查看 LLM 请求')
      expect(info.classes()).toContain('msg-action-btn')
      expect(m.find('.msg-actions').exists()).toBe(true)
    })
    wrapper.unmount()
  })

  it('点击用户消息信息图标以消息下标 messageId 查询并打开弹窗展示请求', async () => {
    vi.mocked(getDraftLlmRequests).mockResolvedValue({
      requests: [llmRequest({ message_id: 0 })],
      turn_id: 1,
      message_id: 0,
      active: false,
    } as any)
    const wrapper = await mountChat()
    await userMsgs(wrapper)[0].find('[data-testid="draft-chat-llm-info"]').trigger('click')
    await flushPromises()

    expect(getDraftLlmRequests).toHaveBeenCalledTimes(1)
    expect(getDraftLlmRequests).toHaveBeenCalledWith(1, { messageId: 0 })
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('草稿对话 · 查看 LLM 请求')
    expect(wrapper.find('[data-testid="llm-request-card-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('模型回答')
    // 已落库消息无实时提示、不再轮询
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)
    vi.advanceTimersByTime(3000)
    await flushPromises()
    expect(getDraftLlmRequests).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('点击助手消息的信息图标使用该助手消息自身的下标', async () => {
    const wrapper = await mountChat()
    const assistant = wrapper.findAll('.msg').filter((m) => !m.classes().includes('me'))
    await assistant[0].find('[data-testid="draft-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(getDraftLlmRequests).toHaveBeenCalledWith(1, { messageId: 1 })
    wrapper.unmount()
  })

  it('消息没有请求记录时展示空态', async () => {
    const wrapper = await mountChat()
    await userMsgs(wrapper)[0].find('[data-testid="draft-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-empty"]').text()).toBe('暂无 LLM 请求记录')
    wrapper.unmount()
  })

  it('加载失败时展示错误信息', async () => {
    vi.mocked(getDraftLlmRequests).mockRejectedValue(new Error('接口 500'))
    const wrapper = await mountChat()
    await userMsgs(wrapper)[0].find('[data-testid="draft-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-error"]').text()).toContain('接口 500')
    wrapper.unmount()
  })

  it('流式气泡信息按钮“查看本次请求”以 latest=1 打开弹窗', async () => {
    const stream = captureStream()
    const wrapper = await mountChat(draftDto({ messages: [] }))
    await wrapper.find('[data-testid="chat-input"]').setValue('现在进展如何？')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()

    const btn = wrapper.find('[data-testid="draft-chat-streaming-llm-info"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toContain('查看本次请求')
    await btn.trigger('click')
    await flushPromises()
    expect(getDraftLlmRequests).toHaveBeenCalledWith(1, { latest: true })
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('草稿对话 · 本轮 LLM 请求')
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(true)

    stream.emit({ type: 'done' })
    stream.stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('流式气泡信息按钮打开后每 1.5s 轮询：running → success 更新，结束后停止', async () => {
    const stream = captureStream()
    const wrapper = await mountChat(draftDto({ messages: [] }))
    await wrapper.find('[data-testid="chat-input"]').setValue('现在进展如何？')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()

    const running = llmRequest({ status: 'running', response_body: null, error: '' })
    const settled = llmRequest({ status: 'success', response_body: { content: '轮询得到的回答', finish_reason: 'stop' } })
    vi.mocked(getDraftLlmRequests).mockResolvedValueOnce({ requests: [running], active: true } as any)
    vi.mocked(getDraftLlmRequests).mockResolvedValueOnce({ requests: [settled], active: false } as any)
    vi.mocked(getDraftLlmRequests).mockResolvedValue({ requests: [settled], active: false } as any)

    await wrapper.find('[data-testid="draft-chat-streaming-llm-info"]').trigger('click')
    await flushPromises()

    expect(getDraftLlmRequests).toHaveBeenNthCalledWith(1, 1, { latest: true })
    expect(wrapper.find('[data-testid="llm-request-status-0"]').text()).toBe('请求中…')
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(true)

    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(getDraftLlmRequests).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="llm-request-status-0"]').text()).toBe('成功')
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('轮询得到的回答')
    expect(wrapper.find('[data-testid="llm-request-running-0"]').exists()).toBe(false)

    stream.emit({ type: 'done' })
    stream.stream.resolve()
    await flushPromises()
    vi.advanceTimersByTime(1500)
    await flushPromises()
    const callsAfterFinal = vi.mocked(getDraftLlmRequests).mock.calls.length
    expect(callsAfterFinal).toBeGreaterThanOrEqual(3)
    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(vi.mocked(getDraftLlmRequests).mock.calls.length).toBe(callsAfterFinal)
    expect(wrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('关闭弹窗后立即停止轮询', async () => {
    const stream = captureStream()
    const wrapper = await mountChat(draftDto({ messages: [] }))
    await wrapper.find('[data-testid="chat-input"]').setValue('问题')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()
    vi.mocked(getDraftLlmRequests).mockResolvedValue({ requests: [llmRequest({ status: 'running', response_body: null })], active: true } as any)

    await wrapper.find('[data-testid="draft-chat-streaming-llm-info"]').trigger('click')
    await flushPromises()
    expect(getDraftLlmRequests).toHaveBeenCalledTimes(1)

    closeLlmDialog(wrapper)
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(false)

    vi.advanceTimersByTime(6000)
    await flushPromises()
    expect(getDraftLlmRequests).toHaveBeenCalledTimes(1)

    stream.emit({ type: 'done' })
    stream.stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('重试记录（第 1 次失败、第 2 次成功）全部展示，带重试标记与第 2 次响应', async () => {
    vi.mocked(getDraftLlmRequests).mockResolvedValue({
      requests: [
        llmRequest({ id: 11, round_no: 1, attempt_no: 1, status: 'error', error: '上游超时', response_body: null }),
        llmRequest({ id: 12, round_no: 1, attempt_no: 2, status: 'success', response_body: { content: '重试后的回答' } }),
      ],
    } as any)
    const wrapper = await mountChat()
    await wrapper.findAll('.msg')[1].find('[data-testid="draft-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-card-0"]').text()).toContain('第 1 轮 · 第 1 次请求')
    expect(wrapper.find('[data-testid="llm-request-card-1"]').text()).toContain('第 1 轮 · 第 2 次请求')
    expect(wrapper.find('[data-testid="llm-request-retry-0"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="llm-request-retry-1"]').text()).toBe('重试')
    expect(wrapper.find('[data-testid="llm-request-status-0"]').text()).toBe('失败')
    expect(wrapper.find('[data-testid="llm-request-status-1"]').text()).toBe('成功')
    expect(wrapper.find('[data-testid="llm-request-error-text-0"]').text()).toContain('上游超时')
    expect(wrapper.find('[data-testid="llm-request-response-content-1"]').text()).toBe('重试后的回答')
    wrapper.unmount()
  })

  it('旧请求响应晚到时不会覆盖新打开消息的数据（令牌防串台）', async () => {
    const first = deferred<any>()
    const second = deferred<any>()
    vi.mocked(getDraftLlmRequests).mockImplementation(((draftId: number, params: any) => {
      if (params.messageId === 0) return first.promise
      if (params.messageId === 1) return second.promise
      return Promise.resolve({ requests: [] })
    }) as any)
    const wrapper = await mountChat()

    await wrapper.findAll('.msg')[0].find('[data-testid="draft-chat-llm-info"]').trigger('click')
    await flushPromises()
    closeLlmDialog(wrapper)
    await flushPromises()

    await wrapper.findAll('.msg')[1].find('[data-testid="draft-chat-llm-info"]').trigger('click')
    await flushPromises()
    second.resolve({ requests: [llmRequest({ id: 2, response_body: { content: '第二条消息的数据' } })] })
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('第二条消息的数据')

    first.resolve({ requests: [llmRequest({ id: 1, response_body: { content: '过期数据' } })] })
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('第二条消息的数据')
    expect(wrapper.find('[data-testid="llm-request-dialog"]').text()).not.toContain('过期数据')
    wrapper.unmount()
  })
})

describe('ChatView 最后一条用户消息编辑重发', () => {
  it('铅笔图标只出现在最后一条用户消息上', async () => {
    const wrapper = await mountChat()
    const pencils = wrapper.findAll('[data-testid="draft-chat-edit"]')
    expect(pencils).toHaveLength(1)
    const msgs = wrapper.findAll('.msg')
    expect(msgs[0].find('[data-testid="draft-chat-edit"]').exists()).toBe(false)
    expect(msgs[1].find('[data-testid="draft-chat-edit"]').exists()).toBe(false)
    expect(msgs[2].find('[data-testid="draft-chat-edit"]').exists()).toBe(true)
    expect(msgs[3].find('[data-testid="draft-chat-edit"]').exists()).toBe(false)
    expect(pencils[0].attributes('aria-label')).toBe('编辑并重新发送')
    wrapper.unmount()
  })

  it('发送中隐藏编辑铅笔', async () => {
    const stream = captureStream()
    const wrapper = await mountChat()
    await wrapper.find('[data-testid="chat-input"]').setValue('新问题')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="draft-chat-edit"]').exists()).toBe(false)

    stream.emit({ type: 'done' })
    stream.stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('草稿状态不可编辑（非 draft）时不显示编辑铅笔', async () => {
    const wrapper = await mountChat(draftDto({ status: 'confirmed' }))
    expect(wrapper.find('[data-testid="draft-chat-edit"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('点击铅笔显示预填当前内容的原地编辑器，且编辑期间不再显示铅笔', async () => {
    const wrapper = await mountChat()
    await wrapper.findAll('.msg')[2].find('[data-testid="draft-chat-edit"]').trigger('click')
    await flushPromises()
    const input = wrapper.find('[data-testid="draft-chat-edit-input"]')
    expect(input.exists()).toBe(true)
    expect((input.element as HTMLTextAreaElement).value).toBe('第二问')
    expect(wrapper.find('[data-testid="draft-chat-edit-save"]').text()).toBe('保存并重新发送')
    expect(wrapper.find('[data-testid="draft-chat-edit-cancel"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="draft-chat-edit"]').exists()).toBe(false)
    // 其他消息气泡仍正常显示
    expect(userMsgs(wrapper)[0].find('.bubble').text()).toContain('第一问')
    wrapper.unmount()
  })

  it('取消编辑后恢复原气泡并重新显示铅笔', async () => {
    const wrapper = await mountChat()
    await wrapper.findAll('.msg')[2].find('[data-testid="draft-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="draft-chat-edit-input"]').setValue('改了一半')
    await wrapper.find('[data-testid="draft-chat-edit-cancel"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="draft-chat-edit-input"]').exists()).toBe(false)
    expect(userMsgs(wrapper)[1].find('.bubble').text()).toContain('第二问')
    expect(wrapper.find('[data-testid="draft-chat-edit"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('内容为空时保存按钮禁用，输入后恢复可用', async () => {
    const wrapper = await mountChat()
    await wrapper.findAll('.msg')[2].find('[data-testid="draft-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="draft-chat-edit-input"]').setValue('   ')
    expect(wrapper.find('[data-testid="draft-chat-edit-save"]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-testid="draft-chat-edit-input"]').setValue('修改后的问题')
    expect(wrapper.find('[data-testid="draft-chat-edit-save"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('保存时以消息下标调用 edit-resend SSE 并发送 { text }', async () => {
    const stream = captureStream()
    const wrapper = await mountChat()
    await wrapper.findAll('.msg')[2].find('[data-testid="draft-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="draft-chat-edit-input"]').setValue('  修改后的问题  ')
    await wrapper.find('[data-testid="draft-chat-edit-save"]').trigger('click')
    await flushPromises()

    expect(stream.calls()).toBe(1)
    expect(stream.path()).toBe('/projects/chat-drafts/1/messages/2/edit-resend')
    expect(stream.body()).toEqual({ text: '修改后的问题' })
    expect(wrapper.find('[data-testid="chat-streaming"]').exists()).toBe(true)

    stream.emit({ type: 'done' })
    stream.stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('保存后乐观替换消息内容并移除其后的旧助手 / 工具消息', async () => {
    const stream = captureStream()
    const wrapper = await mountChat()
    await wrapper.findAll('.msg')[2].find('[data-testid="draft-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="draft-chat-edit-input"]').setValue('修改后的问题')
    await wrapper.find('[data-testid="draft-chat-edit-save"]').trigger('click')
    await flushPromises()

    const msgs = wrapper.findAll('.msg')
    expect(msgs).toHaveLength(3)
    expect(userMsgs(wrapper)[1].find('.bubble').text()).toContain('修改后的问题')
    expect(wrapper.text()).not.toContain('回答二')
    expect(wrapper.find('[data-testid="draft-chat-edit-input"]').exists()).toBe(false)

    stream.emit({ type: 'done' })
    stream.stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('SSE error 事件显示内联错误框、恢复编辑器并保留输入内容，同时重新拉取草稿', async () => {
    const stream = captureStream()
    const wrapper = await mountChat()
    const getCallsBefore = vi.mocked(api.get).mock.calls.length
    await wrapper.findAll('.msg')[2].find('[data-testid="draft-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="draft-chat-edit-input"]').setValue('会失败的问题')
    await wrapper.find('[data-testid="draft-chat-edit-save"]').trigger('click')
    await flushPromises()

    stream.emit({ type: 'error', error: '上游模型超时' })
    stream.stream.resolve()
    await flushPromises()

    const errorBox = wrapper.find('[data-testid="draft-chat-edit-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.attributes('role')).toBe('alert')
    expect(errorBox.text()).toContain('上游模型超时')
    // 不写入页面通用错误框
    expect(wrapper.find('[data-testid="chat-error"]').exists()).toBe(false)
    const input = wrapper.find('[data-testid="draft-chat-edit-input"]')
    expect(input.exists()).toBe(true)
    expect((input.element as HTMLTextAreaElement).value).toBe('会失败的问题')
    // 错误后重新拉取草稿
    const getCallsAfter = vi.mocked(api.get).mock.calls.length
    expect(getCallsAfter).toBeGreaterThan(getCallsBefore)
    wrapper.unmount()
  })

  it('streamRequest 抛错时同样显示内联错误框并恢复编辑器', async () => {
    vi.mocked(streamRequest).mockRejectedValue(new Error('网络错误'))
    const wrapper = await mountChat()
    await wrapper.findAll('.msg')[2].find('[data-testid="draft-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="draft-chat-edit-input"]').setValue('会失败的问题')
    await wrapper.find('[data-testid="draft-chat-edit-save"]').trigger('click')
    await flushPromises()

    const errorBox = wrapper.find('[data-testid="draft-chat-edit-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.text()).toContain('网络错误')
    expect(wrapper.find('[data-testid="draft-chat-edit-input"]').exists()).toBe(true)
    expect((wrapper.find('[data-testid="draft-chat-edit-input"]').element as HTMLTextAreaElement).value).toBe('会失败的问题')
    expect(wrapper.find('[data-testid="chat-error"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('编辑流 done 后重新拉取草稿并展示最新消息，编辑状态结束', async () => {
    const stream = captureStream()
    let draftCalls = 0
    const updated = draftDto({
      messages: [
        { role: 'user', content: '修改后的问题', created_at: '2026-12-25 09:00:00' },
        { role: 'assistant', content: '新回答', created_at: '2026-12-25 09:10:00' },
      ],
    })
    const wrapper = await mountChat(draftDto(), {
      apiGet: (url: string) => {
        if (url !== '/projects/chat-drafts/1') return undefined
        draftCalls += 1
        return draftCalls >= 2 ? updated : undefined
      },
    })
    await wrapper.findAll('.msg')[2].find('[data-testid="draft-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="draft-chat-edit-input"]').setValue('修改后的问题')
    await wrapper.find('[data-testid="draft-chat-edit-save"]').trigger('click')
    await flushPromises()

    stream.emit({ type: 'done' })
    stream.stream.resolve()
    await flushPromises()

    expect(draftCalls).toBeGreaterThanOrEqual(2)
    expect(wrapper.text()).toContain('新回答')
    expect(wrapper.find('[data-testid="chat-streaming"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="draft-chat-edit-input"]').exists()).toBe(false)
    // 完成后最后一条用户消息可再次编辑
    expect(wrapper.find('[data-testid="draft-chat-edit"]').exists()).toBe(true)
    expect(userMsgs(wrapper).length).toBe(1)
    wrapper.unmount()
  })

  it('编辑后的消息仍可点击信息图标，并以原下标查询', async () => {
    const stream = captureStream()
    const wrapper = await mountChat()
    await wrapper.findAll('.msg')[2].find('[data-testid="draft-chat-edit"]').trigger('click')
    await wrapper.find('[data-testid="draft-chat-edit-input"]').setValue('修改后的问题')
    await wrapper.find('[data-testid="draft-chat-edit-save"]').trigger('click')
    await flushPromises()
    stream.emit({ type: 'done' })
    stream.stream.resolve()
    await flushPromises()

    await userMsgs(wrapper)[1].find('[data-testid="draft-chat-llm-info"]').trigger('click')
    await flushPromises()
    expect(getDraftLlmRequests).toHaveBeenLastCalledWith(1, { messageId: 2 })
    wrapper.unmount()
  })
})
