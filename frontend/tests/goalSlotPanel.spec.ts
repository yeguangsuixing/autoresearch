import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import GoalSlotPanel from '../src/components/GoalSlotPanel.vue'

function render(overrides: Record<string, unknown> = {}) {
  return mount(GoalSlotPanel, {
    props: {
      goal: {
        n: 3,
        slots: ['CPU', 'GPU', 'CPU'],
        held: [],
        live: [],
        ...overrides,
      } as any,
    },
  })
}

describe('GoalSlotPanel', () => {
  it('为每个槽位渲染一张卡片，运行中的实验显示进度', () => {
    const wrapper = render({
      live: [{ id: 7, serial: 12, slot: 2, device: 'GPU', stage: '训练', progress: 42 }],
    })
    expect(wrapper.findAll('.slot-card')).toHaveLength(3)
    expect(wrapper.text()).toContain('EXP-12')
    expect(wrapper.find('progress').attributes('value')).toBe('42')
  })

  it('冻结槽位有克制的提示，且卡片不带操作按钮', () => {
    const wrapper = render({ held: [2] })
    const frozen = wrapper.findAll('.slot-card')[1]!
    expect(frozen.classes()).toContain('frozen')
    expect(frozen.find('.frozen-badge').text()).toBe('人工冻结')
    expect(wrapper.findAll('button')).toHaveLength(0)
  })

  it('空闲槽位不渲染进度条', () => {
    const wrapper = render()
    expect(wrapper.findAll('.slot-card')).toHaveLength(3)
    expect(wrapper.findAll('progress')).toHaveLength(0)
    expect(wrapper.text()).toContain('空闲')
  })
})
