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

  it('冻结槽位提供单个「解冻」按钮，点击后抛出 unfreeze', async () => {
    const wrapper = render({ held: [2] })
    const frozen = wrapper.findAll('.slot-card')[1]!
    expect(frozen.classes()).toContain('frozen')
    expect(frozen.find('.frozen-badge').text()).toBe('人工冻结')
    expect(wrapper.findAll('button')).toHaveLength(3)
    const btn = frozen.find('button')
    expect(btn.text()).toBe('解冻')
    await btn.trigger('click')
    expect(wrapper.emitted('unfreeze')?.[0]).toEqual([2])
    await wrapper.setProps({ unfreezingSlot: 2 })
    expect(btn.attributes('disabled')).toBeDefined()

    const freezeBtn = wrapper.findAll('.slot-card')[0]!.find('button')
    expect(freezeBtn.text()).toBe('冻结')
    await freezeBtn.trigger('click')
    expect(wrapper.emitted('freeze')?.[0]).toEqual([1])
    await wrapper.setProps({ freezingSlot: 1 })
    expect(freezeBtn.attributes('disabled')).toBeDefined()
  })

  it('空闲槽位不渲染进度条', () => {
    const wrapper = render()
    expect(wrapper.findAll('.slot-card')).toHaveLength(3)
    expect(wrapper.findAll('progress')).toHaveLength(0)
    expect(wrapper.text()).toContain('空闲')
  })
})
