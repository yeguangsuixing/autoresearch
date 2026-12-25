import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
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
  getDraftLlmRequests: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { draftId: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, listTrainingEnvs, streamRequest } from '../src/api/client'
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

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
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
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('ChatView 草稿对话思考过程展示', () => {
  it('历史 assistant 消息的 reasoning 渲染在正文气泡前；无 reasoning 的旧消息不显示空块', async () => {
    const wrapper = await mountChat(
      draftDto({
        messages: [
          { role: 'user', content: '帮我检查环境' },
          { role: 'assistant', content: '**回答正文**', reasoning: '先确认需求。\n再检查运行环境。' },
          { role: 'assistant', content: '旧消息正文' },
        ],
      }),
    )
    const blocks = wrapper.findAll('[data-testid="reasoning-block"]')
    expect(blocks).toHaveLength(1)
    expect(blocks[0].attributes('open')).toBeUndefined()
    expect(blocks[0].find('[data-testid="reasoning-title"]').text()).toBe('思考过程')
    expect(blocks[0].find('[data-testid="reasoning-text"]').text()).toBe('先确认需求。\n再检查运行环境。')

    const assistantMsgs = wrapper.findAll('.msg').filter((m) => !m.classes().includes('me'))
    expect(assistantMsgs).toHaveLength(2)
    expect(assistantMsgs[0].find('[data-testid="reasoning-block"]').exists()).toBe(true)
    expect(assistantMsgs[1].find('[data-testid="reasoning-block"]').exists()).toBe(false)
    const html = assistantMsgs[0].html()
    expect(html.indexOf('data-testid="reasoning-block"')).toBeGreaterThanOrEqual(0)
    expect(html.indexOf('data-testid="reasoning-block"')).toBeLessThan(html.indexOf('class="bubble"'))
    expect(assistantMsgs[0].find('.bubble').text()).toContain('回答正文')
    wrapper.unmount()
  })

  it('流式 reasoning 事件实时显示并隐藏“正在思考…”，结束后清空', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)

    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-input"]').setValue('帮我分析一下')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()

    expect(streamRequest).toHaveBeenCalledTimes(1)
    const streaming = wrapper.find('[data-testid="chat-streaming"]')
    expect(streaming.exists()).toBe(true)
    expect(streaming.text()).toContain('正在思考')

    onEvent!({ type: 'reasoning', delta: '先梳理需求。' })
    onEvent!({ type: 'reasoning', delta: '再检查环境。' })
    await flushPromises()

    const block = wrapper.find('[data-testid="chat-streaming"] [data-testid="reasoning-block"]')
    expect(block.exists()).toBe(true)
    expect(block.classes()).toContain('streaming')
    expect(block.find('[data-testid="reasoning-title"]').text()).toContain('思考中')
    expect(block.find('[data-testid="reasoning-text"]').text()).toBe('先梳理需求。再检查环境。')
    expect(wrapper.find('[data-testid="chat-streaming"]').text()).not.toContain('正在思考')

    onEvent!({ type: 'text', delta: '结论正文' })
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-streaming"] [data-testid="reasoning-block"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-streaming"] .bubble.streaming').text()).toContain('结论正文')

    onEvent!({ type: 'done' })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-streaming"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="reasoning-block"]').exists()).toBe(false)
    wrapper.unmount()
  })
})

