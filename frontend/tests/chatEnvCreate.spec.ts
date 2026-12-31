import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { draftId: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, createTrainingEnv, listTrainingEnvs } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
import type { TrainingEnv } from '../src/api/types'
import ChatView from '../src/views/ChatView.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue
        ? h('div', { class: 'el-dialog dialog-stub' }, [h('h3', props.title || ''), slots.default ? slots.default() : []])
        : null
  },
})

function makeEnv(overrides: Partial<TrainingEnv> = {}): TrainingEnv {
  return {
    id: 9,
    name: '新训练机 4090',
    host: '10.0.0.9',
    port: 22,
    username: 'trainer',
    auth_type: 'password',
    has_password: true,
    has_private_key: false,
    host_key_fp: null,
    remote_root: '/tmp/orbit',
    reference_dir: '/data/ref',
    activate_cmd: null,
    max_parallel: null,
    note: null,
    last_status: null,
    last_error: null,
    last_check_at: null,
    last_probe: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

const ENV = makeEnv()

function envRef(e: TrainingEnv) {
  return { id: e.id, name: e.name, host: e.host, port: e.port, username: e.username, remote_root: e.remote_root, reference_dir: e.reference_dir }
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
    values: ['声学项目', '语音降噪', '运行环境', '数据', '指标', '约束'],
    rows: [],
    tests: [],
    messages: [{ role: 'assistant', content: '你好' }],
    index: -1,
    ready: false,
    test_kind_options: [],
    task_type: 'generic',
    context: null,
    ...overrides,
  }
}

interface MountState {
  draft: any
  envs: TrainingEnv[]
}

async function mountChat(state: MountState) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/projects/chat-drafts/1') return Promise.resolve(state.draft)
    return Promise.reject(new Error('unexpected get ' + url))
  })
  vi.mocked(listTrainingEnvs).mockImplementation(async () => ({ items: state.envs.map((e) => ({ ...e })) }))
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

async function openEnvSelectDialog(wrapper: any) {
  await wrapper.find('[data-testid="chat-env-edit"]').trigger('click')
  await flushPromises()
  return wrapper.find('[data-testid="chat-env-select-dialog"]')
}

async function fillEnvForm(wrapper: any, name = '新训练机 4090') {
  await wrapper.find('[data-testid="env-name-input"]').setValue(name)
  await wrapper.find('[data-testid="env-host-input"]').setValue('10.0.0.9')
  await wrapper.find('[data-testid="env-username-input"]').setValue('trainer')
  await wrapper.find('[data-testid="env-password-input"]').setValue('super-secret-password')
  await wrapper.find('[data-testid="env-reference-dir-input"]').setValue('/data/ref')
}

async function submitEnvForm(wrapper: any) {
  await wrapper.find('form').trigger('submit')
  await flushPromises()
}

