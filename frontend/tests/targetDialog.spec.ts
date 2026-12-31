import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'
import type { MetricDef, Project, ResourceOptions, TestItem } from '../src/api/types'
import { conditionText, fmtMetric, testKind, testKindLabel } from '../src/utils/format'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

import { api } from '../src/api/client'
import TargetDialog from '../src/components/TargetDialog.vue'

import { ElDialogStub } from './helpers/elDialogStub'

const WAKE_DEFS: MetricDef[] = [
  {
    key: 'wake_rate',
    name: '唤醒率',
    label: '唤醒率 %',
    unit: '%',
    direction: 'ge',
    decimals: 2,
    format: 'percent',
    test_metric: 'wake_rate',
    test_kind: 'wake',
    aggregate: 'avg',
    summable: false,
  },
  {
    key: 'false_wake_count',
    name: '误唤醒次数',
    label: '误唤醒次数',
    unit: '次',
    direction: 'le',
    decimals: 0,
    format: 'integer',
    test_metric: 'false_wake_count',
    test_kind: 'false_wake',
    aggregate: 'sum',
    summable: true,
  },
]

const WAKE_TESTS: TestItem[] = [
  ['基准测试集', '/data/test', '默认测试集', ''],
  ['唤醒测试集A', '/data/test_wake_a', '唤醒A', 'wake'],
  ['唤醒测试集B', '/data/test_wake_b', '唤醒B', 'wake'],
  ['误唤醒测试集X', '/data/test_fw_x', '误唤醒X', 'false_wake'],
]

const LEGACY_DEFS: MetricDef[] = [
  { key: 'acc', name: '准确率', label: '准确率 %', unit: '%', direction: 'ge', decimals: 2, format: 'percent' },
  { key: 'recall', name: '召回率', label: '召回率 %', unit: '%', direction: 'ge', decimals: 2, format: 'percent' },
  { key: 'lat', name: '延迟', label: '延迟 ms', unit: 'ms', direction: 'le', decimals: 2, format: 'ms' },
]

function wakeProject(overrides: Partial<Project> = {}): any {
  return {
    id: 11,
    name: '语音唤醒项目',
    domain: 0,
    task_type: 'wake_word',
    task_type_label: '语音唤醒',
    metric_names: ['唤醒率 %', '误唤醒次数'],
    metric_keys: [0, 1],
    metric_defs: WAKE_DEFS,
    test_kind_options: [
      { value: 'wake', label: '唤醒测试集' },
      { value: 'false_wake', label: '误唤醒测试集' },
      { value: '', label: '普通测试集' },
    ],
    tests: WAKE_TESTS,
    resource_options: {
      mode: 'sim',
      env_id: null,
      env_name: '',
      max_parallel: null,
      probed: false,
      cpu_count: null,
      gpus: [],
      has_gpu: false,
      cpu_max: 50,
      slot_max: 50,
    } as ResourceOptions,
    ...overrides,
  }
}

function legacyProject(overrides: Partial<Project> = {}): any {
  return {
    id: 12,
    name: '通用项目',
    domain: 0,
    task_type: 'generic',
    task_type_label: '通用',
    metric_names: ['准确率 %', '召回率 %', '延迟 ms'],
    metric_keys: [0, 1, 2],
    metric_defs: LEGACY_DEFS,
    tests: [['基准测试集', '/data/test', '默认测试集', '']],
    resource_options: null,
    ...overrides,
  }
}

