import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  listTrainingEnvs: vi.fn(),
  bindDraftBreedEnvs: vi.fn(),
  validateDraftContract: vi.fn(),
  getDraftLlmRequests: vi.fn(),
  streamGet: vi.fn(),
  streamRequest: vi.fn(),
  exportDraftChat: vi.fn(),
  exportExperimentAgent: vi.fn(),
  exportExperimentReport: vi.fn(),
  cancelExperimentAgentMessage: vi.fn(),
  requestExperimentAgentCompact: vi.fn(),
  getExperimentAgentLlmRequests: vi.fn(),
  exportSubagent: vi.fn(),
  getSubagentLlmRequests: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn(), prompt: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { draftId: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { createPinia, setActivePinia } from 'pinia'
import { api, listTrainingEnvs, streamRequest } from '../src/api/client'
import ChatView from '../src/views/ChatView.vue'
import ExperimentAgentDialog from '../src/components/ExperimentAgentDialog.vue'
import SubagentDialog from '../src/components/SubagentDialog.vue'
import DirectorChatPanel from '../src/components/DirectorChatPanel.vue'
import MessageBubble from '../src/components/MessageBubble.vue'
import { renderMarkdown } from '../src/utils/markdown'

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

let wrappers: any[] = []

function track<T extends { unmount: () => void }>(wrapper: T): T {
  wrappers.push(wrapper)
  return wrapper
}

function mockClipboard(impl?: (text: string) => Promise<void>) {
  const writeText = vi.fn(impl ?? (() => Promise.resolve()))
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText },
  })
  return writeText
}

function draftDto(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    kind: 'new',
    project_id: null,
    env_id: null,
    env: null,
    test_env_id: null,
    test_env: null,
    breed_env_ids: [],
    breed_envs: [],
    values: ['项目', '任务', '环境', '数据', '指标', '约束'],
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
  await flushPromises()
  return track(wrapper)
}

function makeTrace(overrides: Record<string, any> = {}): any {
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
    events: [],
    ...overrides,
  }
}

async function mountExperiment(trace: any) {
  vi.mocked(api.get).mockResolvedValue(JSON.parse(JSON.stringify(trace)))
  const wrapper = mount(ExperimentAgentDialog, {
    props: { modelValue: true, experimentId: trace.experiment_id, serial: trace.serial },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
  await flushPromises()
  return track(wrapper)
}

async function mountSubagent(detail: any, items: any[]) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4/subagents/9') return Promise.resolve(JSON.parse(JSON.stringify(detail)))
    if (url === '/goals/4/subagents/9/events?after_seq=0') {
      return Promise.resolve({ items: JSON.parse(JSON.stringify(items)), status: detail.status, summary: detail.summary })
    }
    return Promise.reject(new Error('unexpected ' + url))
  })
  const wrapper = mount(SubagentDialog, {
    props: { modelValue: true, goalId: 4, subagentId: 9 },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
  await flushPromises()
  return track(wrapper)
}

const LONG_TEXT = '这是一段很长的助手回复，用于验证长消息折叠功能。'.repeat(80) // > 1200 字

async function mountDirector(messages: any[]) {
  const history = {
    messages,
    generating: false,
    available_tools: [],
    system_prompt: '',
    agent_ready: true,
    can_send: true,
  }
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/projects/7/director/messages') return Promise.resolve(JSON.parse(JSON.stringify(history)))
    return Promise.reject(new Error('unexpected ' + url))
  })
  const wrapper = mount(DirectorChatPanel, {
    props: { projectId: 7 },
    global: { stubs: { teleport: true, 'el-dialog': ElDialogStub } },
  })
  await flushPromises()
  return track(wrapper)
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  mockClipboard()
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
  vi.restoreAllMocks()
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined })
})

