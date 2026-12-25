import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import GoalSlotPanel from '../src/components/GoalSlotPanel.vue'

function render(
  overrides: Record<string, unknown> = {},
  props: { canAdjust?: boolean; busy?: boolean; slotOptions?: unknown[] } = {},
) {
  return mount(GoalSlotPanel, {
    props: {
      goal: {
        n: 3,
        slots: ['CPU', 'GPU', 'CPU'],
        held: [],
        live: [],
        ...overrides,
      } as any,
      canAdjust: props.canAdjust ?? true,
      ...(props.busy !== undefined ? { busy: props.busy } : {}),
      ...(props.slotOptions !== undefined ? { slotOptions: props.slotOptions as any } : {}),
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
    const wrapper = render({ held: [2] }, { canAdjust: false })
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

  it('canAdjust=false 时不渲染并发/槽位步进器', () => {
    const wrapper = render({ slots: null }, { canAdjust: false })
    expect(wrapper.find('[data-testid="slot-stepper"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="concurrency-label"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="concurrency-minus"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="concurrency-plus"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="concurrency-value"]').exists()).toBe(false)
  })

  it('CPU 目标（slots 为空）标签为「并发」，点击减/加号 emit adjust(±1)', async () => {
    const wrapper = render({ n: 2, slots: null })
    expect(wrapper.find('[data-testid="concurrency-label"]').text()).toBe('并发')
    expect(wrapper.find('[data-testid="concurrency-value"]').text()).toBe('2')
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(minus.attributes('aria-label')).toBe('减少并发')
    expect(plus.attributes('aria-label')).toBe('增加并发')
    expect(minus.attributes('title')).toBe('减少并发')
    expect(plus.attributes('title')).toBe('增加并发')
    await plus.trigger('click')
    expect(wrapper.emitted('adjust')?.[0]).toEqual([1])
    await minus.trigger('click')
    expect(wrapper.emitted('adjust')?.[1]).toEqual([-1])
  })

  it('GPU 目标（slots 非空）标签为「槽位」，n<=1 时减号禁用', async () => {
    const wrapper = render({ n: 1, slots: ['GPU 0'] })
    expect(wrapper.find('[data-testid="concurrency-label"]').text()).toBe('槽位')
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(minus.attributes('disabled')).toBeDefined()
    expect(minus.attributes('aria-label')).toBe('减少槽位（仅移除末尾空闲槽位，运行中会被拒绝）')
    expect(plus.attributes('aria-label')).toBe('增加槽位（优先使用未占用 GPU）')
    expect(plus.attributes('disabled')).toBeUndefined()
    await plus.trigger('click')
    expect(wrapper.emitted('adjust')?.[0]).toEqual([1])
  })

  it('busy 时减号与加号均禁用且不触发 adjust', async () => {
    const wrapper = render({ n: 2, slots: null }, { busy: true })
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(minus.attributes('disabled')).toBeDefined()
    expect(plus.attributes('disabled')).toBeDefined()
    await plus.trigger('click')
    expect(wrapper.emitted('adjust')).toBeUndefined()
  })

  it('GPU 目标带 slotOptions 时，加号文案变为「选择 GPU」', () => {
    const wrapper = render(
      { n: 1, slots: ['GPU 0'] },
      { slotOptions: [{ device: 'GPU 0', index: 0, name: 'RTX 4090', label: 'GPU 0 · RTX 4090', slots: 1 }] },
    )
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(plus.attributes('aria-label')).toBe('增加槽位（选择 GPU）')
    expect(plus.attributes('title')).toBe('增加槽位（选择 GPU）')
  })
})