function mountDialog(props: { project: any; previousGoal?: any; modelValue?: boolean }) {
  return mount(TargetDialog, {
    props: { modelValue: props.modelValue ?? true, project: props.project, previousGoal: props.previousGoal ?? null },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
}

async function submitForm(wrapper: any) {
  await wrapper.find('form').trigger('submit')
  await flushPromises()
}

function optionValues(wrapper: any, testid: string): string[] {
  return wrapper.find(`[data-testid="${testid}"]`).findAll('option').map((o: any) => o.attributes('value'))
}

describe('目标条件格式化工具', () => {
  it('fmtMetric 按指标定义格式化，缺失定义时回退 shortVal', () => {
    expect(fmtMetric(WAKE_DEFS, 0, 95.123)).toBe('95.12%')
    expect(fmtMetric(WAKE_DEFS, 1, 7.6)).toBe('8 次')
    expect(fmtMetric(WAKE_DEFS, 1, 7.6, 0, false)).toBe('8')
    expect(fmtMetric(undefined, 0, 97.123, 0)).toBe('97.12%')
    expect(fmtMetric(undefined, 2, 11.5, 0)).toBe('11.50 ms')
    const msDef: MetricDef = { key: 'lat', name: '延迟', label: '延迟', unit: 'ms', direction: 'le', decimals: 2, format: 'ms' }
    expect(fmtMetric([msDef], 0, 12.345)).toBe('12.35 ms')
  })

  it('conditionText 生成 single/avg/sum 摘要', () => {
    expect(conditionText({ metric: 'wake_rate', metric_label: '唤醒率', scope: 'single', tests: ['唤醒测试集A'], op: 'ge', value: 95, unit: '%' }, WAKE_DEFS)).toBe(
      '唤醒测试集A 唤醒率 ≥ 95%',
    )
    expect(conditionText({ metric: 'wake_rate', metric_label: '唤醒率', scope: 'avg', tests: ['A', 'B'], op: 'ge', value: 93, unit: '%' }, WAKE_DEFS)).toBe(
      'A、B 平均唤醒率 ≥ 93%',
    )
    expect(
      conditionText({ metric: 'false_wake_count', metric_label: '误唤醒次数', scope: 'sum', tests: ['A', 'B'], op: 'le', value: 8, unit: '次' }, WAKE_DEFS),
    ).toBe('A、B 总误唤醒次数 ≤ 8')
  })

  it('testKind / testKindLabel 兼容 3/4 元组', () => {
    expect(testKind(['a', '/a', 'd'])).toBe('')
    expect(testKind(['a', '/a', 'd', 'wake'])).toBe('wake')
    expect(testKind(['a', '/a', 'd', 'false_wake'])).toBe('false_wake')
    expect(testKindLabel('wake')).toBe('唤醒测试集')
    expect(testKindLabel('', [{ value: '', label: '普通测试集' }])).toBe('普通测试集')
  })
})

describe('TargetDialog 唤醒项目目标弹窗', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(api.post).mockResolvedValue({ id: 101 })
  })

  it('统一目标要求区：语音唤醒不再提供整体唤醒率/误唤醒次数选项，默认 1 条平均唤醒率条件并勾选唤醒测试集', async () => {
    const wrapper = mountDialog({ project: wakeProject() })
    expect(wrapper.find('[data-testid="target-requirements"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="target-add-req"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="target-requirements-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="req-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="req-1"]').exists()).toBe(false)

    // 默认行：多个唤醒测试集的平均唤醒率（不再有整体选项）
    const typeSelect = wrapper.find('[data-testid="req-type-0"]')
    expect((typeSelect.element as HTMLSelectElement).value).toBe('wake_rate|avg')
    const opts = typeSelect.findAll('option').map((o) => ({ value: o.attributes('value'), text: o.text() }))
    expect(opts.map((o) => o.value)).toEqual([
      'wake_rate|single',
      'wake_rate|avg',
      'false_wake_count|single',
      'false_wake_count|sum',
    ])
    expect(opts.some((o) => o.value?.startsWith('overall:'))).toBe(false)
    expect(opts[0].text).toBe('单个唤醒测试集的唤醒率')
    expect(opts[1].text).toBe('多个唤醒测试集的平均唤醒率')
    expect(opts[2].text).toBe('单个误唤醒测试集的误唤醒次数')
    expect(opts[3].text).toBe('多个误唤醒测试集的误唤醒总次数')

    // 新建目标不预填目标值；默认勾选全部唤醒测试集，实时预览为待填写
    expect((wrapper.find('[data-testid="req-value-0"]').element as HTMLInputElement).value).toBe('')
    expect((wrapper.find('[data-testid="req-tests-0-唤醒测试集A"]').element as HTMLInputElement).checked).toBe(true)
    expect((wrapper.find('[data-testid="req-tests-0-唤醒测试集B"]').element as HTMLInputElement).checked).toBe(true)
    expect(wrapper.find('[data-testid="req-tests-0-误唤醒测试集X"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="req-preview-0"]').text()).toBe('唤醒测试集A、唤醒测试集B 平均唤醒率 ≥ —')

    // 参与评测的独立测试集独立勾选区已移除（测试集由目标要求与项目默认推断）
    expect(wrapper.find('[data-testid="target-tests-note"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="target-test-0"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="target-test-kind-0"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="target-test-kind-hint"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('参与评测的独立测试集（至少一项）')
    // 唤醒项目显示误唤醒优先提示
    const hint = wrapper.find('[data-testid="wake-priority-hint"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toBe('误唤醒优先：先保证误唤醒达标，再尽量提高唤醒率')
  })

  it('非唤醒项目不显示误唤醒优先提示', async () => {
    const wrapper = mountDialog({ project: legacyProject() })
    expect(wrapper.find('[data-testid="wake-priority-hint"]').exists()).toBe(false)
  })

  it('添加按测试集要求后测试集选择区清晰可见，single 下拉 / avg、sum 复选框按类型过滤并实时预览', async () => {
    const wrapper = mountDialog({ project: wakeProject() })
    await wrapper.find('[data-testid="target-add-req"]').trigger('click')
    expect(wrapper.find('[data-testid="req-1"]').exists()).toBe(true)

    // 新增要求默认第一条按测试集条件：wake_rate|single，显示下拉测试集选择区
    expect((wrapper.find('[data-testid="req-type-1"]').element as HTMLSelectElement).value).toBe('wake_rate|single')
    const singleSelect = wrapper.find('[data-testid="req-test-1"]')
    expect(singleSelect.exists()).toBe(true)
    expect(singleSelect.element.tagName).toBe('SELECT')
    const testOpts = singleSelect.findAll('option').map((o) => ({ value: o.attributes('value'), text: o.text() }))
    expect(testOpts[0]).toEqual({ value: '', text: '请选择测试集' })
    expect(testOpts.map((o) => o.value)).toEqual(['', '唤醒测试集A', '唤醒测试集B'])
    expect(testOpts[1].text).toContain('唤醒测试集A')
    expect(testOpts[1].text).toContain('唤醒测试集')
    expect(wrapper.find('[data-testid="req-tests-1-唤醒测试集A"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="req-tests-empty-1"]').exists()).toBe(false)

    // 选择 single 测试集后实时预览
    await singleSelect.setValue('唤醒测试集A')
    await wrapper.find('[data-testid="req-value-1"]').setValue('95')
    expect(wrapper.find('[data-testid="req-preview-1"]').text()).toBe('唤醒测试集A 唤醒率 ≥ 95%')

    // 切换为 avg：复选框只列出唤醒测试集
    await wrapper.find('[data-testid="req-type-1"]').setValue('wake_rate|avg')
    expect(wrapper.find('[data-testid="req-test-1"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="req-tests-1-唤醒测试集A"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="req-tests-1-唤醒测试集B"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="req-tests-1-基准测试集"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="req-tests-1-误唤醒测试集X"]').exists()).toBe(false)
    await wrapper.find('[data-testid="req-tests-1-唤醒测试集A"]').setValue(true)
    await wrapper.find('[data-testid="req-tests-1-唤醒测试集B"]').setValue(true)
    await wrapper.find('[data-testid="req-value-1"]').setValue('93')
    expect(wrapper.find('[data-testid="req-preview-1"]').text()).toBe('唤醒测试集A、唤醒测试集B 平均唤醒率 ≥ 93%')

    // 切换为 sum：复选框只列出误唤醒测试集
    await wrapper.find('[data-testid="req-type-1"]').setValue('false_wake_count|sum')
    expect(wrapper.find('[data-testid="req-tests-1-误唤醒测试集X"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="req-tests-1-唤醒测试集A"]').exists()).toBe(false)
    await wrapper.find('[data-testid="req-tests-1-误唤醒测试集X"]').setValue(true)
    await wrapper.find('[data-testid="req-value-1"]').setValue('8')
    expect(wrapper.find('[data-testid="req-preview-1"]').text()).toBe('误唤醒测试集X 总误唤醒次数 ≤ 8')

    // 默认第 1 条（平均唤醒率）改为单个误唤醒测试集：下拉只列误唤醒测试集
    await wrapper.find('[data-testid="req-type-0"]').setValue('false_wake_count|single')
    expect(wrapper.find('[data-testid="req-test-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="req-test-0"]').findAll('option').map((o) => o.attributes('value'))).toEqual(['', '误唤醒测试集X'])
    await wrapper.find('[data-testid="req-test-0"]').setValue('误唤醒测试集X')
    await wrapper.find('[data-testid="req-value-0"]').setValue('5')
    expect(wrapper.find('[data-testid="req-preview-0"]').text()).toBe('误唤醒测试集X 误唤醒次数 ≤ 5')
  })

  it('添加多条要求、删除并提交包含 target 与 conditions 的 payload', async () => {
    const wrapper = mountDialog({ project: wakeProject() })
    await wrapper.find('[data-testid="target-name"]').setValue('唤醒率目标')
    // 第 1 条（默认）：唤醒测试集A、唤醒测试集B 平均唤醒率 ≥ 93%
    expect((wrapper.find('[data-testid="req-type-0"]').element as HTMLSelectElement).value).toBe('wake_rate|avg')
    await wrapper.find('[data-testid="req-value-0"]').setValue('93')
    // 第 2 条：多个误唤醒测试集的总误唤醒次数 ≤ 8
    await wrapper.find('[data-testid="target-add-req"]').trigger('click')
    expect((wrapper.find('[data-testid="req-type-1"]').element as HTMLSelectElement).value).toBe('wake_rate|single')
    await wrapper.find('[data-testid="req-type-1"]').setValue('false_wake_count|sum')
    await wrapper.find('[data-testid="req-tests-1-误唤醒测试集X"]').setValue(true)
    await wrapper.find('[data-testid="req-value-1"]').setValue('8')

    // 第 3 条：单个唤醒测试集 A 的唤醒率 ≥ 95%
    await wrapper.find('[data-testid="target-add-req"]').trigger('click')
    expect((wrapper.find('[data-testid="req-type-2"]').element as HTMLSelectElement).value).toBe('wake_rate|single')
    await wrapper.find('[data-testid="req-test-2"]').setValue('唤醒测试集A')
    await wrapper.find('[data-testid="req-value-2"]').setValue('95')

    // 第 4 条后删除
    await wrapper.find('[data-testid="target-add-req"]').trigger('click')
    expect(wrapper.find('[data-testid="req-3"]').exists()).toBe(true)
    await wrapper.find('[data-testid="req-remove-3"]').trigger('click')
    expect(wrapper.find('[data-testid="req-3"]').exists()).toBe(false)

    await wrapper.find('[data-testid="target-repeats"]').setValue('3')
    await submitForm(wrapper)
    expect(api.post).toHaveBeenCalledTimes(1)
    const [path, payload] = vi.mocked(api.post).mock.calls[0]
    expect(path).toBe('/goals')
    expect(payload.repeats).toBe(3)
    expect(payload.project_id).toBe(11)
    expect(payload.target).toEqual([null, null])
    expect(payload.conditions).toEqual([
      { metric: 'wake_rate', scope: 'avg', tests: ['唤醒测试集A', '唤醒测试集B'], op: 'ge', value: 93 },
      { metric: 'false_wake_count', scope: 'sum', tests: ['误唤醒测试集X'], op: 'le', value: 8 },
      { metric: 'wake_rate', scope: 'single', tests: ['唤醒测试集A'], op: 'ge', value: 95 },
    ])
    expect(payload.tests.map((t: TestItem) => t[0])).toContain('唤醒测试集A')
    expect(payload.tests.map((t: TestItem) => t[0])).toContain('误唤醒测试集X')
    expect(payload.concurrency).toBeUndefined()
    expect(payload.slots).toEqual(['CPU', 'CPU', 'CPU', 'CPU'])
  })

  it('空列表提示与校验；全部整体清空后仅条件仍可提交', async () => {
    const wrapper = mountDialog({ project: wakeProject() })
    await wrapper.find('[data-testid="target-name"]').setValue('仅条件目标')

    // 删除默认整体行 → 空列表提示
    await wrapper.find('[data-testid="req-remove-0"]').trigger('click')
    expect(wrapper.find('[data-testid="req-0"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="target-requirements-empty"]').text()).toBe('暂未添加目标要求')
    await submitForm(wrapper)
    expect(wrapper.find('[data-testid="target-error"]').text()).toBe('请至少添加一条目标要求')
    expect(api.post).not.toHaveBeenCalled()

    // 添加按测试集要求，未选测试集 → 报错
    await wrapper.find('[data-testid="target-add-req"]').trigger('click')
    expect((wrapper.find('[data-testid="req-type-0"]').element as HTMLSelectElement).value).toBe('wake_rate|single')
    await submitForm(wrapper)
    expect(wrapper.find('[data-testid="target-error"]').text()).toContain('第 1 条要求：请选择 1 个测试集')

    // 选了测试集但未填值
    await wrapper.find('[data-testid="req-test-0"]').setValue('唤醒测试集A')
    await submitForm(wrapper)
    expect(wrapper.find('[data-testid="target-error"]').text()).toContain('第 1 条要求：请填写目标值')

    // 误唤醒次数必须为整数
    await wrapper.find('[data-testid="req-type-0"]').setValue('false_wake_count|sum')
    await wrapper.find('[data-testid="req-tests-0-误唤醒测试集X"]').setValue(true)
    await wrapper.find('[data-testid="req-value-0"]').setValue('1.5')
    await submitForm(wrapper)
    expect(wrapper.find('[data-testid="target-error"]').text()).toContain('第 1 条要求：目标值必须为整数')

    await wrapper.find('[data-testid="req-value-0"]').setValue('3')
    await submitForm(wrapper)
    expect(api.post).toHaveBeenCalledTimes(1)
    const payload = vi.mocked(api.post).mock.calls[0][1]
    expect(payload.target).toEqual([null, null])
    expect(payload.conditions).toEqual([{ metric: 'false_wake_count', scope: 'sum', tests: ['误唤醒测试集X'], op: 'le', value: 3 }])
  })

  it('条件要求数值校验带「第 N 条要求」；整体选项不出现在任何下拉中', async () => {
    const wrapper = mountDialog({ project: wakeProject() })
    await wrapper.find('[data-testid="target-name"]').setValue('条件校验目标')
    await wrapper.find('[data-testid="req-value-0"]').setValue('93')
    await wrapper.find('[data-testid="target-add-req"]').trigger('click')
    expect(optionValues(wrapper, 'req-type-1')).not.toContain('overall:0')
    expect(optionValues(wrapper, 'req-type-1')).not.toContain('overall:1')
    await wrapper.find('[data-testid="req-type-1"]').setValue('false_wake_count|sum')
    await wrapper.find('[data-testid="req-tests-1-误唤醒测试集X"]').setValue(true)

    // 空值 / 负数 / 非整数校验
    await submitForm(wrapper)
    expect(wrapper.find('[data-testid="target-error"]').text()).toBe('第 2 条要求：请填写目标值')
    expect(api.post).not.toHaveBeenCalled()

    await wrapper.find('[data-testid="req-value-1"]').setValue('-1')
    await submitForm(wrapper)
    expect(wrapper.find('[data-testid="target-error"]').text()).toBe('第 2 条要求：目标值不能小于 0')

    await wrapper.find('[data-testid="req-value-1"]').setValue('1.5')
    await submitForm(wrapper)
    expect(wrapper.find('[data-testid="target-error"]').text()).toBe('第 2 条要求：目标值必须为整数')

    await wrapper.find('[data-testid="req-value-1"]').setValue('8')
    await submitForm(wrapper)
    expect(api.post).toHaveBeenCalledTimes(1)
    const payload = vi.mocked(api.post).mock.calls[0][1]
    expect(payload.target).toEqual([null, null])
    expect(payload.conditions).toEqual([
      { metric: 'wake_rate', scope: 'avg', tests: ['唤醒测试集A', '唤醒测试集B'], op: 'ge', value: 93 },
      { metric: 'false_wake_count', scope: 'sum', tests: ['误唤醒测试集X'], op: 'le', value: 8 },
    ])
  })

  it('项目测试集都未设置类型时给出明确空提示，仍显示测试集选择区', async () => {
    const wrapper = mountDialog({
      project: wakeProject({ tests: [['基准测试集', '/data/test', '默认测试集', '']] }),
    })
    await wrapper.find('[data-testid="target-add-req"]').trigger('click')
    expect(wrapper.find('[data-testid="req-test-1"]').exists()).toBe(true)
    const empty = wrapper.find('[data-testid="req-tests-empty-1"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toBe('暂无可选的唤醒测试集：请先在项目页把测试集类型设为「唤醒测试集」')

    await wrapper.find('[data-testid="req-type-1"]').setValue('wake_rate|avg')
    expect(wrapper.find('[data-testid="req-test-1"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="req-tests-empty-1"]').text()).toBe('暂无可选的唤醒测试集：请先在项目页把测试集类型设为「唤醒测试集」')

    await wrapper.find('[data-testid="req-type-1"]').setValue('false_wake_count|sum')
    expect(wrapper.find('[data-testid="req-tests-empty-1"]').text()).toBe('暂无可选的误唤醒测试集：请先在项目页把测试集类型设为「误唤醒测试集」')

    // 没有任何测试集时同样给出提示
    const emptyWrapper = mountDialog({ project: wakeProject({ tests: [] }) })
    await emptyWrapper.find('[data-testid="target-add-req"]').trigger('click')
    expect(emptyWrapper.find('[data-testid="req-tests-empty-1"]').exists()).toBe(true)
  })

  it('legacy 项目只提供整体要求（3 个指标），提交 target 长度 3', async () => {
    const wrapper = mountDialog({ project: legacyProject() })
    expect((wrapper.find('[data-testid="req-type-0"]').element as HTMLSelectElement).value).toBe('overall:0')
    expect(optionValues(wrapper, 'req-type-0')).toEqual(['overall:0', 'overall:1', 'overall:2'])
    expect(wrapper.find('[data-testid="req-preview-0"]').text()).toBe('整体 准确率 ≥ —')
    await wrapper.find('[data-testid="target-name"]').setValue('legacy 目标')
    await wrapper.find('[data-testid="req-value-0"]').setValue('96')
    await wrapper.find('[data-testid="target-add-req"]').trigger('click')
    expect((wrapper.find('[data-testid="req-type-1"]').element as HTMLSelectElement).value).toBe('overall:1')
    await wrapper.find('[data-testid="req-value-1"]').setValue('95')
    await wrapper.find('[data-testid="target-add-req"]').trigger('click')
    expect((wrapper.find('[data-testid="req-type-2"]').element as HTMLSelectElement).value).toBe('overall:2')
    await wrapper.find('[data-testid="req-value-2"]').setValue('12')
    expect(wrapper.find('[data-testid="req-preview-2"]').text()).toBe('整体 延迟 ≤ 12 ms')
    await submitForm(wrapper)
    expect(api.post).toHaveBeenCalledTimes(1)
    const payload = vi.mocked(api.post).mock.calls[0][1]
    expect(payload.target).toEqual([96, 95, 12])
    expect(payload.conditions).toBeUndefined()
  })

  it('resource_options 缺失或未探测时不显示“模拟模式”误标，也不生成虚构 GPU', async () => {
    const missing = mountDialog({ project: wakeProject({ resource_options: null }) })
    const info = missing.find('[data-testid="target-env-info"]').text()
    expect(info).not.toContain('模拟模式')
    expect(info).toContain('未获取到运行环境信息')
    expect(missing.find('[data-testid="resource-mode"]').exists()).toBe(false)
    expect(missing.find('[data-testid="gpu-use-0"]').exists()).toBe(false)
    await missing.find('[data-testid="target-name"]').setValue('CPU 目标')
    await missing.find('[data-testid="req-value-0"]').setValue('95')
    await submitForm(missing)
    const payload = vi.mocked(api.post).mock.calls[0][1]
    expect(payload.slots).toEqual(['CPU', 'CPU', 'CPU', 'CPU'])
    expect(payload.concurrency).toBeUndefined()

    const undefinedRo = mountDialog({ project: wakeProject({ resource_options: undefined }) })
    expect(undefinedRo.find('[data-testid="target-env-info"]').text()).not.toContain('模拟模式')
    expect(undefinedRo.find('[data-testid="gpu-use-0"]').exists()).toBe(false)
  })

  it('明确 mode=sim 时标明模拟模式，但不生成虚构 GPU 槽位', async () => {
    const resource: ResourceOptions = {
      mode: 'sim',
      env_id: null,
      env_name: '',
      max_parallel: null,
      probed: false,
      cpu_count: null,
      gpus: [],
      has_gpu: false,
      cpu_max: 50,
      slot_max: 50,
      legacy_gpu_count: 4,
    }
    const wrapper = mountDialog({ project: wakeProject({ resource_options: resource }) })
    expect(wrapper.find('[data-testid="target-env-info"]').text()).toBe('未绑定运行环境（模拟模式）')
    expect(wrapper.find('[data-testid="resource-mode"]').exists()).toBe(false)
    for (let i = 0; i < 4; i++) expect(wrapper.find(`[data-testid="gpu-use-${i}"]`).exists()).toBe(false)
    await wrapper.find('[data-testid="target-name"]').setValue('模拟 CPU 目标')
    await wrapper.find('[data-testid="req-value-0"]').setValue('95')
    await wrapper.find('[data-testid="target-concurrency"]').setValue('6')
    await submitForm(wrapper)
    const payload = vi.mocked(api.post).mock.calls[0][1]
    expect(payload.slots).toEqual(['CPU', 'CPU', 'CPU', 'CPU', 'CPU', 'CPU'])
    expect(payload.concurrency).toBeUndefined()
  })

  it('metric_defs 缺失时唤醒项目不再有整体选项，新建目标不预填假目标值', async () => {
    const p = wakeProject({
      metric_names: ['唤醒率 %', '误唤醒次数'],
      metric_defs: undefined,
      metric_keys: [],
      resource_options: null,
    })
    const wrapper = mountDialog({ project: p })
    expect((wrapper.find('[data-testid="target-name"]').element as HTMLInputElement).value).toBe('')
    // 没有 metric_defs 时无法生成按测试集条件，也拿不到整体选项 → 空列表提示
    expect(wrapper.find('[data-testid="target-requirements-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="req-type-0"]').exists()).toBe(false)
  })

  it('ssh 模式动态渲染探测到的 GPU 列表并校验槽位上限', async () => {
    const resource: ResourceOptions = {
      mode: 'ssh',
      env_id: 3,
      env_name: 'A100 训练机',
      max_parallel: 2,
      probed: true,
      cpu_count: 16,
      gpus: [
        { index: 0, name: 'RTX 4090', label: 'GPU 0 · RTX 4090' },
        { index: 1, name: 'RTX 4090', label: 'GPU 1 · RTX 4090' },
      ],
      has_gpu: true,
      cpu_max: 4,
      slot_max: 2,
    }
    const wrapper = mountDialog({ project: wakeProject({ resource_options: resource }) })
    expect(wrapper.find('[data-testid="target-env-info"]').text()).toContain('A100 训练机')
    expect(wrapper.find('[data-testid="target-resource-note"]').exists()).toBe(false)
    await wrapper.find('[data-testid="target-name"]').setValue('SSH 目标')
    await wrapper.find('[data-testid="req-value-0"]').setValue('95')
    // 不再有 CPU / GPU 单选：GPU 列表与 CPU 槽位数同时可见
    expect(wrapper.find('[data-testid="resource-mode"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="target-concurrency"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="gpu-use-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="gpu-use-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="gpu-use-2"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('GPU 1 · RTX 4090')

    await wrapper.find('[data-testid="gpu-use-0"]').setValue(true)
    await wrapper.find('[data-testid="gpu-limit-0"]').setValue('2')
    await wrapper.find('[data-testid="gpu-use-1"]').setValue(true)
    await wrapper.find('[data-testid="gpu-limit-1"]').setValue('1')
    expect(wrapper.find('[data-testid="target-total"]').text()).toContain('超过运行环境上限 2')
    expect(wrapper.find('[data-testid="target-total"]').classes()).toContain('warn')
    await submitForm(wrapper)
    expect(wrapper.find('[data-testid="target-error"]').text()).toBe('GPU 并发槽位不能超过运行环境上限 2')
    expect(api.post).not.toHaveBeenCalled()

    await wrapper.find('[data-testid="gpu-limit-0"]').setValue('1')
    await submitForm(wrapper)
    expect(api.post).toHaveBeenCalledTimes(1)
    const payload = vi.mocked(api.post).mock.calls[0][1]
    expect(payload.slots).toEqual(['GPU 0', 'GPU 1'])
    expect(payload.concurrency).toBeUndefined()
  })

  it('混合槽位：GPU 0 每卡 2 槽 + CPU 2 → slots 为 ["CPU","CPU","GPU 0","GPU 0"]', async () => {
    const resource: ResourceOptions = {
      mode: 'ssh',
      env_id: 3,
      env_name: 'A100 训练机',
      max_parallel: 2,
      probed: true,
      cpu_count: 16,
      gpus: [
        { index: 0, name: 'RTX 4090', label: 'GPU 0 · RTX 4090' },
        { index: 1, name: 'RTX 4090', label: 'GPU 1 · RTX 4090' },
      ],
      has_gpu: true,
      cpu_max: 4,
      slot_max: 4,
    }
    const wrapper = mountDialog({ project: wakeProject({ resource_options: resource }) })
    await wrapper.find('[data-testid="target-name"]').setValue('混合目标')
    await wrapper.find('[data-testid="req-value-0"]').setValue('95')
    // 新建且环境有 GPU：默认 0 个 CPU 槽位、不勾选任何 GPU
    expect((wrapper.find('[data-testid="target-concurrency"]').element as HTMLInputElement).value).toBe('0')
    await wrapper.find('[data-testid="target-concurrency"]').setValue('2')
    await wrapper.find('[data-testid="gpu-use-0"]').setValue(true)
    await wrapper.find('[data-testid="gpu-limit-0"]').setValue('2')
    expect((wrapper.find('[data-testid="gpu-limit-1"]').element as HTMLInputElement).disabled).toBe(true)
    const total = wrapper.find('[data-testid="target-total"]').text()
    expect(total).toContain('合计 4 个槽位')
    expect(total).toContain('CPU×2')
    expect(total).toContain('GPU 0×2')
    expect(wrapper.find('[data-testid="target-total"]').classes()).not.toContain('warn')

    await submitForm(wrapper)
    expect(api.post).toHaveBeenCalledTimes(1)
    const [path, payload] = vi.mocked(api.post).mock.calls[0]
    expect(path).toBe('/goals')
    expect(payload.slots).toEqual(['CPU', 'CPU', 'GPU 0', 'GPU 0'])
    expect(payload.concurrency).toBeUndefined()
  })

  it('新建目标全 CPU 2 槽 → slots 为两个 CPU；CPU 槽位数为 0 且未选 GPU 时报错', async () => {
    const resource: ResourceOptions = {
      mode: 'ssh',
      env_id: 3,
      env_name: 'A100 训练机',
      max_parallel: 2,
      probed: true,
      cpu_count: 16,
      gpus: [{ index: 0, name: 'RTX 4090', label: 'GPU 0 · RTX 4090' }],
      has_gpu: true,
      cpu_max: 4,
      slot_max: 4,
    }
    const wrapper = mountDialog({ project: wakeProject({ resource_options: resource }) })
    await wrapper.find('[data-testid="target-name"]').setValue('纯 CPU 目标')
    await wrapper.find('[data-testid="req-value-0"]').setValue('95')
    await submitForm(wrapper)
    expect(wrapper.find('[data-testid="target-error"]').text()).toBe('请至少设置 1 个 CPU 槽位或 1 个 GPU 槽位')
    expect(api.post).not.toHaveBeenCalled()

    await wrapper.find('[data-testid="target-concurrency"]').setValue('2')
    await submitForm(wrapper)
    expect(api.post).toHaveBeenCalledTimes(1)
    const payload = vi.mocked(api.post).mock.calls[0][1]
    expect(payload.slots).toEqual(['CPU', 'CPU'])
    expect(payload.concurrency).toBeUndefined()
  })

  it('ssh 模式 CPU 槽位数超过 cpu_max 时报错；超限合计条高亮', async () => {
    const resource: ResourceOptions = {
      mode: 'ssh',
      env_id: 3,
      env_name: 'A100 训练机',
      max_parallel: 2,
      probed: true,
      cpu_count: 16,
      gpus: [{ index: 0, name: 'RTX 4090', label: 'GPU 0 · RTX 4090' }],
      has_gpu: true,
      cpu_max: 4,
      slot_max: 4,
    }
    const wrapper = mountDialog({ project: wakeProject({ resource_options: resource }) })
    await wrapper.find('[data-testid="target-name"]').setValue('超限目标')
    await wrapper.find('[data-testid="req-value-0"]').setValue('95')
    await wrapper.find('[data-testid="target-concurrency"]').setValue('5')
    expect(wrapper.find('[data-testid="target-total"]').text()).toContain('超过运行环境上限 4')
    expect(wrapper.find('[data-testid="target-total"]').classes()).toContain('warn')
    await submitForm(wrapper)
    expect(wrapper.find('[data-testid="target-error"]').text()).toBe('并发数不能超过运行环境上限 4')
    expect(api.post).not.toHaveBeenCalled()
  })

  it('修订目标回填混合槽位（CPU 计数 + 每张 GPU 计数）', async () => {
    const resource: ResourceOptions = {
      mode: 'ssh',
      env_id: 3,
      env_name: 'A100 训练机',
      max_parallel: 2,
      probed: true,
      cpu_count: 16,
      gpus: [
        { index: 0, name: 'RTX 4090', label: 'GPU 0 · RTX 4090' },
        { index: 1, name: 'RTX 4090', label: 'GPU 1 · RTX 4090' },
      ],
      has_gpu: true,
      cpu_max: 4,
      slot_max: 6,
    }
    const prev = {
      id: 9,
      name: '混合原目标',
      target: [95, null],
      tests: [WAKE_TESTS[1]],
      slots: ['CPU', 'CPU', 'GPU 0', 'GPU 0', 'GPU 0', 'GPU 1'],
      n: 6,
    }
    const wrapper = mountDialog({ project: wakeProject({ resource_options: resource }), previousGoal: prev })
    expect((wrapper.find('[data-testid="target-concurrency"]').element as HTMLInputElement).value).toBe('2')
    expect((wrapper.find('[data-testid="gpu-use-0"]').element as HTMLInputElement).checked).toBe(true)
    expect((wrapper.find('[data-testid="gpu-limit-0"]').element as HTMLInputElement).value).toBe('3')
    expect((wrapper.find('[data-testid="gpu-use-1"]').element as HTMLInputElement).checked).toBe(true)
    expect((wrapper.find('[data-testid="gpu-limit-1"]').element as HTMLInputElement).value).toBe('1')
    expect(wrapper.find('[data-testid="target-total"]').text()).toContain('合计 6 个槽位')

    await submitForm(wrapper)
    const [path, payload] = vi.mocked(api.post).mock.calls[0]
    expect(path).toBe('/goals/9/revise')
    expect(payload.slots).toEqual(['CPU', 'CPU', 'GPU 0', 'GPU 0', 'GPU 0', 'GPU 1'])
    expect(payload.concurrency).toBeUndefined()
  })
  it('ssh CPU 并发超过 cpu_max 时报错；未探测到 GPU 时仅显示 CPU 并发', async () => {
    const resource: ResourceOptions = {
      mode: 'ssh',
      env_id: 4,
      env_name: '无 GPU 机器',
      max_parallel: 1,
      probed: true,
      cpu_count: 8,
      gpus: [],
      has_gpu: false,
      cpu_max: 6,
      slot_max: 6,
    }
    const wrapper = mountDialog({ project: wakeProject({ resource_options: resource }) })
    expect(wrapper.find('[data-testid="resource-mode"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="gpu-use-0"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="target-resource-note"]').text()).toContain('未探测到 GPU')
    expect(wrapper.find('[data-testid="target-concurrency"]').attributes('max')).toBe('6')
    expect(wrapper.find('[data-testid="target-concurrency"]').attributes('min')).toBe('1')
    await wrapper.find('[data-testid="target-name"]').setValue('CPU 目标')
    await wrapper.find('[data-testid="req-value-0"]').setValue('95')
    await wrapper.find('[data-testid="target-concurrency"]').setValue('8')
    await submitForm(wrapper)
    expect(wrapper.find('[data-testid="target-error"]').text()).toBe('并发数不能超过运行环境上限 6')
    expect(api.post).not.toHaveBeenCalled()

    await wrapper.find('[data-testid="target-concurrency"]').setValue('3')
    await submitForm(wrapper)
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(vi.mocked(api.post).mock.calls[0][1].slots).toEqual(['CPU', 'CPU', 'CPU'])
    expect(vi.mocked(api.post).mock.calls[0][1].concurrency).toBeUndefined()
  })
  it('ssh 未探测时隐藏 GPU 选项并提示先测试连接', async () => {
    const resource: ResourceOptions = {
      mode: 'ssh',
      env_id: 5,
      env_name: '未探测机器',
      max_parallel: null,
      probed: false,
      cpu_count: null,
      gpus: [],
      has_gpu: false,
      cpu_max: 2,
      slot_max: 2,
    }
    const wrapper = mountDialog({ project: wakeProject({ resource_options: resource }) })
    expect(wrapper.find('[data-testid="target-env-info"]').text()).toContain('尚未探测')
    expect(wrapper.find('[data-testid="target-resource-note"]').text()).toContain('请在运行环境页测试连接')
    expect(wrapper.find('[data-testid="resource-mode"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="gpu-use-0"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="target-concurrency"]').attributes('max')).toBe('2')
  })

  it('修订目标回填整体要求、按测试集要求与 GPU 槽位', async () => {
    const resource: ResourceOptions = {
      mode: 'ssh',
      env_id: 3,
      env_name: 'A100 训练机',
      max_parallel: 2,
      probed: true,
      cpu_count: 16,
      gpus: [
        { index: 0, name: 'RTX 4090', label: 'GPU 0 · RTX 4090' },
        { index: 1, name: 'RTX 4090', label: 'GPU 1 · RTX 4090' },
      ],
      has_gpu: true,
      cpu_max: 4,
      slot_max: 4,
    }
    const prev = {
      id: 7,
      name: '原目标',
      target: [95, null],
      tests: [WAKE_TESTS[1]],
      slots: ['GPU 0', 'GPU 0'],
      n: 2,
      conditions: [
        { id: 'c1', metric: 'wake_rate', metric_label: '唤醒率', scope: 'single', tests: ['唤醒测试集A'], op: 'ge', value: 95, unit: '%' },
      ],
    }
    const wrapper = mountDialog({ project: wakeProject({ resource_options: resource }), previousGoal: prev })
    expect((wrapper.find('[data-testid="target-name"]').element as HTMLInputElement).value).toBe('原目标 · 修订')
    expect(wrapper.find('[data-testid="req-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="req-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="req-2"]').exists()).toBe(false)
    expect((wrapper.find('[data-testid="req-type-0"]').element as HTMLSelectElement).value).toBe('overall:0')
    expect((wrapper.find('[data-testid="req-value-0"]').element as HTMLInputElement).value).toBe('95')
    expect((wrapper.find('[data-testid="req-type-1"]').element as HTMLSelectElement).value).toBe('wake_rate|single')
    expect((wrapper.find('[data-testid="req-test-1"]').element as HTMLSelectElement).value).toBe('唤醒测试集A')
    expect(wrapper.find('[data-testid="req-preview-1"]').text()).toBe('唤醒测试集A 唤醒率 ≥ 95%')
    expect(wrapper.find('[data-testid="resource-mode"]').exists()).toBe(false)
    expect((wrapper.find('[data-testid="target-concurrency"]').element as HTMLInputElement).value).toBe('0')
    expect((wrapper.find('[data-testid="gpu-use-0"]').element as HTMLInputElement).checked).toBe(true)
    expect((wrapper.find('[data-testid="gpu-limit-0"]').element as HTMLInputElement).value).toBe('2')
    expect((wrapper.find('[data-testid="gpu-use-1"]').element as HTMLInputElement).checked).toBe(false)

    await submitForm(wrapper)
    const [path, payload] = vi.mocked(api.post).mock.calls[0]
    expect(path).toBe('/goals/7/revise')
    expect(payload.target).toEqual([95, null])
    expect(payload.conditions).toEqual([{ metric: 'wake_rate', scope: 'single', tests: ['唤醒测试集A'], op: 'ge', value: 95 }])
    expect(payload.tests.map((t: TestItem) => t[0])).toEqual(['唤醒测试集A'])
    expect(payload.slots).toEqual(['GPU 0', 'GPU 0'])
  })

  it('修订目标只有条件没有 target 时不添加默认整体行，条件测试集自动并入 payload.tests', async () => {
    const prev = {
      id: 8,
      name: '仅条件目标',
      target: [null, null],
      tests: [],
      slots: null,
      n: 2,
      conditions: [
        { id: 'c1', metric: 'wake_rate', metric_label: '唤醒率', scope: 'avg', tests: ['唤醒测试集A', '唤醒测试集B'], op: 'ge', value: 93, unit: '%' },
      ],
    }
    const wrapper = mountDialog({ project: wakeProject(), previousGoal: prev })
    expect(wrapper.find('[data-testid="req-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="req-1"]').exists()).toBe(false)
    expect((wrapper.find('[data-testid="req-type-0"]').element as HTMLSelectElement).value).toBe('wake_rate|avg')
    expect(wrapper.find('[data-testid="req-preview-0"]').text()).toBe('唤醒测试集A、唤醒测试集B 平均唤醒率 ≥ 93%')
    expect(wrapper.find('[data-testid="target-test-0"]').exists()).toBe(false)

    await submitForm(wrapper)
    expect(api.post).toHaveBeenCalledTimes(1)
    const [path, payload] = vi.mocked(api.post).mock.calls[0]
    expect(path).toBe('/goals/8/revise')
    expect(payload.target).toEqual([null, null])
    expect(payload.conditions).toEqual([
      { metric: 'wake_rate', scope: 'avg', tests: ['唤醒测试集A', '唤醒测试集B'], op: 'ge', value: 93 },
    ])
    expect(payload.tests.map((t: TestItem) => t[0])).toEqual(['唤醒测试集A', '唤醒测试集B'])
  })

  it('执行方式：默认平台托管，可切换执行者 Agent 监督，修订时回填', async () => {
    const wrapper = mountDialog({ project: wakeProject() })
    await wrapper.find('[data-testid="target-name"]').setValue('监督目标')
    await wrapper.find('[data-testid="req-value-0"]').setValue('95')
    const select = wrapper.find('[data-testid="target-execution-mode"]')
    expect((select.element as HTMLSelectElement).value).toBe('platform')
    await submitForm(wrapper)
    expect(vi.mocked(api.post).mock.calls[0][1].execution_mode).toBe('platform')

    vi.mocked(api.post).mockClear()
    const wrapper2 = mountDialog({ project: wakeProject() })
    await wrapper2.find('[data-testid="target-name"]').setValue('监督目标')
    await wrapper2.find('[data-testid="req-value-0"]').setValue('95')
    await wrapper2.find('[data-testid="target-execution-mode"]').setValue('executor')
    // 下拉框旁有「对比图」触发按钮，打开后当前所选执行者监督卡片高亮
    const guideBtn = wrapper2.find('[data-testid="target-execution-mode-guide"]')
    expect(guideBtn.exists()).toBe(true)
    await guideBtn.trigger('click')
    await flushPromises()
    await nextTick()
    const guide = document.body.querySelector('[data-testid="execution-mode-guide"]') as HTMLElement
    expect(guide).toBeTruthy()
    expect(
      (guide.querySelector('[data-testid="execution-mode-card-executor"]') as HTMLElement).classList.contains('active'),
    ).toBe(true)
    ;(guide.querySelector('[data-testid="execution-mode-guide-close"]') as HTMLElement).click()
    await nextTick()
    await submitForm(wrapper2)
    expect(vi.mocked(api.post).mock.calls[0][1].execution_mode).toBe('executor')

    vi.mocked(api.post).mockClear()
    const prev = {
      id: 15,
      name: '旧监督目标',
      target: [null, null],
      tests: [WAKE_TESTS[1], WAKE_TESTS[2]],
      slots: null,
      n: 2,
      execution_mode: 'executor',
      conditions: [
        { id: 'c1', metric: 'wake_rate', metric_label: '唤醒率', scope: 'avg', tests: ['唤醒测试集A', '唤醒测试集B'], op: 'ge', value: 93, unit: '%' },
      ],
    }
    const wrapper3 = mountDialog({ project: wakeProject(), previousGoal: prev })
    expect((wrapper3.find('[data-testid="target-execution-mode"]').element as HTMLSelectElement).value).toBe('executor')
    await submitForm(wrapper3)
    expect(vi.mocked(api.post).mock.calls[0][1].execution_mode).toBe('executor')
  })

  it('执行方式独立成卡片，与计算资源卡片分开；新建目标默认使用项目全部独立测试集', async () => {
    const wrapper = mountDialog({ project: wakeProject() })
    const resources = wrapper.find('[data-testid="target-resources"]')
    const execCard = wrapper.find('[data-testid="target-execution-mode-card"]')
    expect(resources.exists()).toBe(true)
    expect(execCard.exists()).toBe(true)
    expect(execCard.text()).toContain('执行方式')
    // 执行方式下拉框只在独立卡片中，不在计算资源卡片里
    expect(execCard.find('[data-testid="target-execution-mode"]').exists()).toBe(true)
    expect(resources.find('[data-testid="target-execution-mode"]').exists()).toBe(false)
    expect(resources.text()).not.toContain('执行方式')
    expect(resources.find('[data-testid="target-concurrency"]').exists()).toBe(true)
    expect(resources.find('[data-testid="target-repeats"]').exists()).toBe(true)

    // 计算资源卡片在「独立测试集勾选区」移除后紧跟在目标要求之后
    const html = wrapper.html()
    expect(html.indexOf('target-requirements')).toBeLessThan(html.indexOf('target-resources'))
    expect(html.indexOf('target-resources')).toBeLessThan(html.indexOf('target-execution-mode-card'))

    await wrapper.find('[data-testid="target-name"]').setValue('默认测试集目标')
    await wrapper.find('[data-testid="req-value-0"]').setValue('95')
    await submitForm(wrapper)
    const payload = vi.mocked(api.post).mock.calls[0][1]
    expect(payload.tests.map((t: TestItem) => t[0])).toEqual(['基准测试集', '唤醒测试集A', '唤醒测试集B', '误唤醒测试集X'])
  })

  it('修订目标沿用原目标测试集，不因移除独立测试集勾选区而被放回全部测试集', async () => {
    const prev = {
      id: 16,
      name: '单测试集旧目标',
      target: [null, null],
      tests: [WAKE_TESTS[1]],
      slots: null,
      n: 2,
      conditions: [
        { id: 'c1', metric: 'wake_rate', metric_label: '唤醒率', scope: 'avg', tests: ['唤醒测试集A'], op: 'ge', value: 93, unit: '%' },
      ],
    }
    const wrapper = mountDialog({ project: wakeProject(), previousGoal: prev })
    await submitForm(wrapper)
    expect(vi.mocked(api.post).mock.calls[0][0]).toBe('/goals/16/revise')
    const payload = vi.mocked(api.post).mock.calls[0][1]
    expect(payload.tests.map((t: TestItem) => t[0])).toEqual(['唤醒测试集A'])
  })

  it('关闭目标弹窗时执行方式对比图也随弹窗卸载从 body 移除', async () => {
    const wrapper = mountDialog({ project: wakeProject() })
    await wrapper.find('[data-testid="target-execution-mode"]').setValue('executor')
    await wrapper.find('[data-testid="target-execution-mode-guide"]').trigger('click')
    await flushPromises()
    await nextTick()
    expect(document.body.querySelector('[data-testid="execution-mode-guide"]')).not.toBeNull()

    // 通过 el-dialog 的 update:modelValue(false) 关闭弹窗
    await wrapper.setProps({ modelValue: false })
    await flushPromises()
    await nextTick()
    expect(document.body.querySelector('[data-testid="execution-mode-guide"]')).toBeNull()
    wrapper.unmount()
  })
})

describe('TargetDialog Esc 关闭', () => {
  beforeEach(() => {
    vi.mocked(api.post).mockReset()
  })

  it('el-dialog 收到 Escape 后触发 update:modelValue(false)，未保存的目标不会被提交', async () => {
    const wrapper = mountDialog({ project: wakeProject() })
    const dialog = wrapper.find('.el-dialog')
    expect(dialog.exists()).toBe(true)
    // 先改动表单形成“未保存”状态
    await wrapper.find('[data-testid="target-name"]').setValue('Esc 中断的草稿目标')
    await dialog.trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([false])
    expect(api.post).not.toHaveBeenCalled()
  })
})
