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
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn(), prompt: vi.fn() },
}))

import { api, streamRequest } from '../src/api/client'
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
})
