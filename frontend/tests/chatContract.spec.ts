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

import { api, listTrainingEnvs, validateDraftContract } from '../src/api/client'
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

function contract(ok: boolean): any {
  return {
    ok,
    checked_at: '2026-12-24T05:00:00',
    env_id: 1,
    env_name: '训练机A',
    test_env_id: null,
    test_env_name: '',
    checks: [{ name: 'orbit_metrics', label: 'orbit_metrics.py', ok, detail: ok ? '已找到' : '缺少文件' }],
    error: ok ? '' : '缺少文件：/data/ref/orbit_metrics.py',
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
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('ChatView 训练契约卡片', () => {
  it('未绑定环境时显示模拟模式，校验按钮禁用', async () => {
    const wrapper = await mountChat(draftDto({ env_id: null, env: null }))
    expect(wrapper.find('[data-testid="chat-contract-status"]').text()).toBe('模拟模式')
    expect(wrapper.find('[data-testid="chat-contract-validate"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="chat-contract-sim"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-contract-warning"]').exists()).toBe(false)
  })

  it('点击校验后更新状态与逐项检查，并移除未通过提醒', async () => {
    const wrapper = await mountChat(draftDto())
    expect(wrapper.find('[data-testid="chat-contract-status"]').text()).toBe('未校验')
    expect(wrapper.find('[data-testid="chat-contract-warning"]').exists()).toBe(true)
    vi.mocked(validateDraftContract).mockResolvedValue(contract(true))
    await wrapper.find('[data-testid="chat-contract-validate"]').trigger('click')
    await flushPromises()
    expect(validateDraftContract).toHaveBeenCalledWith(1)
    expect(wrapper.find('[data-testid="chat-contract-status"]').text()).toBe('通过')
    expect(wrapper.find('[data-testid="chat-contract-check"]').text()).toContain('orbit_metrics.py')
    expect(wrapper.find('[data-testid="chat-contract-check"]').text()).toContain('通过')
    expect(wrapper.find('[data-testid="chat-contract-checked-at"]').text()).toContain('最近校验')
    expect(wrapper.find('[data-testid="chat-contract-warning"]').exists()).toBe(false)
  })

  it('校验未通过时展示错误与失败项', async () => {
    const wrapper = await mountChat(draftDto())
    vi.mocked(validateDraftContract).mockResolvedValue(contract(false))
    await wrapper.find('[data-testid="chat-contract-validate"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="chat-contract-status"]').text()).toBe('未通过')
    expect(wrapper.find('[data-testid="chat-contract-error-detail"]').text()).toContain('缺少文件')
    expect(wrapper.find('[data-testid="chat-contract-check"]').text()).toContain('未通过')
    expect(wrapper.find('[data-testid="chat-contract-warning"]').text()).toContain('尚未通过')
  })
})