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