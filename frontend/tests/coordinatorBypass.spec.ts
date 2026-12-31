import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', async () =>
  (await import('./helpers/mockApiClient')).apiClientMock({
    resolveUploadBlobUrl: vi.fn(() => Promise.resolve('blob:mock')),
  }),
)

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn(), prompt: vi.fn() },
}))

import { api, streamRequest, uploadChatFile } from '../src/api/client'
import CoordinatorChatPanel from '../src/components/CoordinatorChatPanel.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue
        ? h('div', { class: 'el-dialog' }, [slots.default ? slots.default() : null])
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

function history(messages: any[]) {
  return { messages: JSON.parse(JSON.stringify(messages)), notices: [], agent_ready: true }
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  localStorage.clear()
  vi.mocked(streamRequest).mockReset().mockResolvedValue(undefined as any)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('协调者旁路提问侧边栏', () => {
  it('从主消息打开侧边栏、支持多轮，且不写入主消息流', async () => {
    const mainMessages = [
      { id: 10, role: 'user', content: '主对话第一问', status: 'sent', created_at: '2026-12-26 10:00:00' },
      { id: 11, role: 'assistant', content: '主对话第一答', status: 'sent', created_at: '2026-12-26 10:01:00' },
    ]
    let byThread: any = { thread: null, messages: [] }
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url.startsWith('/goals/4/coordinator/messages')) {
        return Promise.resolve(history(mainMessages))
      }
      if (url.startsWith('/goals/4/coordinator/summary')) {
        return Promise.resolve({
          has_summary: false, summary: '', covered_id: null, model: '', updated_at: null, summary_tokens: 0,
        })
      }
      if (url.startsWith('/goals/4/coordinator/bypass-threads?')) {
        return Promise.resolve(JSON.parse(JSON.stringify(byThread)))
      }
      if (url === '/goals/4/coordinator/bypass-threads/55') {
        return Promise.resolve(JSON.parse(JSON.stringify(byThread)))
      }
      return Promise.reject(new Error('unexpected ' + url))
    })

    const calls: { path: string; body: any }[] = []
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      calls.push({ path, body })
      if (calls.length === 1) {
        cb({ type: 'user_message', message: { id: 101, role: 'user', content: '旁路问题', status: 'sent', created_at: '' } })
        cb({ type: 'reasoning', text: '旁路思考' })
        cb({ type: 'text', text: '旁路回答' })
        const assistant = {
          id: 102, role: 'assistant', content: '旁路回答', reasoning: '旁路思考',
          status: 'done', created_at: '', context_truncated: false,
        }
        byThread = {
          thread: { id: 55, anchor_message_id: 11, context_message_count: 2, generating: false },
          messages: [
            { id: 101, role: 'user', content: '旁路问题', status: 'sent', created_at: '' },
            assistant,
          ],
        }
        cb({
          type: 'done', message: assistant,
          usage: { context_tokens: 100, context_messages: 2, included_messages: 2, dropped_messages: 0, truncated: false },
        })
      } else {
        cb({ type: 'user_message', message: { id: 103, role: 'user', content: '继续问', status: 'sent', created_at: '' } })
        cb({ type: 'text', text: '第二轮旁路回答' })
        const assistant = {
          id: 104, role: 'assistant', content: '第二轮旁路回答', reasoning: '',
          status: 'done', created_at: '', context_truncated: false,
        }
        byThread = {
          thread: { id: 55, anchor_message_id: 11, context_message_count: 2, generating: false },
          messages: [
            ...byThread.messages,
            { id: 103, role: 'user', content: '继续问', status: 'sent', created_at: '' },
            assistant,
          ],
        }
        cb({
          type: 'done', message: assistant,
          usage: { context_tokens: 120, context_messages: 2, included_messages: 2, dropped_messages: 0, truncated: false },
        })
      }
      return Promise.resolve()
    }) as any)

    const wrapper = mount(CoordinatorChatPanel, {
      props: { goalId: 4, sessionId: 1, projectId: 7, sessionTitle: '与协调者对话', isDefault: false, goalMine: true },
      global: { stubs },
    })
    await flushPromises()
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]')).toHaveLength(2)
    const askButtons = wrapper.findAll('[data-testid="goal-chat-bypass-ask"]')
    expect(askButtons).toHaveLength(2)

    // 从第二条（协调者）消息打开侧边栏
    await askButtons[1].trigger('click')
    await flushPromises()
    const panel = wrapper.find('[data-testid="goal-chat-bypass-panel"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('上下文截至协调者第 2 条消息')
    expect(panel.text()).toContain('主对话第一答')
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]')).toHaveLength(2)
    expect(wrapper.find('.goal-chat-thread').text()).not.toContain('旁路回答')

    // 首轮旁路提问
    await panel.find('[data-testid="goal-chat-bypass-input"]').setValue('旁路问题')
    await panel.find('[data-testid="goal-chat-bypass-send"]').trigger('click')
    await flushPromises()
    expect(calls).toHaveLength(1)
    expect(calls[0].path).toBe('/goals/4/coordinator/bypass-threads')
    expect(calls[0].body).toMatchObject({ anchor_message_id: 11, text: '旁路问题', session_id: 1 })
    expect(panel.text()).toContain('旁路回答')
    expect(wrapper.findAll('[data-testid="goal-chat-bypass-msg-assistant"]')).toHaveLength(1)
    // 主消息流与主上下文完全不受影响
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]')).toHaveLength(2)
    expect(wrapper.find('.goal-chat-thread').text()).toContain('主对话第一答')
    expect(wrapper.find('.goal-chat-thread').text()).not.toContain('旁路回答')

    // 多轮追问
    await panel.find('[data-testid="goal-chat-bypass-input"]').setValue('继续问')
    await panel.find('[data-testid="goal-chat-bypass-send"]').trigger('click')
    await flushPromises()
    expect(calls).toHaveLength(2)
    expect(calls[1].path).toBe('/goals/4/coordinator/bypass-threads/55/messages/stream')
    expect(calls[1].body).toEqual({ text: '继续问' })
    expect(panel.text()).toContain('第二轮旁路回答')
    expect(wrapper.findAll('[data-testid="goal-chat-bypass-msg-assistant"]')).toHaveLength(2)
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]')).toHaveLength(2)

    // 关闭侧边栏后主对话仍在
    await panel.find('[data-testid="goal-chat-bypass-close"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-bypass-panel"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="goal-chat-msg"]')).toHaveLength(2)
    wrapper.unmount()
  })

  it('旁路提问输入框：附件按钮 + 选择文件 → chips → 发送体带 attachments；上下文占用与助手消息小注展示', async () => {
    let afterSendThread: any = null
    const mainMessages = [
      { id: 10, role: 'user', content: '主对话第一问', status: 'sent', created_at: '2026-12-26 10:00:00' },
      { id: 11, role: 'assistant', content: '主对话第一答', status: 'sent', created_at: '2026-12-26 10:01:00' },
    ]
    const existingThread = {
      thread: {
        id: 55,
        anchor_message_id: 11,
        context_message_count: 2,
        context_usage: {
          context_tokens: 64000,
          limit: 128000,
          context_messages: 12,
          included_messages: 8,
          dropped_messages: 4,
          truncated: true,
          percent: 50,
        },
        anchor_message: { id: 11, role: 'assistant', content: '主对话第一答（完整原文，超过一百四十字也不截断）', created_at: '2026-12-26 10:01:00' },
        generating: false,
      },
      messages: [
        {
          id: 101,
          role: 'user',
          content: '旁路问题',
          status: 'sent',
          created_at: '2026-12-26 10:05:00',
          attachments: [{ id: 31, filename: 'shot.png', mime: 'image/png', size: 2048, url: '/api/v1/uploads/31', kind: 'image' }],
        },
        {
          id: 102,
          role: 'assistant',
          content: '旁路回答',
          reasoning: '',
          status: 'done',
          created_at: '2026-12-26 10:05:10',
          context: { tokens: 64000, limit: 128000, percent: 50, messages: 12, included_messages: 8, dropped_messages: 4, truncated: true },
        },
      ],
      session_id: 1,
    }
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url.startsWith('/goals/4/coordinator/messages')) return Promise.resolve(history(mainMessages))
      if (url.startsWith('/goals/4/coordinator/summary')) {
        return Promise.resolve({ has_summary: false, summary: '', covered_id: null, model: '', updated_at: null, summary_tokens: 0 })
      }
      if (url.startsWith('/goals/4/coordinator/bypass-threads?')) return Promise.resolve(JSON.parse(JSON.stringify(existingThread)))
      if (url === '/goals/4/coordinator/bypass-threads/55') return Promise.resolve(JSON.parse(JSON.stringify(afterSendThread || existingThread)))
      return Promise.reject(new Error('unexpected ' + url))
    })
    vi.mocked(uploadChatFile).mockResolvedValue({ id: 42, filename: 'log.txt', mime: 'text/plain', size: 100, url: '/api/v1/uploads/42', kind: 'text' } as any)

    const calls: { path: string; body: any }[] = []
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      calls.push({ path, body })
      afterSendThread = JSON.parse(JSON.stringify(existingThread))
      afterSendThread.thread.context_usage = { context_tokens: 70000, limit: 128000, context_messages: 12, included_messages: 7, dropped_messages: 5, truncated: true, percent: 54.7 }
      afterSendThread.messages.push({ id: 202, role: 'user', content: body.text, status: 'sent', created_at: '', attachments: [{ id: 42, filename: 'log.txt', mime: 'text/plain', size: 100, url: '/api/v1/uploads/42', kind: 'text' }] })
      cb({
        type: 'done',
        message: { id: 203, role: 'assistant', content: '带附件的回答', reasoning: '', status: 'done', created_at: '', context: { tokens: 70000, limit: 128000, percent: 54.7, messages: 12, included_messages: 7, dropped_messages: 5, truncated: true } },
        usage: { context_tokens: 70000, limit: 128000, context_messages: 12, included_messages: 7, dropped_messages: 5, truncated: true, percent: 54.7 },
      })
      return Promise.resolve()
    }) as any)

    const wrapper = mount(CoordinatorChatPanel, {
      props: { goalId: 4, sessionId: 1, projectId: 7, sessionTitle: '与协调者对话', isDefault: false, goalMine: true },
      global: { stubs },
    })
    await flushPromises()
    const askButtons = wrapper.findAll('[data-testid="goal-chat-bypass-ask"]')
    await askButtons[1].trigger('click')
    await flushPromises()

    const panel = wrapper.find('[data-testid="goal-chat-bypass-panel"]')
    expect(panel.exists()).toBe(true)

    // 上下文占用条：来自 thread.context_usage（used / limit / percent / 送入条数 / 省略条数）
    const meter = panel.find('[data-testid="goal-chat-bypass-context-meter"]')
    expect(meter.exists()).toBe(true)
    expect(meter.text()).toContain('已用 64000 / 128000 tokens')
    expect(meter.text()).toContain('50%')
    expect(meter.text()).toContain('本次送入 8 条主对话历史')
    expect(panel.find('[data-testid="goal-chat-bypass-context-truncated"]').text()).toContain('已省略较早 4 条')

    // 助手消息小注
    expect(panel.find('[data-testid="goal-chat-bypass-msg-assistant"]').text()).toContain('上下文 50%')

    // 历史用户消息附件用 ChatAttachmentChips 渲染
    expect(panel.find('[data-testid="goal-chat-bypass-msg-user"]').find('[data-testid="bypass-attachment-chip"]').exists()).toBe(true)
    expect(panel.find('[data-testid="goal-chat-bypass-msg-user"]').text()).toContain('shot.png')

    // 附件按钮存在，选择文件 → uploadChatFile → chip，可移除
    expect(panel.find('[data-testid="goal-chat-bypass-attach"]').exists()).toBe(true)
    const fileInput = panel.find('[data-testid="goal-chat-bypass-attach-input"]')
    expect(fileInput.exists()).toBe(true)
    const file = new File(['hello'], 'log.txt', { type: 'text/plain' })
    Object.defineProperty(fileInput.element, 'files', { value: [file], configurable: true })
    await fileInput.trigger('change')
    await flushPromises()
    expect(uploadChatFile).toHaveBeenCalledWith(file)
    const chips = panel.findAll('[data-testid="goal-chat-bypass-attachment-chip"]')
    expect(chips).toHaveLength(1)
    expect(chips[0].text()).toContain('log.txt')

    // 发送：body 带 attachments:[42]，发送后清空待发 chips
    await panel.find('[data-testid="goal-chat-bypass-input"]').setValue('带上附件再问')
    await panel.find('[data-testid="goal-chat-bypass-send"]').trigger('click')
    await flushPromises()
    expect(calls).toHaveLength(1)
    expect(calls[0].path).toBe('/goals/4/coordinator/bypass-threads/55/messages/stream')
    expect(calls[0].body).toEqual({ text: '带上附件再问', attachments: [42] })
    expect(panel.findAll('[data-testid="goal-chat-bypass-attachment-chip"]')).toHaveLength(0)

    // done 事件 usage / message.context 实时更新上下文占用
    expect(meter.text()).toContain('已用 70000 / 128000 tokens')
    expect(meter.text()).toContain('55%')
    expect(panel.find('[data-testid="goal-chat-bypass-context-truncated"]').text()).toContain('已省略较早 5 条')
    wrapper.unmount()
  })

  it('旁路输入框 Ctrl+Enter 与 Meta+Enter 发送，普通 Enter 不发送', async () => {
    const mainMessages = [
      { id: 10, role: 'user', content: '主对话第一问', status: 'sent', created_at: '2026-12-26 10:00:00' },
      { id: 11, role: 'assistant', content: '主对话第一答', status: 'sent', created_at: '2026-12-26 10:01:00' },
    ]
    let byThread: any = { thread: null, messages: [] }
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url.startsWith('/goals/4/coordinator/messages')) return Promise.resolve(history(mainMessages))
      if (url.startsWith('/goals/4/coordinator/summary')) {
        return Promise.resolve({ has_summary: false, summary: '', covered_id: null, model: '', updated_at: null, summary_tokens: 0 })
      }
      if (url.startsWith('/goals/4/coordinator/bypass-threads?')) return Promise.resolve(JSON.parse(JSON.stringify(byThread)))
      if (url === '/goals/4/coordinator/bypass-threads/55') return Promise.resolve(JSON.parse(JSON.stringify(byThread)))
      return Promise.reject(new Error('unexpected ' + url))
    })

    const calls: { path: string; body: any }[] = []
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      calls.push({ path, body })
      byThread = {
        thread: { id: 55, anchor_message_id: 11, context_message_count: 2, generating: false },
        messages: [
          { id: 101, role: 'user', content: body.text, status: 'sent', created_at: '' },
          { id: 102, role: 'assistant', content: '旁路回答', reasoning: '', status: 'done', created_at: '' },
        ],
      }
      cb({ type: 'done', message: { id: 102, role: 'assistant', content: '旁路回答', reasoning: '', status: 'done', created_at: '' } })
      return Promise.resolve()
    }) as any)

    const wrapper = mount(CoordinatorChatPanel, {
      props: { goalId: 4, sessionId: 1, projectId: 7, sessionTitle: '与协调者对话', isDefault: false, goalMine: true },
      global: { stubs },
    })
    await flushPromises()
    await wrapper.findAll('[data-testid="goal-chat-bypass-ask"]')[1].trigger('click')
    await flushPromises()

    const panel = wrapper.find('[data-testid="goal-chat-bypass-panel"]')
    const input = panel.find('[data-testid="goal-chat-bypass-input"]')

    // 普通 Enter 不触发发送
    await input.setValue('普通回车不应发送')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(calls).toHaveLength(0)

    // Ctrl+Enter 发送
    await input.setValue('Ctrl 回车发送')
    await input.trigger('keydown', { key: 'Enter', ctrlKey: true })
    await flushPromises()
    expect(calls).toHaveLength(1)
    expect(calls[0].path).toBe('/goals/4/coordinator/bypass-threads')
    expect(calls[0].body).toMatchObject({ anchor_message_id: 11, text: 'Ctrl 回车发送' })

    // Meta+Enter 发送（第二轮）
    await input.setValue('Meta 回车发送')
    await input.trigger('keydown', { key: 'Enter', metaKey: true })
    await flushPromises()
    expect(calls).toHaveLength(2)
    expect(calls[1].path).toBe('/goals/4/coordinator/bypass-threads/55/messages/stream')
    expect(calls[1].body).toEqual({ text: 'Meta 回车发送' })
    wrapper.unmount()
  })
})
