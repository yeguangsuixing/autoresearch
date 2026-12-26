// 编辑目标弹窗：只展示创建目标时设定的指标（可再添加未设置的），按测试集条件只改阈值。
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
}))

import { api } from '../src/api/client'
import GoalEditDialog from '../src/components/GoalEditDialog.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () => (props.modelValue ? h('div', { class: 'el-dialog' }, [h('h3', props.title || ''), slots.default ? slots.default() : null]) : null)
  },
})

const DEFS = [
  { key: 'primary', name: '清晰度', label: '清晰度', unit: '', direction: 'ge', decimals: 3, format: 'number' },
  { key: 'secondary', name: '噪声', label: '噪声', unit: 'dB', direction: 'ge', decimals: 3, format: 'number' },
  { key: 'latency', name: '耗时', label: '耗时 ms', unit: 'ms', direction: 'le', decimals: 2, format: 'ms' },
]

function goal(overrides: Record<string, any> = {}): any {
  return {
    id: 9,
    name: '双指标目标',
    metric_names: ['清晰度', '噪声', '耗时 ms'],
    metric_defs: DEFS,
    target: [0.9, 20, null],
    project_metric_keys: [0, 1, 2],
    goal_metric_keys: [0, 1, 2],
    conditions: [],
    tests: [['基准测试集', '/data/test']],
    ...overrides,
  }
}

function mountDialog(g: any) {
  return mount(GoalEditDialog, {
    props: { modelValue: true, goal: g },
    global: { stubs: { teleport: true, 'el-dialog': ElDialogStub } },
  })
}

describe('GoalEditDialog 指标行', () => {
  beforeEach(() => {
    vi.mocked(api.patch).mockReset()
  })

  it('只展示有设定值的指标，未设定的可添加', async () => {
    const w = mountDialog(goal())
    expect(w.findAll('.edit-metric-name').map((n) => n.text())).toEqual(['清晰度', '噪声'])
    expect((w.find('[data-testid="goal-edit-target-0"]').element as HTMLInputElement).value).toBe('0.9')
    expect((w.find('[data-testid="goal-edit-target-1"]').element as HTMLInputElement).value).toBe('20')
    expect(w.find('[data-testid="goal-edit-target-2"]').exists()).toBe(false)

    // 添加未设定的指标后出现该行
    const addBtn = w.find('[data-testid="goal-edit-add-metric-btn"]')
    expect(addBtn.exists()).toBe(true)
    await w.find('[data-testid="goal-edit-add-metric"]').setValue('2')
    await addBtn.trigger('click')
    expect(w.find('[data-testid="goal-edit-target-2"]').exists()).toBe(true)
    expect(w.findAll('.edit-metric-name').map((n) => n.text())).toEqual(['清晰度', '噪声', '耗时 ms'])
  })

  it('项目未启用的指标不展示，也不可添加', () => {
    const w = mountDialog(goal({ goal_metric_keys: [0, 1], project_metric_keys: [0, 1] }))
    expect(w.findAll('.edit-metric-name').map((n) => n.text())).toEqual(['清晰度', '噪声'])
    expect(w.find('[data-testid="goal-edit-target-2"]').exists()).toBe(false)
    expect(w.find('[data-testid="goal-edit-add-metric"]').exists()).toBe(false)
  })

  it('保存时提交与项目指标等长的目标值数组，未设置指标保持 null', async () => {
    vi.mocked(api.patch).mockResolvedValue({ ...goal(), target: [0.9, 15, null], name: '改名目标' })
    const w = mountDialog(goal())
    await w.find('[data-testid="goal-edit-name"]').setValue('改名目标')
    await w.find('[data-testid="goal-edit-target-1"]').setValue('15')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledWith('/goals/9', { name: '改名目标', target: [0.9, 15, null] })
  })

  it('按测试集条件只改阈值，提交时保留原指标/范围/测试集', async () => {
    const cond = { id: 'c1', metric: 'wake_rate', scope: 'single', tests: ['唤醒测试集A'], op: 'ge', value: 95, unit: '%' }
    const wakeGoal = goal({
      metric_names: ['唤醒率 %', '误唤醒次数'],
      metric_defs: [
        { key: 'wake_rate', name: '唤醒率', label: '唤醒率 %', unit: '%', direction: 'ge', decimals: 2, format: 'percent', test_metric: 'wake_rate', test_kind: 'wake' },
        { key: 'false_wake_count', name: '误唤醒次数', label: '误唤醒次数', unit: '次', direction: 'le', decimals: 0, format: 'integer', test_metric: 'false_wake_count', test_kind: 'false_wake' },
      ],
      target: [null, null],
      project_metric_keys: [0, 1],
      goal_metric_keys: [0, 1],
      conditions: [cond],
      tests: [['唤醒测试集A', '/data/test_wake', '', 'wake']],
    })
    vi.mocked(api.patch).mockResolvedValue({ ...wakeGoal, conditions: [{ ...cond, value: 97 }] })
    const w = mountDialog(wakeGoal)
    // 无整体目标值且有测试集条件：不展示整体指标行，只展示条件
    expect(w.find('[data-testid="goal-edit-target-0"]').exists()).toBe(false)
    expect(w.find('[data-testid="goal-edit-cond-0"]').exists()).toBe(true)
    await w.find('[data-testid="goal-edit-cond-value-0"]').setValue('97')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledWith('/goals/9', {
      name: '双指标目标',
      target: [null, null],
      conditions: [{ metric: 'wake_rate', scope: 'single', tests: ['唤醒测试集A'], op: 'ge', value: 97 }],
    })
  })
})