describe('对话渲染层：整条消息复制（ChatView）', () => {
  it('用户与助手消息的操作区都出现复制按钮，短消息没有折叠按钮', async () => {
    const wrapper = await mountChat(
      draftDto({
        messages: [
          { role: 'user', content: '请帮我看看' },
          { role: 'assistant', content: '**回答正文**' },
        ],
      }),
    )
    const copyBtns = wrapper.findAll('[data-testid="draft-chat-copy"]')
    expect(copyBtns).toHaveLength(2)
    expect(copyBtns[0].attributes('aria-label')).toBe('复制')
    expect(copyBtns[0].attributes('title')).toBe('复制')
    expect(wrapper.find('[data-testid="msg-fold-toggle"]').exists()).toBe(false)
  })

  it('点击复制按钮写入纯文本正文（不含 HTML 标签）', async () => {
    const writeText = mockClipboard()
    const wrapper = await mountChat(
      draftDto({
        messages: [
          { role: 'user', content: '请帮我看看' },
          { role: 'assistant', content: '**回答正文**\n\n- 第一点\n- 第二点' },
        ],
      }),
    )
    const btns = wrapper.findAll('[data-testid="draft-chat-copy"]')

    await btns[0].trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenLastCalledWith('请帮我看看')

    await btns[1].trigger('click')
    await flushPromises()
    const arg = writeText.mock.calls[writeText.mock.calls.length - 1][0] as string
    expect(arg).toContain('**回答正文**')
    expect(arg).toContain('- 第一点')
    expect(arg).not.toMatch(/<\/?(p|div|span|pre|code|strong|ul|li)\b/)
  })

  it('复制成功后按钮短暂显示「已复制」，1.5 秒后恢复', async () => {
    const writeText = mockClipboard()
    const wrapper = await mountChat(
      draftDto({ messages: [{ role: 'user', content: '复制我' }] }),
    )
    const btn = wrapper.find('[data-testid="draft-chat-copy"]')
    expect(btn.text()).toBe('复制')

    vi.useFakeTimers()
    await btn.trigger('click')
    await vi.advanceTimersByTimeAsync(0)
    await nextTick()
    expect(writeText).toHaveBeenCalledWith('复制我')
    expect(btn.text()).toBe('已复制')

    await vi.advanceTimersByTimeAsync(1500)
    await nextTick()
    expect(btn.text()).toBe('复制')
  })

  it('复制内容不包含推理过程（只复制正文）', async () => {
    const writeText = mockClipboard()
    const wrapper = await mountChat(
      draftDto({
        messages: [
          { role: 'assistant', content: '最终答案在这里', reasoning: '内部推理内容不应复制' },
        ],
      }),
    )
    await wrapper.find('[data-testid="draft-chat-copy"]').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('最终答案在这里')
    expect(writeText.mock.calls[0][0]).not.toContain('内部推理内容')
  })

  it('没有正文的 assistant 消息（仅推理）不出现复制按钮', async () => {
    const wrapper = await mountChat(
      draftDto({
        messages: [{ role: 'assistant', content: '', reasoning: '只有思考过程' }],
      }),
    )
    expect(wrapper.find('[data-testid="reasoning-block"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="draft-chat-copy"]').exists()).toBe(false)
  })

  it('剪贴板写入失败且回退失败时按钮提示「复制失败」', async () => {
    mockClipboard(() => Promise.reject(new Error('denied')))
    const execSpy = vi.fn(() => false)
    Object.defineProperty(document, 'execCommand', { configurable: true, value: execSpy })
    const wrapper = await mountChat(draftDto({ messages: [{ role: 'user', content: '复制我' }] }))
    await wrapper.find('[data-testid="draft-chat-copy"]').trigger('click')
    await flushPromises()
    expect(execSpy).toHaveBeenCalledWith('copy')
    expect(wrapper.find('[data-testid="draft-chat-copy"]').text()).toBe('复制失败')
  })
})

describe('对话渲染层：代码块复制（事件委托）', () => {
  it('点击代码块复制按钮写入 <pre> 的文本，不包含语言名与按钮文案', async () => {
    const writeText = mockClipboard()
    const wrapper = await mountChat(
      draftDto({
        messages: [
          { role: 'assistant', content: '示例：\n\n```python\nprint("hi")\n```' },
        ],
      }),
    )
    const block = wrapper.find('.md-code')
    expect(block.exists()).toBe(true)
    expect(block.find('.md-code-lang').text()).toBe('python')
    expect(block.find('[data-copy-code]').exists()).toBe(true)

    await block.find('[data-copy-code]').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledTimes(1)
    const arg = writeText.mock.calls[0][0] as string
    expect(arg).toContain('print("hi")')
    expect(arg).not.toContain('python')
    expect(arg).not.toContain('复制')
    expect(arg.trim()).toBe('print("hi")')
  })

  it('代码块复制后按钮短暂显示「已复制」并恢复', async () => {
    mockClipboard()
    const wrapper = await mountChat(
      draftDto({ messages: [{ role: 'assistant', content: '```js\nconst a = 1\n```' }] }),
    )
    const btn = wrapper.find('[data-copy-code]')
    vi.useFakeTimers()
    await btn.trigger('click')
    await vi.advanceTimersByTimeAsync(0)
    await nextTick()
    expect(btn.text()).toBe('已复制')
    await vi.advanceTimersByTimeAsync(1500)
    await nextTick()
    expect(btn.text()).toBe('复制')
  })
})

