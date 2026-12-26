import { mount } from '@vue/test-utils'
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

const routerPush = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { draftId: '1' } }),
  useRouter: () => ({ push: routerPush }),
}))

import { api, listTrainingEnvs, streamRequest } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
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
    ready: true,
    test_kind_options: [],
    task_type: 'generic',
    context: null,
    contract: null,
    status: 'draft',
    confirming: false,
    confirm_error: '',
    confirm_project_id: null,
    ...overrides,
  }
}

/** 刷新 Promise 微任务（不依赖 setTimeout，兼容 fake timers） */
async function tick() {
  await vi.advanceTimersByTimeAsync(0)
  await Promise.resolve()
  await vi.advanceTimersByTimeAsync(0)
}

async function mountChat(draft: any) {
  vi.mocked(api.get).mockImplementation(async (url: string) => {
    if (url === '/projects/chat-drafts/1') return JSON.parse(JSON.stringify(draft))
    throw new Error('unexpected get ' + url)
  })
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
  await tick()
  return wrapper
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.clearAllMocks()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('ChatView 确认提交（后端异步执行 + 轮询）', () => {
  it('提交后锁定页面，轮询到 confirmed 后提示成功并留在对话页展示已确认', async () => {
    vi.mocked(api.post).mockResolvedValue({ status: 'confirming', draft_id: 1 })
    const wrapper = await mountChat(draftDto())

    const input = wrapper.find('[data-testid="chat-input"]')
    expect(input.attributes('disabled')).toBeUndefined()
    await wrapper.find('[data-testid="chat-confirm"]').trigger('click')
    await tick()

    // 提交中：整页锁定
    expect(api.post).toHaveBeenCalledWith('/projects/chat-drafts/1/confirm', {})
    expect(wrapper.find('[data-testid="chat-input"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="chat-send"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="chat-delete"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="chat-env-select"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="chat-contract-validate"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="chat-tests-btn"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="chat-rows-btn"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="chat-confirm"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="chat-confirm"]').text()).toBe('提交中…')
    expect(wrapper.find('[data-testid="chat-confirm-locked-hint"]').exists()).toBe(true)

    // 输入框被禁用且不会触发发送（排队/流式请求都不应发出）
    await wrapper.find('[data-testid="chat-input"]').setValue('提交中尝试发送')
    await wrapper.find('[data-testid="chat-send"]').trigger('click')
    await wrapper.find('[data-testid="chat-input"]').trigger('keydown', { key: 'Enter' })
    await tick()
    expect(streamRequest).not.toHaveBeenCalled()
    expect(routerPush).not.toHaveBeenCalled()

    // 第一次轮询仍为 confirming
    vi.mocked(api.get).mockResolvedValue(draftDto({ status: 'confirming', confirming: true }))
    await vi.advanceTimersByTimeAsync(1000)
    await tick()
    expect(wrapper.find('[data-testid="chat-confirm"]').text()).toBe('提交中…')
    expect(routerPush).not.toHaveBeenCalled()

    // 第二次轮询已 confirmed
    vi.mocked(api.get).mockResolvedValue(draftDto({ status: 'confirmed', confirming: false, confirm_project_id: 42 }))
    await vi.advanceTimersByTimeAsync(1000)
    await tick()
    expect(ElMessage.success).toHaveBeenCalledWith('项目创建成功')
    expect(routerPush).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="chat-confirmed-banner"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-confirm"]').text()).toBe('已确认')
    expect(wrapper.find('[data-testid="chat-confirm"]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-testid="chat-enter-project"]').trigger('click')
    await tick()
    expect(routerPush).toHaveBeenCalledWith('/projects/42')
  })

  it('确认失败（confirm_error 非空）时显示错误并解锁界面', async () => {
    vi.mocked(api.post).mockResolvedValue({ status: 'confirming', draft_id: 1 })
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-confirm"]').trigger('click')
    await tick()
    expect(wrapper.find('[data-testid="chat-input"]').attributes('disabled')).toBeDefined()

    vi.mocked(api.get).mockResolvedValue(
      draftDto({ status: 'draft', confirming: false, confirm_error: '生成项目指纹失败：磁盘空间不足', confirm_project_id: null }),
    )
    await vi.advanceTimersByTimeAsync(1000)
    await tick()

    expect(ElMessage.error).toHaveBeenCalledWith('生成项目指纹失败：磁盘空间不足')
    expect(wrapper.find('[data-testid="chat-error"]').text()).toContain('生成项目指纹失败')
    expect(wrapper.find('[data-testid="chat-input"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="chat-send"]').attributes('disabled')).toBeDefined() // 输入为空
    expect(wrapper.find('[data-testid="chat-delete"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="chat-confirm"]').text()).toBe('确认创建项目')
    expect(wrapper.find('[data-testid="chat-confirm-locked-hint"]').exists()).toBe(false)

    // 轮询已停止：不再请求
    const getCalls = vi.mocked(api.get).mock.calls.length
    await vi.advanceTimersByTimeAsync(3000)
    await tick()
    expect(vi.mocked(api.get).mock.calls.length).toBe(getCalls)
  })

  it('页面加载时草稿处于 confirming：自动恢复锁定并轮询', async () => {
    vi.mocked(api.get).mockResolvedValue(draftDto({ kind: 'modify', status: 'confirming', confirming: true, ready: true, changed: true }))
    vi.mocked(api.post).mockResolvedValue({ status: 'confirming', draft_id: 1 })
    const wrapper = await mountChat(draftDto({ kind: 'modify', status: 'confirming', confirming: true, ready: true, changed: true }))

    expect(wrapper.find('[data-testid="chat-input"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="chat-send"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="chat-confirm"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="chat-confirm-locked-hint"]').exists()).toBe(true)

    vi.mocked(api.get).mockResolvedValue(draftDto({ kind: 'modify', status: 'confirmed', confirming: false, confirm_project_id: 9 }))
    await vi.advanceTimersByTimeAsync(1000)
    await tick()
    expect(ElMessage.success).toHaveBeenCalledWith('项目已更新为新配置版本')
    expect(routerPush).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="chat-confirmed-banner"]').exists()).toBe(true)
  })

  it('加载时已有 confirm_error 则展示错误', async () => {
    const wrapper = await mountChat(draftDto({ status: 'draft', confirming: false, confirm_error: '上次确认失败：环境不可用' }))
    expect(wrapper.find('[data-testid="chat-error"]').text()).toContain('上次确认失败：环境不可用')
    expect(wrapper.find('[data-testid="chat-input"]').attributes('disabled')).toBeUndefined()
  })

  it('兼容旧同步响应：POST 直接返回项目 id 时展示已确认（留在对话页）', async () => {
    vi.mocked(api.post).mockResolvedValue({ id: 7, name: '声学项目' })
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-confirm"]').trigger('click')
    await tick()
    expect(ElMessage.success).toHaveBeenCalledWith('项目创建成功')
    expect(routerPush).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="chat-confirmed-banner"]').exists()).toBe(true)
    await wrapper.find('[data-testid="chat-enter-project"]').trigger('click')
    await tick()
    expect(routerPush).toHaveBeenCalledWith('/projects/7')
  })

  it('轮询网络错误可重试，连续失败后解锁并提示刷新确认', async () => {
    vi.mocked(api.post).mockResolvedValue({ status: 'confirming', draft_id: 1 })
    const wrapper = await mountChat(draftDto())
    await wrapper.find('[data-testid="chat-confirm"]').trigger('click')
    await tick()

    vi.mocked(api.get).mockRejectedValue(new Error('network down'))
    // 第一次失败后仍在锁定重试
    await vi.advanceTimersByTimeAsync(1000)
    await tick()
    expect(wrapper.find('[data-testid="chat-input"]').attributes('disabled')).toBeDefined()
    expect(ElMessage.error).not.toHaveBeenCalledWith('提交状态查询失败，请刷新页面确认')

    // 连续失败达到上限后解锁
    for (let i = 0; i < 5; i++) {
      await vi.advanceTimersByTimeAsync(1000)
      await tick()
    }
    expect(ElMessage.error).toHaveBeenCalledWith('提交状态查询失败，请刷新页面确认')
    expect(wrapper.find('[data-testid="chat-input"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="chat-error"]').text()).toContain('提交状态查询失败，请刷新页面确认')
  })
})
