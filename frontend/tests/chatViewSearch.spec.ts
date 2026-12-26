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
  getDraftLlmRequests: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { draftId: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, listTrainingEnvs } from '../src/api/client'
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

/**
 * 消息下标：0 用户 / 1 助手（含 reasoning 与 ask_user 提问） / 2 工具 / 3 系统 / 4 助手
 */
function searchMessages(): any[] {
  return [
    { role: 'user', content: '请检查训练环境' },
    {
      role: 'assistant',
      content: '环境已就绪',
      reasoning: '先确认 GPU 型号',
      tool_calls: [
        {
          id: 'c1',
          name: 'ask_user',
          arguments: JSON.stringify({
            purpose: '确认训练配置',
            questions: [{ question: '是否使用混合精度？', options: ['是', '否'] }],
          }),
        },
      ],
    },
    {
      role: 'tool',
      name: 'read_file',
      content: '读取结果：configs/base.yaml',
      ui: { label: '读取文件', summary: '成功读取配置文件', purpose: '检查基础配置' },
    },
    { role: 'system', content: '系统提示：已切换测试集' },
    { role: 'assistant', content: '训练配置已完成，混合精度已开启' },
  ]
}

let wrappers: any[] = []
let scrollCalls: { target: Element; options: any }[] = []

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

function messageItems(wrapper: any) {
  return wrapper.findAll('[data-chat-index]')
}

function hitItems(wrapper: any) {
  return messageItems(wrapper).filter((e: any) => e.classes().includes('chat-search-hit'))
}

function currentItems(wrapper: any) {
  return messageItems(wrapper).filter((e: any) => e.classes().includes('chat-search-current'))
}

async function openSearch(wrapper: any) {
  const toggle = wrapper.find('[data-testid="chat-search-toggle"]')
  expect(toggle.exists()).toBe(true)
  await toggle.trigger('click')
  await flushPromises()
}

async function typeAndSearch(wrapper: any, query: string) {
  if (!wrapper.find('[data-testid="chat-search-input"]').exists()) await openSearch(wrapper)
  const input = wrapper.find('[data-testid="chat-search-input"]')
  await input.setValue(query)
  await input.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  return input
}

beforeEach(() => {
  vi.clearAllMocks()
  scrollCalls = []
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
    configurable: true,
    writable: true,
    value: vi.fn(function (this: Element, options?: any) {
      scrollCalls.push({ target: this, options })
    }),
  })
})

afterEach(() => {
  vi.useRealTimers()
  wrappers.forEach((w) => {
    try {
      w.unmount()
    } catch {
      /* already unmounted */
    }
  })
  wrappers = []
})