describe('对话渲染层：长消息折叠', () => {
  it('长助手消息默认折叠，点击折叠按钮切换 is-collapsed，再点展开', async () => {
    const wrapper = await mountChat(
      draftDto({ messages: [{ role: 'assistant', content: LONG_TEXT }] }),
    )
    const bubble = wrapper.find('.bubble')
    const toggle = wrapper.find('[data-testid="msg-fold-toggle"]')
    expect(toggle.exists()).toBe(true)
    expect(bubble.classes()).toContain('is-collapsed')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(toggle.text()).toContain('展开全文')

    await toggle.trigger('click')
    expect(wrapper.find('.bubble').classes()).not.toContain('is-collapsed')
    expect(toggle.text()).toContain('收起')
    expect(toggle.attributes('aria-expanded')).toBe('true')

    await toggle.trigger('click')
    expect(wrapper.find('.bubble').classes()).toContain('is-collapsed')
    expect(toggle.text()).toContain('展开全文')
  })

  it('短助手消息不出现折叠按钮', async () => {
    const wrapper = await mountChat(
      draftDto({ messages: [{ role: 'assistant', content: '简短回复' }] }),
    )
    expect(wrapper.find('.bubble').classes()).not.toContain('is-collapsed')
    expect(wrapper.find('[data-testid="msg-fold-toggle"]').exists()).toBe(false)
  })

  it('流式生成的助手气泡不折叠（即使内容很长）', async () => {
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return new Promise<void>(() => {})
    }) as any)
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-input"]').setValue('生成长回复')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()

    onEvent!({ type: 'text', delta: LONG_TEXT })
    await flushPromises()
    await nextTick()

    const streaming = wrapper.find('[data-testid="chat-streaming"]')
    expect(streaming.exists()).toBe(true)
    const bubble = streaming.find('.bubble.streaming')
    expect(bubble.exists()).toBe(true)
    expect(bubble.classes()).not.toContain('is-collapsed')
    expect(streaming.find('[data-testid="msg-fold-toggle"]').exists()).toBe(false)
  })

  it('MessageBubble 在 streaming=true 时不折叠，结束后再折叠', async () => {
    const wrapper = track(
      mount(MessageBubble, {
        props: { html: renderMarkdown(LONG_TEXT), streaming: true },
      }),
    )
    expect(wrapper.find('[data-testid="msg-fold-toggle"]').exists()).toBe(false)
    expect(wrapper.find('.bubble').classes()).not.toContain('is-collapsed')

    await wrapper.setProps({ streaming: false })
    await nextTick()
    expect(wrapper.find('[data-testid="msg-fold-toggle"]').exists()).toBe(true)
    expect(wrapper.find('.bubble').classes()).toContain('is-collapsed')
  })

  it('折叠状态下复制按钮仍复制完整正文', async () => {
    const writeText = mockClipboard()
    const wrapper = await mountChat(
      draftDto({ messages: [{ role: 'assistant', content: LONG_TEXT }] }),
    )
    expect(wrapper.find('.bubble').classes()).toContain('is-collapsed')
    await wrapper.find('[data-testid="draft-chat-copy"]').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith(LONG_TEXT)
  })

  it('短文本但渲染高度超过 600px 时按 scrollHeight 判定折叠（jsdom 模拟布局）', async () => {
    const scrollSpy = vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockReturnValue(900)
    const wrapper = track(
      mount(MessageBubble, { props: { html: renderMarkdown('短文本但布局很高') } }),
    )
    await nextTick()
    await nextTick()
    expect(scrollSpy).toHaveBeenCalled()
    expect(wrapper.find('[data-testid="msg-fold-toggle"]').exists()).toBe(true)
    expect(wrapper.find('.bubble').classes()).toContain('is-collapsed')
  })

  it('高度仅略超 600px 内阈值时不折叠（scrollHeight=500）', async () => {
    vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockReturnValue(500)
    vi.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(500)
    const wrapper = track(
      mount(MessageBubble, { props: { html: renderMarkdown('短文本') } }),
    )
    await nextTick()
    await nextTick()
    expect(wrapper.find('[data-testid="msg-fold-toggle"]').exists()).toBe(false)
  })
})