describe('ChatView 新建并绑定运行环境', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('点击「新建运行环境」打开新建弹窗，且测试环境区域也提供新建入口', async () => {
    const state: MountState = { draft: draftDto(), envs: [] }
    const wrapper = await mountChat(state)

    expect(wrapper.find('[data-testid="chat-env-new-btn"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-test-env-new-btn"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="env-name-input"]').exists()).toBe(false)

    await wrapper.find('[data-testid="chat-env-new-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="env-name-input"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="env-host-input"]').exists()).toBe(true)
    // 新建态禁用测试连接
    expect(wrapper.find('[data-testid="env-test-btn"]').attributes('disabled')).toBeDefined()

    await wrapper.find('[data-testid="env-cancel-btn"]').trigger('click')
    expect(wrapper.find('[data-testid="env-name-input"]').exists()).toBe(false)
    expect(createTrainingEnv).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('表单校验失败时展示错误且不调用创建接口、不绑定、不关闭弹窗', async () => {
    const state: MountState = { draft: draftDto(), envs: [] }
    const wrapper = await mountChat(state)

    await wrapper.find('[data-testid="chat-env-new-btn"]').trigger('click')
    await submitEnvForm(wrapper)

    expect(wrapper.find('[data-testid="env-form-error"]').text()).toContain('请填写环境名称')
    expect(createTrainingEnv).not.toHaveBeenCalled()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="env-name-input"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('创建成功后自动绑定到草稿、刷新列表与草稿并显示新环境标签', async () => {
    const state: MountState = { draft: draftDto(), envs: [] }
    vi.mocked(createTrainingEnv).mockResolvedValue(ENV)
    vi.mocked(api.put).mockImplementation(async () => {
      state.envs = [ENV]
      return draftDto({ env_id: ENV.id, env: envRef(ENV) })
    })
    const wrapper = await mountChat(state)
    expect(wrapper.find('[data-testid="chat-env-mode-tag"]').text()).toBe('模拟模式')

    await wrapper.find('[data-testid="chat-env-new-btn"]').trigger('click')
    await fillEnvForm(wrapper)
    await submitEnvForm(wrapper)

    expect(createTrainingEnv).toHaveBeenCalledTimes(1)
    const payload = vi.mocked(createTrainingEnv).mock.calls[0][0]
    expect(payload).toMatchObject({
      name: '新训练机 4090',
      host: '10.0.0.9',
      port: 22,
      username: 'trainer',
      auth_type: 'password',
      password: 'super-secret-password',
      remote_root: '/tmp/orbit',
      reference_dir: '/data/ref',
      activate_cmd: null,
      max_parallel: null,
      note: null,
    })
    expect(api.put).toHaveBeenCalledWith('/projects/chat-drafts/1/training-env', { env_id: ENV.id })
    // 初始加载 + 创建成功后刷新
    expect(listTrainingEnvs).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="env-name-input"]').exists()).toBe(false)

    // 侧栏立即显示新环境名称与真实训练标签
    expect(wrapper.find('[data-testid="chat-env-mode-tag"]').text()).toBe('真实训练')
    expect(wrapper.find('[data-testid="chat-env-line"]').text()).toContain('新训练机 4090')
    expect(wrapper.find('[data-testid="chat-env-line"]').text()).toContain('trainer@10.0.0.9')
    const successCalls = vi.mocked(ElMessage.success).mock.calls.map((c) => String(c[0]))
    expect(successCalls.some((m) => m.includes('新训练机 4090') && m.includes('已创建并绑定'))).toBe(true)
    // 密码不得出现在任何提示文案中
    expect(successCalls.join('')).not.toContain('super-secret-password')
    expect(vi.mocked(ElMessage.error).mock.calls.map((c) => String(c[0])).join('')).not.toContain('super-secret-password')
    wrapper.unmount()
  })

  it('创建接口失败时展示错误、不关闭弹窗且不绑定', async () => {
    const state: MountState = { draft: draftDto(), envs: [] }
    vi.mocked(createTrainingEnv).mockRejectedValue(new Error('主机不可达'))
    const wrapper = await mountChat(state)

    await wrapper.find('[data-testid="chat-env-new-btn"]').trigger('click')
    await fillEnvForm(wrapper)
    await submitEnvForm(wrapper)

    expect(wrapper.find('[data-testid="env-form-error"]').text()).toContain('主机不可达')
    expect(wrapper.find('[data-testid="env-name-input"]').exists()).toBe(true)
    expect(api.put).not.toHaveBeenCalled()
    expect(listTrainingEnvs).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="chat-env-mode-tag"]').text()).toBe('模拟模式')
    wrapper.unmount()
  })

  it('创建成功但绑定失败时提示已创建但绑定失败并刷新环境列表供手动选择', async () => {
    const state: MountState = { draft: draftDto(), envs: [] }
    vi.mocked(createTrainingEnv).mockResolvedValue(ENV)
    vi.mocked(api.put).mockImplementation(async () => {
      // 环境已创建，后续列表可查到
      state.envs = [ENV]
      throw new Error('草稿已失效')
    })
    const wrapper = await mountChat(state)

    await wrapper.find('[data-testid="chat-env-new-btn"]').trigger('click')
    await fillEnvForm(wrapper)
    await submitEnvForm(wrapper)

    expect(api.put).toHaveBeenCalledWith('/projects/chat-drafts/1/training-env', { env_id: ENV.id })
    const errorCalls = vi.mocked(ElMessage.error).mock.calls.map((c) => String(c[0]))
    expect(errorCalls.some((m) => m.includes('已创建成功，但自动绑定失败') && m.includes('草稿已失效'))).toBe(true)
    // 列表已刷新：切换运行环境弹窗中可选新环境，草稿仍为模拟模式可手动选择
    const dialog = await openEnvSelectDialog(wrapper)
    const optionValues = dialog.findAll('[data-testid="chat-env-select"] option').map((o: any) => o.attributes('value'))
    expect(optionValues).toContain(String(ENV.id))
    expect(wrapper.find('[data-testid="chat-env-mode-tag"]').text()).toBe('模拟模式')
    expect(wrapper.find('[data-testid="env-name-input"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('在测试环境区域新建后自动绑定到 test-env 并显示独立测试环境标签', async () => {
    const state: MountState = { draft: draftDto(), envs: [] }
    vi.mocked(createTrainingEnv).mockResolvedValue(ENV)
    vi.mocked(api.put).mockImplementation(async () => {
      state.envs = [ENV]
      return draftDto({ test_env_id: ENV.id, test_env: envRef(ENV) })
    })
    const wrapper = await mountChat(state)

    await wrapper.find('[data-testid="chat-test-env-new-btn"]').trigger('click')
    await fillEnvForm(wrapper)
    await submitEnvForm(wrapper)

    expect(api.put).toHaveBeenCalledWith('/projects/chat-drafts/1/test-env', { env_id: ENV.id })
    expect(wrapper.find('[data-testid="chat-test-env-line"]').text()).toContain('新训练机 4090')
    expect(wrapper.find('[data-testid="chat-test-env-line"]').text()).toContain('独立测试环境')
    wrapper.unmount()
  })

  it('已有下拉选择行为不回归：切换运行环境仍调用绑定接口并更新标签', async () => {
    const state: MountState = { draft: draftDto(), envs: [ENV] }
    vi.mocked(api.put).mockResolvedValue(draftDto({ env_id: ENV.id, env: envRef(ENV) }))
    const wrapper = await mountChat(state)

    // 页面不再内联放下拉框；点击「切换运行环境」弹窗内选择
    expect(wrapper.find('[data-testid="chat-env-select"]').exists()).toBe(false)
    const dialog = await openEnvSelectDialog(wrapper)
    const select = dialog.find('[data-testid="chat-env-select"]')
    expect(select.findAll('option').map((o: any) => o.attributes('value'))).toContain(String(ENV.id))
    await select.setValue(String(ENV.id))
    await dialog.find('[data-testid="chat-env-select-save"]').trigger('click')
    await flushPromises()

    expect(api.put).toHaveBeenCalledWith('/projects/chat-drafts/1/training-env', { env_id: ENV.id })
    expect(wrapper.find('[data-testid="chat-env-select-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-env-mode-tag"]').text()).toBe('真实训练')
    expect(wrapper.find('[data-testid="chat-env-line"]').text()).toContain('新训练机 4090')
    expect(vi.mocked(ElMessage.success).mock.calls.map((c) => String(c[0])).some((m) => m.includes('运行环境已更新'))).toBe(true)
    wrapper.unmount()
  })

  it('运行环境 / 测试环境下拉只列出同类型环境，繁衍环境不混入', async () => {
    const state: MountState = {
      draft: draftDto(),
      envs: [
        makeEnv({ id: 1, name: '训练机 A', kind: 'training' }),
        makeEnv({ id: 2, name: '测试机 B', kind: 'test' }),
        makeEnv({ id: 3, name: '繁衍机 C', kind: 'breeding' }),
      ],
    }
    const wrapper = await mountChat(state)

    const trainDialog = await openEnvSelectDialog(wrapper)
    const trainText = trainDialog.findAll('[data-testid="chat-env-select"] option').map((o: any) => o.text()).join('|')
    expect(trainText).toContain('训练机 A')
    expect(trainText).not.toContain('测试机 B')
    expect(trainText).not.toContain('繁衍机 C')
    await trainDialog.find('[data-testid="chat-env-select-cancel"]').trigger('click')
    await flushPromises()

    // 测试环境弹窗：只列测试环境
    await wrapper.find('[data-testid="chat-test-env-edit"]').trigger('click')
    await flushPromises()
    const testDialog = wrapper.find('[data-testid="chat-env-select-dialog"]')
    const testText = testDialog.findAll('[data-testid="chat-env-select"] option').map((o: any) => o.text()).join('|')
    expect(testText).toContain('测试机 B')
    expect(testText).not.toContain('训练机 A')
    expect(testText).not.toContain('繁衍机 C')
    await testDialog.find('[data-testid="chat-env-select-cancel"]').trigger('click')
    await flushPromises()

    // 繁衍环境弹窗：只列繁衍环境
    await wrapper.find('[data-testid="chat-breed-env-edit"]').trigger('click')
    await flushPromises()
    const breedDialog = wrapper.find('[data-testid="chat-env-multi-dialog"]')
    expect(breedDialog.find('[data-testid="chat-breed-env-option-3"]').exists()).toBe(true)
    expect(breedDialog.find('[data-testid="chat-breed-env-option-1"]').exists()).toBe(false)
    expect(breedDialog.find('[data-testid="chat-breed-env-option-2"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('展示可调用工具、系统提示词与压缩情况', async () => {
    const state: MountState = {
      draft: draftDto({
        system_prompt: '你是项目筹备助手，负责把用户需求整理成项目档案。',
        available_tools: [
          { name: 'ask_user', description: '向用户提出一个待回答的问题', parameters: { type: 'object', properties: { question: { type: 'string' } } } },
          { name: 'update_profile', description: '更新项目档案字段', parameters: {} },
        ],
        compression: {
          compacted: true,
          dropped_messages: 12,
          kept_messages: 6,
          summary_tokens: 240,
          total_messages: 18,
          summary: '较早对话压缩摘录：已确认项目名称与任务',
        },
      }),
      envs: [],
    }
    const wrapper = await mountChat(state)

    // 默认全部收起：把空间留给对话内容
    expect(wrapper.find('[data-testid="chat-agent-tools"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-agent-system-prompt"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-compression"]').exists()).toBe(false)
    // 顶部按钮行：搜索 / 工具 / 提示词 / 压缩
    for (const id of ['chat-search-toggle', 'chat-tools-toggle', 'chat-prompt-toggle', 'chat-compression-toggle']) {
      expect(wrapper.find(`[data-testid="${id}"]`).exists()).toBe(true)
    }
    await wrapper.find('[data-testid="chat-tools-toggle"]').trigger('click')
    const tools = wrapper.find('[data-testid="chat-agent-tools"]')
    expect(tools.text()).toContain('可用工具（2）')
    expect(tools.find('.tool-title').text()).toBe('询问用户')
    expect(tools.text()).toContain('ask_user')

    // 顶部面板互斥：打开「提示词」后「工具」收起
    await wrapper.find('[data-testid="chat-prompt-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="chat-agent-tools"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-agent-system-prompt-text"]').text()).toContain('你是项目筹备助手')

    await wrapper.find('[data-testid="chat-compression-toggle"]').trigger('click')
    const comp = wrapper.find('[data-testid="chat-compression"]')
    expect(comp.exists()).toBe(true)
    expect(comp.find('[data-testid="chat-compression-status"]').text()).toContain('精简 12 条')
    await comp.find('[data-testid="chat-compression-summary"] summary').trigger('click')
    expect(comp.find('[data-testid="chat-compression-summary-text"]').text()).toContain('已确认项目名称')
    // 压缩面板带「立即压缩」按钮；再次点击顶部按钮收起
    expect(comp.find('[data-testid="chat-compact-btn"]').exists()).toBe(true)
    await wrapper.find('[data-testid="chat-compression-toggle"]').trigger('click')
    expect(wrapper.find('[data-testid="chat-compression"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('从测试环境区域新建时表单预选「测试环境」类型', async () => {
    const state: MountState = { draft: draftDto(), envs: [] }
    const wrapper = await mountChat(state)

    await wrapper.find('[data-testid="chat-test-env-new-btn"]').trigger('click')
    expect((wrapper.find('[data-testid="env-kind-select"]').element as HTMLSelectElement).value).toBe('test')

    await wrapper.find('[data-testid="env-cancel-btn"]').trigger('click')
    await wrapper.find('[data-testid="chat-env-new-btn"]').trigger('click')
    expect((wrapper.find('[data-testid="env-kind-select"]').element as HTMLSelectElement).value).toBe('training')
    wrapper.unmount()
  })
})