describe('ChatView 草稿对话内搜索', () => {
  it('搜索默认收起：无消息时按钮禁用，有消息时点顶部按钮才显示输入框与占位符', async () => {
    const empty = await mountChat(draftDto({ messages: [] }))
    expect(empty.find('[data-testid="chat-search"]').exists()).toBe(false)
    expect(empty.find('[data-testid="chat-search-toggle"]').attributes('disabled')).toBeDefined()
    wrappers.pop()!.unmount()

    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    expect(wrapper.find('[data-testid="chat-search"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-search-toggle"]').attributes('disabled')).toBeUndefined()
    await openSearch(wrapper)
    const search = wrapper.find('[data-testid="chat-search"]')
    expect(search.exists()).toBe(true)
    const input = wrapper.find('[data-testid="chat-search-input"]')
    expect(input.attributes('placeholder')).toBe('搜索对话记录')
    expect(input.attributes('aria-label')).toBe('搜索对话记录')
    expect(wrapper.find('[data-testid="chat-search-count"]').exists()).toBe(false)
  })

  it('搜索用户消息内容，命中的消息带上 hit 类，首条为 current', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await typeAndSearch(wrapper, '训练')
    expect(wrapper.find('[data-testid="chat-search-count"]').text()).toBe('第 1 / 3 条')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['0', '1', '4'])
    expect(currentItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['0'])
  })

  it('搜索不区分大小写，可命中 assistant 的 reasoning', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await typeAndSearch(wrapper, 'gpu')
    expect(wrapper.find('[data-testid="chat-search-count"]').text()).toBe('第 1 / 1 条')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['1'])
    expect(currentItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['1'])
  })

  it('可命中 assistant tool_calls 中 ask_user 的提问文本', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await typeAndSearch(wrapper, '混合精度')
    expect(wrapper.find('[data-testid="chat-search-count"]').text()).toBe('第 1 / 2 条')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['1', '4'])
  })

  it('可命中工具消息的 summary / purpose / 正文', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await typeAndSearch(wrapper, '成功读取配置文件')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['2'])
    expect(wrapper.find('[data-testid="chat-search-result-0"]').text()).toContain('工具·read_file')

    await typeAndSearch(wrapper, '检查基础配置')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['2'])

    await typeAndSearch(wrapper, 'configs/base.yaml')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['2'])
  })

  it('可命中系统提示消息，结果元信息显示「系统」', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await typeAndSearch(wrapper, '已切换测试集')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['3'])
    expect(wrapper.find('[data-testid="chat-search-result-0"]').text()).toContain('系统')
  })

  it('无匹配时显示「无匹配」，不渲染结果列表，上/下一条禁用', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await typeAndSearch(wrapper, '完全不存在的词xyz')
    expect(wrapper.find('[data-testid="chat-search-count"]').text()).toBe('无匹配')
    expect(wrapper.find('[data-testid="chat-search-results"]').exists()).toBe(false)
    expect(hitItems(wrapper)).toHaveLength(0)
    expect(wrapper.find('[data-testid="chat-search-prev"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="chat-search-next"]').attributes('disabled')).toBeDefined()
  })

  it('下一条/上一条循环跳转，current 类随当前匹配移动', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await typeAndSearch(wrapper, '混合精度')
    expect(currentItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['1'])

    await wrapper.find('[data-testid="chat-search-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-search-count"]').text()).toBe('第 2 / 2 条')
    expect(currentItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['4'])

    await wrapper.find('[data-testid="chat-search-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-search-count"]').text()).toBe('第 1 / 2 条')
    expect(currentItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['1'])

    await wrapper.find('[data-testid="chat-search-prev"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-search-count"]').text()).toBe('第 2 / 2 条')
    expect(currentItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['4'])
  })

  it('查询词不变时再次回车跳到下一条', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await typeAndSearch(wrapper, '混合精度')
    const input = wrapper.find('[data-testid="chat-search-input"]')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-search-count"]').text()).toBe('第 2 / 2 条')
    expect(currentItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['4'])
  })

  it('点击结果条目跳到对应消息', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await typeAndSearch(wrapper, '训练')
    expect(wrapper.find('[data-testid="chat-search-results"]').exists()).toBe(true)
    await wrapper.find('[data-testid="chat-search-result-2"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-search-count"]').text()).toBe('第 3 / 3 条')
    expect(currentItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['4'])
  })

  it('清除按钮重置输入、计数与高亮', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await typeAndSearch(wrapper, '训练')
    expect(hitItems(wrapper).length).toBe(3)

    await wrapper.find('[data-testid="chat-search-clear"]').trigger('click')
    await flushPromises()
    expect((wrapper.find('[data-testid="chat-search-input"]').element as HTMLInputElement).value).toBe('')
    expect(wrapper.find('[data-testid="chat-search-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-search-results"]').exists()).toBe(false)
    expect(hitItems(wrapper)).toHaveLength(0)
    expect(currentItems(wrapper)).toHaveLength(0)
  })

  it('结果列表的片段用 mark 高亮命中词', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await typeAndSearch(wrapper, '混合精度')
    const result = wrapper.find('[data-testid="chat-search-result-0"]')
    const mark = result.find('mark.chat-search-mark')
    expect(mark.exists()).toBe(true)
    expect(mark.text()).toBe('混合精度')
    expect(result.text()).toContain('Agent')
  })

  it('滚动到当前匹配消息（data-chat-index）并居中', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await typeAndSearch(wrapper, '训练')
    expect(scrollCalls.length).toBeGreaterThan(0)
    const last = scrollCalls[scrollCalls.length - 1]
    expect(last.target.getAttribute('data-chat-index')).toBe('0')
    expect(last.options).toEqual({ block: 'center', behavior: 'smooth' })

    scrollCalls = []
    await wrapper.find('[data-testid="chat-search-next"]').trigger('click')
    await flushPromises()
    expect(scrollCalls.length).toBeGreaterThan(0)
    expect(scrollCalls[scrollCalls.length - 1].target.getAttribute('data-chat-index')).toBe('1')
  })

  it('纯空白查询不激活搜索', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await typeAndSearch(wrapper, '   ')
    expect(wrapper.find('[data-testid="chat-search-count"]').exists()).toBe(false)
    expect(hitItems(wrapper)).toHaveLength(0)
  })

  it('输入后经过防抖自动执行搜索，无需回车', async () => {
    const wrapper = await mountChat(draftDto({ messages: searchMessages() }))
    await openSearch(wrapper)
    vi.useFakeTimers()
    const input = wrapper.find('[data-testid="chat-search-input"]')
    await input.setValue('训练')
    expect(wrapper.find('[data-testid="chat-search-count"]').exists()).toBe(false)
    vi.advanceTimersByTime(250)
    vi.useRealTimers()
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-search-count"]').text()).toBe('第 1 / 3 条')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-chat-index'))).toEqual(['0', '1', '4'])
  })
})
