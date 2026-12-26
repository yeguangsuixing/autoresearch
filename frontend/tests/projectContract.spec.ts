import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  bindProjectEnv: vi.fn(),
  bindProjectTestEnv: vi.fn(),
  checkProjectTests: vi.fn(),
  deleteProjectTest: vi.fn(),
  listTrainingEnvs: vi.fn(),
  validateProjectContract: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, listTrainingEnvs, validateProjectContract } from '../src/api/client'
import ProjectView from '../src/views/ProjectView.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue
        ? h('div', { class: 'el-dialog' }, [h('h3', props.title || ''), slots.default ? slots.default() : null])
        : null
  },
})

const stubs = {
  DatasetEditorDialog: true,
  TargetDialog: true,
  'el-dialog': ElDialogStub,
}

function contractPayload(overrides: Record<string, any> = {}): any {
  return {
    ok: false,
    checked_at: '2026-12-24T08:30:00',
    env_id: 1,
    env_name: 'A100 训练机',
    test_env_id: null,
    test_env_name: '',
    checks: [
      { name: 'orbit_metrics', label: 'orbit_metrics.py', ok: true, detail: '已找到：/data/ref-project/orbit_metrics.py' },
      { name: 'orbit_eval', label: 'orbit_eval.py', ok: true, detail: '已找到：/data/ref-project/orbit_eval.py' },
      { name: 'train_entry', label: '训练入口（逐 epoch checkpoint）', ok: false, detail: 'train.py 缺少 checkpoints.jsonl' },
    ],
    error: '',
    ...overrides,
  }
}

function project(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    firm_id: 1,
    owner_id: 1,
    owner_name: '林星河',
    name: '契约展示项目',
    domain: 0,
    share: false,
    mine: true,
    version: 1,
    info: ['契约展示项目', '图像分类', 'CPU', '8:1:1', '准确率', '仅调整训练代码'],
    metric_keys: [0],
    base_metrics: [],
    metric_names: ['准确率'],
    dataset: { ver: 1, rows: [['train', '图像', '/data/train', 1, 0, '']] },
    dataset_version: 1,
    tests: [],
    brief: '',
    goals: [],
    env_id: 1,
    test_env_id: null,
    task_type: 'vision',
    task_type_label: '视觉',
    contract: contractPayload(),
    ...overrides,
  }
}

const BREEDING = {
  config: { command: '', command_cwd: '', blacklist: { entries: [], paths: [] }, quarantine_retention_days: 7, timeout_seconds: 86400 },
  tasks: [],
  can_manage: true,
  env_bound: true,
  env: { id: 1, name: 'A100 训练机', host: '10.0.0.5', remote_root: '/tmp/orbit' },
}

const wrappers: any[] = []

function mountProject(projectData: any) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === `/projects/${projectData.id}`) return Promise.resolve(projectData)
    if (url === `/projects/${projectData.id}/breeding`) return Promise.resolve(BREEDING)
    return Promise.reject(new Error('unexpected GET ' + url))
  })
  vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
  const wrapper = mount(ProjectView, { global: { renderStubDefaultSlot: true, stubs } })
  wrappers.push(wrapper)
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  for (const w of wrappers.splice(0)) w.unmount()
})

describe('ProjectView 训练契约', () => {
  it('展示契约状态、逐项检查、环境与最近校验时间', async () => {
    const wrapper = mountProject(project())
    await flushPromises()

    const card = wrapper.find('[data-testid="project-contract-card"]')
    expect(card.exists()).toBe(true)
    expect(wrapper.find('[data-testid="project-contract-status"]').text()).toBe('未通过')
    expect(wrapper.find('[data-testid="project-contract-env"]').text()).toBe('A100 训练机')
    expect(wrapper.find('[data-testid="project-contract-checked-at"]').text()).toBe('2026-12-24 08:30:00')
    const checks = wrapper.findAll('[data-testid="project-contract-check"]')
    expect(checks).toHaveLength(3)
    expect(checks[2].text()).toContain('训练入口（逐 epoch checkpoint）')
    expect(checks[2].text()).toContain('缺少 checkpoints.jsonl')
  })

  it('点击校验契约调用接口并刷新卡片', async () => {
    const wrapper = mountProject(project())
    await flushPromises()
    vi.mocked(validateProjectContract).mockResolvedValue(contractPayload({
      ok: true,
      checked_at: '2026-12-24T09:00:00',
      checks: [
        { name: 'orbit_metrics', label: 'orbit_metrics.py', ok: true, detail: '已找到' },
        { name: 'orbit_eval', label: 'orbit_eval.py', ok: true, detail: '已找到' },
        { name: 'train_entry', label: '训练入口（逐 epoch checkpoint）', ok: true, detail: '已逐 epoch 保存 checkpoint' },
      ],
    }) as any)

    await wrapper.find('[data-testid="project-contract-validate"]').trigger('click')
    await flushPromises()

    expect(validateProjectContract).toHaveBeenCalledWith(1)
    expect(wrapper.find('[data-testid="project-contract-status"]').text()).toBe('已通过')
    expect(wrapper.find('[data-testid="project-contract-checked-at"]').text()).toBe('2026-12-24 09:00:00')
    expect(wrapper.findAll('[data-testid="project-contract-check"]')).toHaveLength(3)
  })

  it('尚未校验时展示空状态', async () => {
    const wrapper = mountProject(project({ contract: null }))
    await flushPromises()
    expect(wrapper.find('[data-testid="project-contract-status"]').text()).toBe('未校验')
    expect(wrapper.find('[data-testid="project-contract-empty"]').text()).toContain('尚未校验')
    expect(wrapper.findAll('[data-testid="project-contract-check"]')).toHaveLength(0)
  })

  it('可保存项目默认训练启动命令', async () => {
    const template = 'torchrun --nproc_per_node={gpu_count} train.py --seed {seed}'
    vi.mocked(api.put).mockResolvedValue(project({ run_command: template }) as any)
    const wrapper = mountProject(project({ mine: true }))
    await flushPromises()
    const input = wrapper.find('[data-testid="project-run-command-input"]')
    expect(input.exists()).toBe(true)
    await input.setValue(template)
    await flushPromises()
    await wrapper.find('[data-testid="project-run-command-save"]').trigger('click')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/projects/1/run-command', { command: template })
  })

})