describe('ChatView 草稿片段顺序与每段时间', () => {
  it('历史助手消息含 segments 时严格按 reasoning→text→tool→reasoning→text 顺序渲染，各段显示各自时间', async () => {
    const wrapper = await mountChat(
      draftDto({
        messages: [
          { role: 'user', content: '问题', created_at: '2026-12-23 09:00:00' },
          {
            role: 'assistant',
            content: '旧正文',
            reasoning: '旧思考',
            created_at: '2026-12-23 09:00:01',
            segments: [
              { type: 'reasoning', text: '先梳理需求。', created_at: '2026-12-23 09:01:00' },
              { type: 'text', text: '第一段正文', created_at: '2026-12-23 09:02:00' },
              { type: 'tool', id: 't1', name: 'read_file', ok: true, summary: '读取完成', purpose: '读文件', args: { path: 'a.py' }, output: '内容', created_at: '2026-12-23 09:03:00' },
              { type: 'reasoning', text: '再核对字段。', created_at: '2026-12-23 09:04:00' },
              { type: 'text', text: '第二段正文', created_at: '2026-12-23 09:05:00' },
            ],
          },
        ],
      }),
    )
    const msgs = wrapper.findAll('.msg').filter((m) => !m.classes().includes('me'))
    expect(msgs).toHaveLength(1)
    const msg = msgs[0]
    const nodes = msg.findAll('[data-testid="reasoning-block"], [data-testid="chat-content-time"], [data-testid="chat-tool-card"]')
    expect(nodes.map((n) => n.attributes('data-testid'))).toEqual([
      'reasoning-block',
      'chat-content-time',
      'chat-tool-card',
      'reasoning-block',
      'chat-content-time',
    ])
    expect(msg.findAll('[data-testid="reasoning-time"]').map((n) => n.text())).toEqual([
      '2026-12-23 09:01:00',
      '2026-12-23 09:04:00',
    ])
    expect(msg.findAll('[data-testid="chat-content-time"]').map((n) => n.text())).toEqual([
      '2026-12-23 09:02:00',
      '2026-12-23 09:05:00',
    ])
    expect(msg.find('[data-testid="chat-tool-time"]').text()).toBe('2026-12-23 09:03:00')
    expect(msg.find('[data-testid="chat-tool-card"]').text()).toContain('读取完成')
    expect(msg.text()).not.toContain('旧思考')
    wrapper.unmount()
  })

  it('流式 SSE 交错事件按真实顺序渲染 reasoning→text→tool→reasoning→text，每段保留事件 created_at', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-input"]').setValue('交错事件')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()

    onEvent!({ type: 'reasoning', delta: '先思考。', created_at: '2026-12-23 11:00:01' })
    onEvent!({ type: 'text', delta: '第一段正文', created_at: '2026-12-23 11:00:02' })
    onEvent!({ type: 'tool_call', id: 'c1', name: 'read_file', arguments: { path: 'a.py' }, created_at: '2026-12-23 11:00:03' })
    onEvent!({ type: 'tool_result', id: 'c1', ok: true, summary: '完成读取', created_at: '2026-12-23 11:00:04' })
    onEvent!({ type: 'reasoning', delta: '再思考。', created_at: '2026-12-23 11:00:05' })
    onEvent!({ type: 'text', delta: '第二段正文', created_at: '2026-12-23 11:00:06' })
    await flushPromises()

    const streaming = wrapper.find('[data-testid="chat-streaming"]')
    const nodes = streaming.findAll('[data-testid="reasoning-block"], [data-testid="chat-stream-content-time"], [data-testid="chat-stream-tool"]')
    expect(nodes.map((n) => n.attributes('data-testid'))).toEqual([
      'reasoning-block',
      'chat-stream-content-time',
      'chat-stream-tool',
      'reasoning-block',
      'chat-stream-content-time',
    ])
    expect(streaming.findAll('[data-testid="reasoning-time"]').map((n) => n.text())).toEqual([
      '2026-12-23 11:00:01',
      '2026-12-23 11:00:05',
    ])
    expect(streaming.findAll('[data-testid="chat-stream-content-time"]').map((n) => n.text())).toEqual([
      '2026-12-23 11:00:02',
      '2026-12-23 11:00:06',
    ])
    const tool = streaming.find('[data-testid="chat-stream-tool"]')
    expect(tool.find('[data-testid="chat-stream-tool-time"]').text()).toBe('2026-12-23 11:00:03')
    expect(tool.text()).toContain('完成读取')

    onEvent!({ type: 'done' })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-streaming"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('旧消息无 segments 时 reasoning、正文、工具消息均显示 created_at 的完整日期时间', async () => {
    const wrapper = await mountChat(
      draftDto({
        messages: [
          {
            role: 'assistant',
            content: '旧布局正文',
            reasoning: '旧布局思考',
            created_at: '2026-12-23 12:34:56',
          },
          {
            role: 'tool',
            name: 'read_file',
            content: '读取结果',
            ui: { label: '读取文件', summary: '读取成功' },
            created_at: '2026-12-23 12:35:00',
          },
        ],
      }),
    )
    const assistant = wrapper.findAll('.msg').filter((m) => !m.classes().includes('me'))[0]
    expect(assistant.find('[data-testid="reasoning-time"]').text()).toBe('2026-12-23 12:34:56')
    expect(assistant.find('[data-testid="chat-content-time"]').text()).toBe('2026-12-23 12:34:56')
    const tool = wrapper.find('[data-testid="chat-tool-card"]')
    expect(tool.find('[data-testid="chat-tool-time"]').text()).toBe('2026-12-23 12:35:00')
    wrapper.unmount()
  })
})
