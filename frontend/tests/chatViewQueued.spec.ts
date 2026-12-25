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

describe('ChatView 排队消息显示在对话框最底部', () => {
  it('生成中排队的消息渲染在流式生成块之后，并保留排队标签', async () => {
    const stream = deferred<void>()
    let onEvent: ((ev: any) => void) | null = null
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, cb: (ev: any) => void) => {
      onEvent = cb
      return stream.promise
    }) as any)
    vi.mocked(api.post).mockResolvedValue({ ok: true, active: true, queued: 1 })

    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-input"]').setValue('帮我分析一下')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-streaming"]').exists()).toBe(true)

    await wrapper.find('[data-testid="chat-input"]').setValue('补充一句')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await flushPromises()

    const thread = wrapper.find('[data-testid="chat-thread"]')
    const order = () =>
      Array.from(thread.element.querySelectorAll('[data-testid="chat-streaming"], [data-testid="chat-queued-user"]')).map(
        (el) => el.getAttribute('data-testid'),
      )
    expect(order()).toEqual(['chat-streaming', 'chat-queued-user'])
    const queued = thread.find('[data-testid="chat-queued-user"]')
    expect(queued.text()).toContain('补充一句')
    expect(queued.text()).toContain('排队中')

    onEvent!({ type: 'text', delta: '结论正文' })
    await flushPromises()
    // 流式输出继续追加，排队区仍在最底部
    expect(order()).toEqual(['chat-streaming', 'chat-queued-user'])

    onEvent!({ type: 'done' })
    stream.resolve()
    await flushPromises()
    wrapper.unmount()
  })
})