describe('对话渲染层：执行者 Agent 对话', () => {
  it('用户与助手事件都提供复制按钮，点击复制纯文本正文', async () => {
    const writeText = mockClipboard()
    const wrapper = await mountExperiment(
      makeTrace({
        events: [
          { seq: 1, type: 'user', content: '检查训练日志', status: 'sent' },
          { seq: 2, type: 'assistant', content: '**已检查**，没有异常。' },
        ],
      }),
    )
    const btn = wrapper.find('[data-testid="exp-agent-event"][data-type="assistant"] [data-testid="exp-agent-copy"]')
    expect(btn.exists()).toBe(true)
    expect(wrapper.findAll('[data-testid="exp-agent-copy"]').length).toBe(2)

    await btn.trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('**已检查**，没有异常。')
    expect(writeText.mock.calls[0][0]).not.toContain('<p>')
  })

  it('执行者 Agent 长回复默认折叠，点击后可展开', async () => {
    const wrapper = await mountExperiment(
      makeTrace({ events: [{ seq: 1, type: 'assistant', content: LONG_TEXT }] }),
    )
    const event = wrapper.find('[data-testid="exp-agent-event"][data-type="assistant"]')
    const bubble = event.find('.bubble')
    expect(bubble.classes()).toContain('is-collapsed')
    const toggle = event.find('[data-testid="msg-fold-toggle"]')
    expect(toggle.exists()).toBe(true)

    await toggle.trigger('click')
    expect(event.find('.bubble').classes()).not.toContain('is-collapsed')
  })

  it('无正文的助手事件不出现复制按钮', async () => {
    const wrapper = await mountExperiment(
      makeTrace({ events: [{ seq: 1, type: 'assistant', content: '   ' }] }),
    )
    const event = wrapper.find('[data-testid="exp-agent-event"][data-type="assistant"]')
    expect(event.exists()).toBe(true)
    expect(event.find('[data-testid="exp-agent-copy"]').exists()).toBe(false)
  })
})

describe('对话渲染层：子 Agent 对话', () => {
  it('子 Agent 文本事件支持整条复制与代码块复制', async () => {
    const writeText = mockClipboard()
    const detail = {
      id: 9,
      goal_id: 4,
      title: '调研',
      objective: '检查数据',
      mode: 'background',
      status: 'done',
      summary: '',
      error: '',
      created_at: '2026-12-24 10:00:00',
      finished_at: '2026-12-24 10:05:00',
    }
    const wrapper = await mountSubagent(detail, [
      { seq: 1, type: 'user', data: { text: '请处理数据' } },
      { seq: 2, type: 'text', data: { text: '结果如下：\n\n```python\nprint(1)\n```' } },
    ])
    const copyBtn = wrapper.find('[data-testid="subagent-event"][data-type="text"] [data-testid="subagent-copy"]')
    expect(copyBtn.exists()).toBe(true)
    await copyBtn.trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('结果如下：\n\n```python\nprint(1)\n```')

    const codeBtn = wrapper.find('[data-testid="subagent-event"][data-type="text"] [data-copy-code]')
    expect(codeBtn.exists()).toBe(true)
    await codeBtn.trigger('click')
    await flushPromises()
    const arg = writeText.mock.calls[writeText.mock.calls.length - 1][0] as string
    expect(arg.trim()).toBe('print(1)')
    expect(arg).not.toContain('python')
  })
})

describe('对话渲染层：专家对话（DirectorChatPanel）', () => {
  it('带 segments 的助手消息复制正文文本段（不含推理），长消息可折叠，代码块可复制', async () => {
    const writeText = mockClipboard()
    const wrapper = await mountDirector([
      { id: 1, role: 'user', content: '项目为什么连续停滞？', tools: [], created_at: '2026-12-23 10:00:00' },
      {
        id: 2,
        role: 'assistant',
        content: '',
        reasoning: '内部推理不应复制',
        tools: [],
        segments: [
          { type: 'reasoning', text: '内部推理不应复制' },
          { type: 'text', text: LONG_TEXT + '\n\n```python\nprint(42)\n```' },
        ],
        created_at: '2026-12-23 10:01:00',
      },
    ])
    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    expect(msgs).toHaveLength(2)

    const assistantMsg = msgs[1]
    const copyBtn = assistantMsg.find('[data-testid="director-chat-copy"]')
    expect(copyBtn.exists()).toBe(true)
    await copyBtn.trigger('click')
    await flushPromises()
    const copied = writeText.mock.calls[0][0] as string
    expect(copied).toContain('长消息折叠功能')
    expect(copied).toContain('print(42)')
    expect(copied).not.toContain('内部推理不应复制')

    const bubble = assistantMsg.find('[data-testid="director-chat-bubble"]')
    expect(bubble.classes()).toContain('is-collapsed')
    const toggle = assistantMsg.find('[data-testid="msg-fold-toggle"]')
    expect(toggle.exists()).toBe(true)
    await toggle.trigger('click')
    expect(assistantMsg.find('[data-testid="director-chat-bubble"]').classes()).not.toContain('is-collapsed')

    const codeBtn = assistantMsg.find('[data-copy-code]')
    await codeBtn.trigger('click')
    await flushPromises()
    const code = writeText.mock.calls[writeText.mock.calls.length - 1][0] as string
    expect(code.trim()).toBe('print(42)')
    expect(code).not.toContain('python')

    // 用户消息复制纯文本内容
    const userCopy = msgs[0].find('[data-testid="director-chat-copy"]')
    expect(userCopy.exists()).toBe(true)
    await userCopy.trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenLastCalledWith('项目为什么连续停滞？')
  })
})
