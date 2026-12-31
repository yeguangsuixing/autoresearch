// 编辑目标弹窗：不再展示「指标目标值」，只编辑目标名称与按测试集条件的阈值。
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

import { api } from '../src/api/client'
import GoalEditDialog from '../src/components/GoalEditDialog.vue'

import { ElDialogStub } from './helpers/elDialogStub'

const WAKE_DEFS = [
  { key: 'wake_rate', name: '唤醒率', label: '唤醒率 %', unit: '%', direction: 'ge', decimals: 2, format: 'percent', test_metric: 'wake_rate', test_kind: 'wake' },
  { key: 'false_wake_count', name: '误唤醒次数', label: '误唤醒次数', unit: '次', direction: 'le', decimals: 0, format: 'integer', test_metric: 'false_wake_count', test_kind: 'false_wake' },
]

function wakeGoal(overrides: Record<string, any> = {}): any {
  return {
    id: 12,
    name: '唤醒目标',
    metric_names: ['唤醒率 %', '误唤醒次数'],
    metric_defs: WAKE_DEFS,
    target: [null, null],
    goal_metric_keys: [0, 1],
    conditions: [
      { id: 'c1', metric: 'wake_rate', scope: 'avg', tests: ['唤醒集A', '唤醒集B'], op: 'ge', value: 95, unit: '%' },
      { id: 'c2', metric: 'false_wake_count', scope: 'sum', tests: ['误唤醒集X'], op: 'le', value: 5, unit: '次' },
    ],
    tests: [['唤醒集A', '/data/wake_a', '', 'wake'], ['误唤醒集X', '/data/fw_x', '', 'false_wake']],
    ...overrides,
  }
}

function mountDialog(g: any) {
  return mount(GoalEditDialog, {
    props: { modelValue: true, goal: g },
    global: { stubs: { teleport: true, 'el-dialog': ElDialogStub } },
  })
}

describe('GoalEditDialog 按测试集条件', () => {
  beforeEach(() => {
    vi.mocked(api.patch).mockReset()
  })

  it('不展示指标目标值，只展示按测试集条件', () => {
    const w = mountDialog(wakeGoal())
    expect(w.find('[data-testid="goal-edit-targets"]').exists()).toBe(false)
    expect(w.find('[data-testid="goal-edit-target-0"]').exists()).toBe(false)
    expect(w.text()).not.toContain('指标目标值')
    expect(w.find('[data-testid="goal-edit-conditions"]').exists()).toBe(true)
    expect(w.find('[data-testid="goal-edit-cond-0"]').exists()).toBe(true)
    expect(w.find('[data-testid="goal-edit-cond-1"]').exists()).toBe(true)
    expect(w.find('[data-testid="goal-edit-cond-2"]').exists()).toBe(false)
    expect((w.find('[data-testid="goal-edit-cond-value-0"]').element as HTMLInputElement).value).toBe('95')
    expect((w.find('[data-testid="goal-edit-cond-value-1"]').element as HTMLInputElement).value).toBe('5')
  })

  it('保存只提交名称与条件阈值（不提交 target，保留原指标/范围/测试集）', async () => {
    vi.mocked(api.patch).mockResolvedValue({ ...wakeGoal() })
    const w = mountDialog(wakeGoal())
    await w.find('[data-testid="goal-edit-name"]').setValue('唤醒目标改名')
    await w.find('[data-testid="goal-edit-cond-value-0"]').setValue('97')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledWith('/goals/12', {
      name: '唤醒目标改名',
      conditions: [
        { metric: 'wake_rate', scope: 'avg', tests: ['唤醒集A', '唤醒集B'], op: 'ge', value: 97 },
        { metric: 'false_wake_count', scope: 'sum', tests: ['误唤醒集X'], op: 'le', value: 5 },
      ],
    })
  })

  it('条件阈值非法时阻止提交', async () => {
    const w = mountDialog(wakeGoal())
    await w.find('[data-testid="goal-edit-cond-value-1"]').setValue('3.5')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(api.patch).not.toHaveBeenCalled()
    expect(w.find('[data-testid="goal-edit-error"]').text()).toContain('必须为整数')
  })

  it('目标没有测试集条件时给出提示，保存只提交名称', async () => {
    vi.mocked(api.patch).mockResolvedValue({ ...wakeGoal({ conditions: [] }) })
    const w = mountDialog(wakeGoal({ conditions: [] }))
    expect(w.find('[data-testid="goal-edit-conditions-empty"]').exists()).toBe(true)
    await w.find('[data-testid="goal-edit-name"]').setValue('仅改名')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledWith('/goals/12', { name: '仅改名' })
  })
})

describe('GoalEditDialog Esc 关闭', () => {
  it('el-dialog 收到 Escape 后触发 update:modelValue(false)', async () => {
    const w = mountDialog(wakeGoal())
    const dialog = w.find('.el-dialog')
    expect(dialog.exists()).toBe(true)
    await dialog.trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(w.emitted('update:modelValue')?.[0]).toEqual([false])
  })
})
