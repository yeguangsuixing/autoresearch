import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  bindProjectEnv: vi.fn(),
  bindProjectTestEnv: vi.fn(),
  bindProjectBreedEnvs: vi.fn(),
  bindDraftBreedEnvs: vi.fn(),
  checkProjectTests: vi.fn(),
  listTrainingEnvs: vi.fn(),
  validateProjectContract: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn() },
}))

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '1' } }),
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, listTrainingEnvs } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import ProjectView from '../src/views/ProjectView.vue'

const TYPE_OPTIONS = [
  { value: 'vision', label: '视觉' },
  { value: 'acoustic', label: '声学' },
  { value: 'generic', label: '通用' },
  { value: 'wake_word', label: '语音唤醒' },
  { value: 'asr', label: '语音识别' },
]

const KIND_OPTIONS = [
  { value: 'wake', label: '唤醒测试集' },
  { value: 'false_wake', label: '误唤醒测试集' },
  { value: '', label: '普通测试集' },
]

function acousticProject(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    firm_id: 1,
    owner_id: 1,
    owner_name: '林星河',
    name: '语音降噪项目',
    domain: 0,
    share: false,
    mine: true,
    version: 3,
    info: ['语音降噪项目', '语音降噪', 'CPU', '8:1:1', 'PESQ、STOI、RTF', '仅调整训练代码'],
    metric_keys: [0, 1, 2],
    base_metrics: [],
    metric_names: ['PESQ', 'STOI', 'RTF'],
    dataset: { ver: 1, rows: [] },
    dataset_version: 1,
    tests: [['基准测试集', '/data/test', '默认测试集', '']],
    brief: '',
    goals: [],
    env_id: null,
    test_env_id: null,
    task_type: 'acoustic',
    task_type_label: '声学',
    task_type_options: TYPE_OPTIONS,
    test_kind_options: KIND_OPTIONS,
    metric_defs: [
      { key: 'pesq', name: 'PESQ', label: 'PESQ', unit: '', direction: 'ge', decimals: 3, format: 'number' },
      { key: 'stoi', name: 'STOI', label: 'STOI', unit: '', direction: 'ge', decimals: 3, format: 'number' },
      { key: 'rtf', name: 'RTF', label: 'RTF', unit: '', direction: 'le', decimals: 2, format: 'number' },
    ],
    resource_options: null,
    ...overrides,
  }
}

function wakeProject(overrides: Record<string, any> = {}): any {
  return acousticProject({
    version: 4,
    task_type: 'wake_word',
    task_type_label: '语音唤醒',
    metric_keys: [0, 1],
    metric_names: ['唤醒率 %', '误唤醒次数'],
    metric_defs: [
      { key: 'wake_rate', name: '唤醒率', label: '唤醒率 %', unit: '%', direction: 'ge', decimals: 2, format: 'percent', test_metric: 'wake_rate', test_kind: 'wake' },
      { key: 'false_wake_count', name: '误唤醒次数', label: '误唤醒次数', unit: '次', direction: 'le', decimals: 0, format: 'integer', test_metric: 'false_wake_count', test_kind: 'false_wake' },
    ],
    ...overrides,
  })
}

async function mountView(project: any) {
  vi.mocked(api.get).mockResolvedValue(project)
  vi.mocked(listTrainingEnvs).mockResolvedValue({ items: [] } as any)
  const wrapper = mount(ProjectView, {
    global: {
      renderStubDefaultSlot: true,
      stubs: {
        DatasetEditorDialog: true,
        TargetDialog: true,
        'el-dialog': true,
      },
    },
  })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('项目页修改项目类型', () => {
  it('属主显示类型控件，选择新类型后确认并更新页面', async () => {
    const wrapper = await mountView(acousticProject())
    expect(wrapper.find('[data-testid="project-type-badge"]').text()).toBe('声学')
    const select = wrapper.find('[data-testid="project-type-select"]')
    expect((select.element as HTMLSelectElement).value).toBe('acoustic')
    expect(wrapper.find('[data-testid="project-type-save"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="test-kind-0"]').exists()).toBe(false)

    const values = select.findAll('option').map((o) => (o.element as HTMLOptionElement).value)
    expect(values).toEqual(['vision', 'acoustic', 'generic', 'wake_word', 'asr'])

    await select.setValue('wake_word')
    expect(wrapper.find('[data-testid="project-type-save"]').attributes('disabled')).toBeUndefined()

    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    vi.mocked(api.put).mockResolvedValue(wakeProject())
    await wrapper.find('[data-testid="project-type-save"]').trigger('click')
    await flushPromises()

    expect(ElMessageBox.confirm).toHaveBeenCalledTimes(1)
    const confirmText = String(vi.mocked(ElMessageBox.confirm).mock.calls[0][0])
    expect(confirmText).toContain('新的配置版本')
    expect(confirmText).toContain('已有目标保持原指标定义')
    expect(confirmText).toContain('切离语音唤醒会清空测试集类型')

    expect(api.put).toHaveBeenCalledWith('/projects/1/task-type', { task_type: 'wake_word' })
    expect(wrapper.find('[data-testid="project-type-badge"]').text()).toBe('语音唤醒')
    expect((wrapper.find('[data-testid="project-type-select"]').element as HTMLSelectElement).value).toBe('wake_word')
    expect(wrapper.find('[data-testid="project-type-save"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="test-kind-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="add-test-kind"]').exists()).toBe(true)
    expect(ElMessage.success).toHaveBeenCalledWith('项目类型已更新')
  })

  it('取消确认不调用接口', async () => {
    const wrapper = await mountView(acousticProject())
    await wrapper.find('[data-testid="project-type-select"]').setValue('wake_word')
    vi.mocked(ElMessageBox.confirm).mockRejectedValue('cancel')
    await wrapper.find('[data-testid="project-type-save"]').trigger('click')
    await flushPromises()
    expect(api.put).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="project-type-badge"]').text()).toBe('声学')
  })

  it('接口失败时提示错误并恢复下拉值', async () => {
    const wrapper = await mountView(acousticProject())
    await wrapper.find('[data-testid="project-type-select"]').setValue('asr')
    vi.mocked(ElMessageBox.confirm).mockResolvedValue('confirm' as any)
    vi.mocked(api.put).mockRejectedValue(new Error('不能跨领域修改项目类型'))
    await wrapper.find('[data-testid="project-type-save"]').trigger('click')
    await flushPromises()
    expect(ElMessage.error).toHaveBeenCalledWith('不能跨领域修改项目类型')
    expect((wrapper.find('[data-testid="project-type-select"]').element as HTMLSelectElement).value).toBe('acoustic')
    expect(wrapper.find('[data-testid="project-type-badge"]').text()).toBe('声学')
  })

  it('选项缺失时回退内置列表并补齐当前类型；非属主不显示控件', async () => {
    const p = acousticProject({ task_type_options: undefined, task_type: 'custom_x', task_type_label: '' })
    const wrapper = await mountView(p)
    const values = wrapper.find('[data-testid="project-type-select"]').findAll('option').map((o) => (o.element as HTMLOptionElement).value)
    expect(values).toEqual(['vision', 'acoustic', 'generic', 'wake_word', 'asr', 'custom_x'])

    const readonly = await mountView(acousticProject({ mine: false }))
    expect(readonly.find('[data-testid="project-type-select"]').exists()).toBe(false)
    expect(readonly.find('[data-testid="project-type-save"]').exists()).toBe(false)
  })
})
