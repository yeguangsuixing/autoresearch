import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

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
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))
vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { draftId: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, listTrainingEnvs } from '../src/api/client'
import ChatView from '../src/views/ChatView.vue'

function draftDto(): any {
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
    messages: [{ id: 1, role: 'assistant', content: '你好', created_at: '2026-12-26 10:00:00' }],
    index: -1,
    ready: true,
    test_kind_options: [],
    task_type: 'generic',
    context: null,
    contract: null,
    status: 'draft',
    confirming: false,
    confirm_error: '',
    confirm_project_id: null,
  }
}

const wrappers: any[] = []
beforeEach(() => {
  vi.clearAllMocks()
})
afterEach(() => {
  for (const w of wrappers.splice(0)) w.unmount()
})

describe('ChatView 回到最新跟随', () => {
  it('上滑后同位置 scroll 不重新开启跟随，点击回到最新才恢复', async () => {
    vi.mocked(api.get).mockResolvedValue(draftDto())
    vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
    const wrapper = mount(ChatView, {
      global: {
        stubs: {
          ContextMeter: true,
          DatasetEditorDialog: true,
          AskDetail: true,
          'el-dialog': true,
        },
      },
    })
    wrappers.push(wrapper)
    await flushPromises()

    const thread = wrapper.find('[data-testid="chat-thread"]')
    const el = thread.element as HTMLElement
    Object.defineProperty(el, 'scrollHeight', { configurable: true, value: 1000 })
    Object.defineProperty(el, 'clientHeight', { configurable: true, value: 400 })

    // 先处于底部
    el.scrollTop = 600
    await thread.trigger('scroll')
    expect(wrapper.find('[data-testid="chat-back-latest"]').exists()).toBe(false)

    // 距底 50px（仍在旧的 120px 阈值内）时上滑，再收到同位置 scroll 事件
    el.scrollTop = 550
    await thread.trigger('scroll')
    expect(wrapper.find('[data-testid="chat-back-latest"]').exists()).toBe(true)
    await thread.trigger('scroll')
    expect(wrapper.find('[data-testid="chat-back-latest"]').exists()).toBe(true)

    // 点击「回到最新」恢复跟随并滚到底
    await wrapper.find('[data-testid="chat-back-latest"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-back-latest"]').exists()).toBe(false)
    expect(el.scrollTop).toBe(1000)
  })
})
