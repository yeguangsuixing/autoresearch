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
  exportDraftChat: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))
vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { draftId: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, listTrainingEnvs } from '../src/api/client'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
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
    env_id: null,
    env: null,
    test_env_id: null,
    test_env: null,
    breed_env_ids: [],
    breed_envs: [],
    values: ['声学项目', '语音降噪', '运行环境', '数据', '指标', '约束'],
    rows: [],
    tests: [],
    messages: [{ role: 'user', content: '你好' }, { role: 'assistant', content: '你好，请描述项目' }],
    index: -1,
    ready: false,
    test_kind_options: [],
    task_type: 'generic',
    context: { configured: true, total: 1000, used: 300, percent: 30, segments: [] },
    system_prompt: '你是项目筹备助手。',
    available_tools: [{ name: 'ask_user', description: '提问', parameters: {} }],
    compression: {
      compacted: true, dropped_messages: 2, kept_messages: 4, summary_tokens: 80,
      total_messages: 6, summary: '较早摘要',
    },
    contract: null,
    ...overrides,
  }
}

let wrappers: any[] = []

async function mountChat(draft: any) {
  vi.mocked(api.get).mockResolvedValue(JSON.parse(JSON.stringify(draft)))
  vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
  const wrapper = mount(ChatView, {
    global: { stubs: { DatasetEditorDialog: true, AskDetail: true, 'el-dialog': ElDialogStub } },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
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
})

describe('ChatView 草稿对话框信息收纳', () => {
  it('默认收起搜索 / 工具 / 提示词 / 压缩面板，顶部按钮都存在', async () => {
    const wrapper = await mountChat(draftDto())
    expect(wrapper.find('[data-testid="chat-search"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-agent-tools"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-agent-system-prompt"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-compression"]').exists()).toBe(false)

    for (const id of ['chat-search-toggle', 'chat-tools-toggle', 'chat-prompt-toggle', 'chat-compression-toggle']) {
      expect(wrapper.find(`[data-testid="${id}"]`).exists()).toBe(true)
    }
  })

  it('上下文条默认折叠，点击后展开明细与压缩按钮', async () => {
    const wrapper = await mountChat(draftDto())
    expect(wrapper.find('[data-testid="chat-context-collapsed"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-context-meter"]').exists()).toBe(false)

    await wrapper.find('[data-testid="chat-context-collapsed"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-context-collapsed"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-context-meter"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-context-summary"]').text()).toContain('已用 300 / 1000')
  })

  it('顶部面板互斥展开：打开提示词时工具收起', async () => {
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-tools-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="chat-agent-tools"]').exists()).toBe(true)
    await wrapper.find('[data-testid="chat-prompt-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="chat-agent-tools"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-agent-system-prompt"]').exists()).toBe(true)
    await wrapper.find('[data-testid="chat-compression-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="chat-agent-system-prompt"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-compression"]').exists()).toBe(true)
    // 再次点击收起
    await wrapper.find('[data-testid="chat-compression-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="chat-compression"]').exists()).toBe(false)
  })

  it('压缩面板里的立即压缩：确认后调用压缩接口并刷新草稿', async () => {
    vi.mocked(ElMessageBox.confirm).mockResolvedValueOnce('confirm' as any)
    vi.mocked(api.post).mockResolvedValue({ ...draftDto(), compression: { compacted: false } })
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-compression-toggle"]').trigger('click')
    await wrapper.find('[data-testid="chat-compact-btn"]').trigger('click')
    await flushPromises()
    expect(ElMessageBox.confirm).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith('/projects/chat-drafts/1/compact', {})
  })

  it('取消确认时不调用压缩接口', async () => {
    vi.mocked(ElMessageBox.confirm).mockRejectedValueOnce('cancel')
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-compression-toggle"]').trigger('click')
    await wrapper.find('[data-testid="chat-compact-btn"]').trigger('click')
    await flushPromises()
    expect(ElMessageBox.confirm).toHaveBeenCalledTimes(1)
    expect(api.post).not.toHaveBeenCalled()
  })

  it('搜索按顶部按钮切换；无消息时搜索按钮禁用', async () => {
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-search-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="chat-search"]').exists()).toBe(true)
    await wrapper.find('[data-testid="chat-search-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="chat-search"]').exists()).toBe(false)
    wrappers.pop()!.unmount()

    const empty = await mountChat(draftDto({ messages: [] }))
    expect(empty.find('[data-testid="chat-search-toggle"]').attributes('disabled')).toBeDefined()
  })
})
