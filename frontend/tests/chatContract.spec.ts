import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { draftId: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, listTrainingEnvs, streamRequest, validateDraftContract } from '../src/api/client'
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
    status: 'draft',
    generating: false,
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
  const copy = JSON.parse(JSON.stringify(draft))
  const pid = copy.kind === 'modify' ? Number(copy.project_id || 0) : 0
  vi.mocked(api.get).mockImplementation((url: string) => {
  // 修改草稿会顺带读取项目初始 Prompt 快照（/projects/{id}）
  if (pid && url === `/projects/${pid}`) return Promise.resolve({ id: pid, brief: '' } as any)
    if (url.startsWith('/projects/chat-drafts/')) return Promise.resolve(JSON.parse(JSON.stringify(copy)))
    return Promise.reject(new Error('unexpected GET ' + url))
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

  it('契约修复草稿：标题与顶部提示「契约修复」，待消费指令自动发起首轮对话流', async () => {
    const fixPrompt = '请帮我修复本项目的训练契约（契约修复任务）。'
    let finish!: () => void
    vi.mocked(streamRequest).mockImplementation(((path: string, body: any, onEvent: (ev: any) => void) => {
      onEvent({ type: 'text', delta: '已检查 orbit_metrics.py' })
      return new Promise<void>((resolve) => {
        finish = () => {
          onEvent({
            type: 'done',
            draft: draftDto({
              id: 9, kind: 'modify', project_id: 3, values: ['契约项目', '任务', '环境', '数据', '指标', '约束'],
              env_id: 1, env: null, ready: true, changed: true, contract_fix: true, contract_fix_pending: false,
              contract: { ...contract(true), version: 2 },
            }),
          })
          resolve()
        }
      })
    }) as any)
    const wrapper = await mountChat(draftDto({
      id: 9, kind: 'modify', project_id: 3, values: ['契约项目', '任务', '环境', '数据', '指标', '约束'],
      env_id: null, env: null, contract_fix: true, contract_fix_pending: true, contract_fix_prompt: fixPrompt,
      messages: [{ role: 'user', content: fixPrompt, created_at: '2026-12-28 10:00:00' }],
      ready: true, changed: false,
    }))
    expect(wrapper.find('[data-testid="chat-contract-fix-badge"]').text()).toBe('契约修复')
    expect(wrapper.find('[data-testid="chat-contract-fix-note"]').text()).toContain('契约修复')
    expect(streamRequest).toHaveBeenCalledTimes(1)
    expect(vi.mocked(streamRequest).mock.calls[0][0]).toBe('/projects/chat-drafts/9/messages/stream')
    expect(vi.mocked(streamRequest).mock.calls[0][1]).toEqual({})
    // 生成中：流式输出显示，且不会重复触发
    expect(wrapper.find('[data-testid="chat-streaming"]').exists()).toBe(true)
    expect(streamRequest).toHaveBeenCalledTimes(1)
    finish()
    await flushPromises()
    // 仅契约变化（changed=true）的修改草稿可提交；契约已通过最新规则校验，无旧版提示
    const confirmBtn = wrapper.find('[data-testid="chat-confirm"]')
    expect(confirmBtn.attributes('disabled')).toBeUndefined()
    expect(confirmBtn.text()).toContain('确认修改')
    expect(wrapper.find('[data-testid="chat-contract-legacy"]').exists()).toBe(false)
    expect(streamRequest).toHaveBeenCalledTimes(1)
  })

  it('契约修复指令已被消费（contract_fix_pending=false）时不自动发起对话', async () => {
    const wrapper = await mountChat(draftDto({
      id: 10, kind: 'modify', project_id: 3, values: ['契约项目', '任务', '环境', '数据', '指标', '约束'],
      env_id: null, env: null, contract_fix: true, contract_fix_pending: false,
      messages: [{ role: 'user', content: '请帮我修复本项目的训练契约（契约修复任务）。' }],
      ready: true, changed: true,
    }))
    expect(wrapper.find('[data-testid="chat-contract-fix-badge"]').text()).toBe('契约修复')
    expect(streamRequest).not.toHaveBeenCalled()
  })

  it('普通修改草稿不显示契约修复提示', async () => {
    const wrapper = await mountChat(draftDto({
      id: 11, kind: 'modify', project_id: 3, values: ['契约项目', '任务', '环境', '数据', '指标', '约束'],
      env_id: null, env: null, ready: true, changed: false,
    }))
    expect(wrapper.find('[data-testid="chat-contract-fix-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="chat-contract-fix-note"]').exists()).toBe(false)
    expect(streamRequest).not.toHaveBeenCalled()
    // 修改草稿无变更时提交按钮禁用；契约结果变化（changed=true）后由后端 changed 放行
    expect(wrapper.find('[data-testid="chat-confirm"]').attributes('disabled')).toBeDefined()
  })

  it('旧版规则校验通过的契约提示按旧版规则校验，最新版不提示', async () => {
    const legacy = await mountChat(draftDto({ contract: contract(true) }))
    expect(legacy.find('[data-testid="chat-contract-legacy"]').exists()).toBe(true)
    const latest = await mountChat(draftDto({ contract: { ...contract(true), version: 2 } }))
    expect(latest.find('[data-testid="chat-contract-legacy"]').exists()).toBe(false)
  })
})