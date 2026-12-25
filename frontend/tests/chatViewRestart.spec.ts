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

async function startTurn(wrapper: any) {
  await wrapper.find('[data-testid="chat-input"]').setValue('继续分析')
  await wrapper.find('[data-testid="chat-send"]').trigger('click')
  await flushPromises()
}

function captureStream() {
  const stream = deferred<void>()
  let onEvent: ((ev: any) => void) | null = null
  vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
    onEvent = cb
    return stream.promise
  }) as any)
  return { stream, emit: (ev: any) => onEvent!(ev) }
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('ChatView 草稿对话重启续跑与中断提示', () => {
  it('收到 resumed 后插入带日期的系统提示，生成态保持并可继续追加文本', async () => {
    const { stream, emit } = captureStream()
    const wrapper = await mountChat(draftDto())
    await startTurn(wrapper)

    emit({ type: 'resumed', text: '服务重启后已自动继续上一轮', created_at: '2026-12-24 20:00:00' })
    await flushPromises()

    const note = wrapper.find('[data-testid="chat-system-note"]')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain('服务重启后已自动继续上一轮')
    expect(note.find('[data-testid="chat-system-note-time"]').text()).toBe('2026-12-24 20:00:00')
    expect(note.classes()).toContain('pending')
    expect(wrapper.find('[data-testid="chat-streaming"]').exists()).toBe(true)

    emit({ type: 'text', delta: '继续生成的正文', created_at: '2026-12-24 20:00:01' })
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-streaming"] .bubble.streaming').text()).toContain('继续生成的正文')

    emit({ type: 'done' })
    stream.resolve()
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-streaming"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('收到 interrupted 后显示提示、刷新历史并结束生成态，已落库内容可见', async () => {
    const { emit } = captureStream()
    let getCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url !== '/projects/chat-drafts/1') return Promise.reject(new Error('unexpected ' + url))
      getCalls += 1
      if (getCalls === 1) return Promise.resolve(draftDto())
      return Promise.resolve(
        draftDto({
          messages: [{ role: 'assistant', content: '中断前已落库的部分回复', created_at: '2026-12-24 20:01:00' }],
        }),
      )
    })
    vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
    const wrapper = mount(ChatView, {
      global: { stubs: { ContextMeter: true, DatasetEditorDialog: true, AskDetail: true, 'el-dialog': ElDialogStub } },
    })
    await flushPromises()
    await startTurn(wrapper)

    emit({ type: 'interrupted', text: '服务重启，本轮已中断', created_at: '2026-12-24 20:01:30' })
    await flushPromises()

    const note = wrapper.find('[data-testid="chat-system-note"]')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain('服务重启，本轮已中断')
    expect(note.find('[data-testid="chat-system-note-time"]').text()).toBe('2026-12-24 20:01:30')
    expect(wrapper.find('[data-testid="chat-streaming"]').exists()).toBe(false)
    expect(getCalls).toBeGreaterThanOrEqual(2)
    expect(wrapper.text()).toContain('中断前已落库的部分回复')
    wrapper.unmount()
  })

  it('历史重放的 reasoning / text / tool_call / tool_result 按事件顺序渲染', async () => {
    const { stream, emit } = captureStream()
    const wrapper = await mountChat(draftDto())
    await startTurn(wrapper)

    emit({ type: 'resumed', text: '服务重启后已自动继续上一轮', created_at: '2026-12-24 20:02:00' })
    emit({ type: 'reasoning', delta: '先看历史。', created_at: '2026-12-24 20:02:01' })
    emit({ type: 'text', delta: '第一段正文', created_at: '2026-12-24 20:02:02' })
    emit({ type: 'tool_call', id: 'c1', name: 'read_file', arguments: { path: 'a.py' }, created_at: '2026-12-24 20:02:03' })
    emit({ type: 'tool_result', id: 'c1', ok: true, summary: '读取完成', created_at: '2026-12-24 20:02:04' })
    emit({ type: 'reasoning', delta: '再核对。', created_at: '2026-12-24 20:02:05' })
    emit({ type: 'text', delta: '第二段正文', created_at: '2026-12-24 20:02:06' })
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
    expect(streaming.findAll('[data-testid="chat-stream-content-time"]').map((n) => n.text())).toEqual([
      '2026-12-24 20:02:02',
      '2026-12-24 20:02:06',
    ])
    expect(nodes[0].text()).toContain('先看历史。')
    expect(nodes[2].text()).toContain('读取完成')
    expect(streaming.text()).toContain('第二段正文')

    emit({ type: 'done' })
    stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })

  it('SSE 直接 EOF 且无 done 时刷新历史并显示带日期的连接中断提示', async () => {
    const { stream, emit } = captureStream()
    const wrapper = await mountChat(draftDto())
    await startTurn(wrapper)

    emit({ type: 'text', delta: '尚未完成的正文', created_at: '2026-12-24 20:03:00' })
    stream.resolve()
    await flushPromises()

    const note = wrapper.find('[data-testid="chat-system-note"]')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain('连接中断，已刷新历史')
    expect(note.find('[data-testid="chat-system-note-time"]').text()).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/)
    expect(wrapper.find('[data-testid="chat-streaming"]').exists()).toBe(false)
    expect(vi.mocked(api.get).mock.calls.length).toBeGreaterThanOrEqual(2)
    wrapper.unmount()
  })
})
