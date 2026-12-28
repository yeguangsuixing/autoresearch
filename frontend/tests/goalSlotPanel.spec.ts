import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

import { ElMessage } from 'element-plus/es/components/message/index'
import GoalSlotPanel from '../src/components/GoalSlotPanel.vue'

function render(
  overrides: Record<string, unknown> = {},
  props: { canAdjust?: boolean; busy?: boolean; slotOptions?: unknown[] } = {},
  attach = false,
) {
  return mount(GoalSlotPanel, {
    attachTo: attach ? document.body : undefined,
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

const MIXED_OPTIONS = [
  { device: 'CPU', index: null, name: 'CPU', label: 'CPU', slots: 2, kind: 'cpu' },
  { device: 'GPU 0', index: 0, name: 'RTX 4090', label: 'GPU 0 · RTX 4090', slots: 1, kind: 'gpu' },
  { device: 'GPU 1', index: 1, name: 'RTX 4090', label: 'GPU 1 · RTX 4090', slots: 0, kind: 'gpu' },
]

/** 打开加号设备下拉并返回菜单元素（Element Plus 弹层挂在 body 上） */
async function openSlotMenu(wrapper: ReturnType<typeof render>) {
  await wrapper.find('[data-testid="concurrency-plus"]').trigger('click')
  await flushPromises()
  await nextTick()
  const menu = document.querySelector('[data-testid="concurrency-gpu-menu"]')
  expect(menu).toBeTruthy()
  return menu as HTMLElement
}

async function pickSlot(testid: string) {
  const el = document.querySelector(`[data-testid="${testid}"]`) as HTMLElement
  expect(el).toBeTruthy()
  el.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  document.body.innerHTML = ''
})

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

  it('GPU 目标（slots 非空）标签为「槽位」，n<=1 时减号可点击但提示至少保留 1 个槽位', async () => {
    const wrapper = render({ n: 1, slots: ['GPU 0'] })
    expect(wrapper.find('[data-testid="concurrency-label"]').text()).toBe('槽位')
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(minus.attributes('disabled')).toBeUndefined()
    expect(minus.attributes('aria-disabled')).toBe('true')
    expect(minus.classes()).toContain('is-disabled')
    expect(minus.attributes('aria-label')).toBe('至少保留 1 个槽位')
    expect(plus.attributes('aria-label')).toBe('增加槽位（优先使用未占用 GPU）')
    expect(plus.attributes('disabled')).toBeUndefined()
    await minus.trigger('click')
    expect(wrapper.emitted('adjust')).toBeUndefined()
    expect(ElMessage.warning).toHaveBeenCalledWith('无法减少槽位：至少保留 1 个槽位')
    await plus.trigger('click')
    expect(wrapper.emitted('adjust')?.[0]).toEqual([1])
  })

  it('纯 CPU 目标 n<=1 时减号可点击，点击弹出至少保留 1 个槽位的 toast 且不 emit adjust', async () => {
    const wrapper = render({ n: 1, slots: null })
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    expect(minus.attributes('disabled')).toBeUndefined()
    expect(minus.attributes('aria-disabled')).toBe('true')
    expect(minus.attributes('title')).toBe('至少保留 1 个槽位')
    await minus.trigger('click')
    expect(wrapper.emitted('adjust')).toBeUndefined()
    expect(ElMessage.warning).toHaveBeenCalledWith('无法减少并发：至少保留 1 个槽位')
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
  it('混合槽位（CPU + GPU）菜单同时包含 CPU 与 GPU 项，显示当前槽数，选择后 emit adjust(1, device)', async () => {
    const wrapper = render(
      { n: 3, slots: ['CPU', 'CPU', 'GPU 0'] },
      { slotOptions: MIXED_OPTIONS },
      true,
    )
    expect(wrapper.find('[data-testid="concurrency-label"]').text()).toBe('槽位')
    expect(wrapper.findAll('.slot-card')[0]!.text()).toContain('槽 1 · CPU')
    expect(wrapper.findAll('.slot-card')[2]!.text()).toContain('槽 3 · GPU 0')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(plus.attributes('aria-label')).toBe('增加槽位（选择 GPU / CPU）')

    await openSlotMenu(wrapper)
    const items = Array.from(document.querySelectorAll('[data-testid^="add-slot-"]'))
    expect(items.map((el) => el.getAttribute('data-testid'))).toEqual(['add-slot-CPU', 'add-slot-0', 'add-slot-1'])
    const cpuItem = document.querySelector('[data-testid="add-slot-CPU"]') as HTMLElement
    expect(cpuItem.textContent).toContain('CPU')
    expect(cpuItem.textContent).toContain('当前 2 槽')
    const gpu0 = document.querySelector('[data-testid="add-slot-0"]') as HTMLElement
    expect(gpu0.textContent).toContain('GPU 0 · RTX 4090')
    expect(gpu0.textContent).toContain('当前 1 槽')
    const gpu1 = document.querySelector('[data-testid="add-slot-1"]') as HTMLElement
    expect(gpu1.textContent).toContain('当前 0 槽')

    await pickSlot('add-slot-CPU')
    expect(wrapper.emitted('adjust')?.[0]).toEqual([1, 'CPU'])

    await openSlotMenu(wrapper)
    await pickSlot('add-slot-1')
    expect(wrapper.emitted('adjust')?.[1]).toEqual([1, 'GPU 1'])
    wrapper.unmount()
  })

  it('纯 CPU 目标且 slotOptions 含 CPU 时同样走下拉，选中 CPU 后 emit adjust(1, "CPU")', async () => {
    const wrapper = render(
      { n: 2, slots: null },
      { slotOptions: MIXED_OPTIONS },
      true,
    )
    expect(wrapper.find('[data-testid="concurrency-label"]').text()).toBe('并发')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(plus.attributes('aria-label')).toBe('增加并发（选择 GPU / CPU）')

    await openSlotMenu(wrapper)
    const ids = Array.from(document.querySelectorAll('[data-testid^="add-slot-"]')).map((el) =>
      el.getAttribute('data-testid'),
    )
    expect(ids).toEqual(['add-slot-CPU', 'add-slot-0', 'add-slot-1'])
    const cpuItem = document.querySelector('[data-testid="add-slot-CPU"]') as HTMLElement
    expect(cpuItem.textContent).toContain('CPU')
    expect(cpuItem.textContent).toContain('当前 2 槽')

    await pickSlot('add-slot-CPU')
    expect(wrapper.emitted('adjust')?.[0]).toEqual([1, 'CPU'])
    wrapper.unmount()
  })

  it('纯 CPU 目标且 slotOptions 只有 CPU 时，下拉文案为「增加并发（选择 CPU）」', async () => {
    const wrapper = render(
      { n: 2, slots: null },
      { slotOptions: [{ device: 'CPU', index: null, name: 'CPU', label: 'CPU', slots: 2, kind: 'cpu' }] },
      true,
    )
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(plus.attributes('aria-label')).toBe('增加并发（选择 CPU）')
    await openSlotMenu(wrapper)
    const ids = Array.from(document.querySelectorAll('[data-testid^="add-slot-"]')).map((el) =>
      el.getAttribute('data-testid'),
    )
    expect(ids).toEqual(['add-slot-CPU'])
    await pickSlot('add-slot-CPU')
    expect(wrapper.emitted('adjust')?.[0]).toEqual([1, 'CPU'])
    wrapper.unmount()
  })

  it('slotOptions 为空数组时加号不弹菜单，直接 emit adjust(1)', async () => {
    const wrapper = render({ n: 2, slots: ['GPU 0'] }, { slotOptions: [] })
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(plus.attributes('aria-label')).toBe('增加槽位（优先使用未占用 GPU）')
    await plus.trigger('click')
    expect(wrapper.emitted('adjust')?.[0]).toEqual([1])
    expect(wrapper.find('[data-testid="concurrency-gpu-menu"]').exists()).toBe(false)
  })

  it('有 slotOptions 且 n<=1 时减号可点击但被弱化；busy 时下拉加号禁用', async () => {
    const wrapper = render(
      { n: 1, slots: ['CPU'] },
      { slotOptions: MIXED_OPTIONS },
    )
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    expect(minus.attributes('disabled')).toBeUndefined()
    expect(minus.attributes('aria-disabled')).toBe('true')
    await minus.trigger('click')
    expect(wrapper.emitted('adjust')).toBeUndefined()
    expect(ElMessage.warning).toHaveBeenCalledWith('无法减少并发：至少保留 1 个槽位')
    await wrapper.setProps({ busy: true })
    expect(wrapper.find('[data-testid="concurrency-plus"]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-testid="concurrency-plus"]').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('adjust')).toBeUndefined()
  })

  it('多 GPU 目标按槽位组映射运行中实验并支持修改每实验 GPU 数', async () => {
    const wrapper = render({
      n: 4,
      slots: ['GPU 0', 'GPU 1', 'GPU 2', 'GPU 3'],
      gpus_per_experiment: 2,
      effective_concurrency: 2,
      live: [{ id: 9, serial: 3, slot: 1, slot_indices: [1, 2], devices: ['GPU 0', 'GPU 1'], device: 'GPU 0', stage: '训练中', progress: 30 }],
    })
    expect(wrapper.text()).toContain('每实验 2 GPU')
    expect(wrapper.text()).toContain('可并发 2 组')
    const cards = wrapper.findAll('.slot-card')
    expect(cards).toHaveLength(4)
    expect(cards[0].text()).toContain('EXP-3')
    expect(cards[1].text()).toContain('EXP-3')
    expect(cards[1].text()).toContain('GPU 1')
    expect(cards[2].text()).toContain('空闲')
    expect(wrapper.find('[data-testid="goal-gpus-per-experiment"]').attributes('disabled')).toBeDefined()

    const editable = render({ n: 4, slots: ['GPU 0', 'GPU 1', 'GPU 2', 'GPU 3'], gpus_per_experiment: 1, effective_concurrency: 4, live: [] })
    const sel = editable.find('[data-testid="goal-gpus-per-experiment"]')
    expect(sel.exists()).toBe(true)
    await sel.setValue('2')
    expect(editable.emitted('change-gpus')?.[0]).toEqual([2])
  })


  it('有冻结槽位但末尾槽位未冻结时减号可用，加号始终可用', async () => {
    const wrapper = render({ n: 3, slots: ['GPU 0', 'GPU 1', 'GPU 0'], held: [1, 2] })
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(minus.attributes('disabled')).toBeUndefined()
    expect(plus.attributes('disabled')).toBeUndefined()
    await minus.trigger('click')
    expect(wrapper.emitted('adjust')?.[0]).toEqual([-1])
    await plus.trigger('click')
    expect(wrapper.emitted('adjust')?.[1]).toEqual([1])
  })

  it('末尾槽位被冻结时减号仍可用并发出 adjust(-1)，加号仍可用', async () => {
    const wrapper = render({ n: 3, slots: ['GPU 0', 'GPU 1', 'GPU 0'], held: [3] })
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(minus.attributes('disabled')).toBeUndefined()
    expect(minus.attributes('aria-disabled')).toBeUndefined()
    expect(minus.classes()).not.toContain('is-disabled')
    expect(minus.attributes('title')).toBe('减少槽位（移除编号最大的未冻结槽位，运行中会被拒绝）')
    expect(minus.attributes('aria-label')).toBe('减少槽位（移除编号最大的未冻结槽位，运行中会被拒绝）')
    expect(plus.attributes('disabled')).toBeUndefined()
    await minus.trigger('click')
    expect(wrapper.emitted('adjust')?.[0]).toEqual([-1])
    await plus.trigger('click')
    expect(wrapper.emitted('adjust')?.[1]).toEqual([1])
  })

  it('所有槽位均被冻结时减号可点击但弱化，点击弹出 toast 且不 emit adjust，加号仍可用', async () => {
    const wrapper = render({ n: 2, slots: ['GPU 0', 'GPU 1'], held: [1, 2] })
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    const plus = wrapper.find('[data-testid="concurrency-plus"]')
    expect(minus.attributes('disabled')).toBeUndefined()
    expect(minus.attributes('aria-disabled')).toBe('true')
    expect(minus.classes()).toContain('is-disabled')
    expect(minus.attributes('title')).toBe('所有槽位均已冻结，请先解冻后再减少')
    expect(minus.attributes('aria-label')).toBe('所有槽位均已冻结，请先解冻后再减少')
    expect(plus.attributes('disabled')).toBeUndefined()
    await minus.trigger('click')
    expect(wrapper.emitted('adjust')).toBeUndefined()
    expect(ElMessage.warning).toHaveBeenCalledWith('无法减少槽位：所有槽位均已冻结，请先解冻后再减少')
    await plus.trigger('click')
    expect(wrapper.emitted('adjust')?.[0]).toEqual([1])
  })

  it('每实验多 GPU 时槽位数不能减到低于每实验 GPU 数，点击减号弹出 toast', async () => {
    const wrapper = render({
      n: 2,
      slots: ['GPU 0', 'GPU 1'],
      gpus_per_experiment: 2,
      effective_concurrency: 1,
      held: [],
    })
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    expect(minus.attributes('disabled')).toBeUndefined()
    expect(minus.attributes('aria-disabled')).toBe('true')
    expect(minus.attributes('title')).toBe('至少保留 2 个槽位')
    await minus.trigger('click')
    expect(wrapper.emitted('adjust')).toBeUndefined()
    expect(ElMessage.warning).toHaveBeenCalledWith('无法减少槽位：至少保留 2 个槽位')
    expect(wrapper.find('[data-testid="concurrency-plus"]').attributes('disabled')).toBeUndefined()
  })

  it('busy 时减号原生禁用，点击不弹 toast 也不 emit adjust', async () => {
    const wrapper = render({ n: 3, slots: null }, { busy: true })
    const minus = wrapper.find('[data-testid="concurrency-minus"]')
    expect(minus.attributes('disabled')).toBeDefined()
    await minus.trigger('click')
    expect(wrapper.emitted('adjust')).toBeUndefined()
    expect(ElMessage.warning).not.toHaveBeenCalled()
  })

  it('历史目标（已终止等）显示步进器与历史提示，但隐藏每实验 GPU 数 / 执行方式 / 冻结解冻按钮', () => {
    const wrapper = render(
      {
        state: '已终止',
        n: 2,
        slots: ['GPU 0', 'GPU 1'],
        gpus_per_experiment: 1,
        effective_concurrency: 2,
        held: [2],
      },
      { canAdjust: true },
    )
    expect(wrapper.find('[data-testid="slot-stepper"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="concurrency-plus"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="slot-history-hint"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-gpus-per-experiment"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-execution-mode"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="freeze-slot-1"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="unfreeze-slot-2"]').exists()).toBe(false)
    expect(wrapper.find('.warning').exists()).toBe(false)
  })

  it('执行者监督模式：显示监督标记并可切换执行方式（抛出 change-execution-mode）', async () => {
    const wrapper = render({ execution_mode: 'executor' }, { canAdjust: true })
    expect(wrapper.text()).toContain('执行者 Agent 监督')
    const select = wrapper.find('[data-testid="goal-execution-mode"]')
    expect((select.element as HTMLSelectElement).value).toBe('executor')
    await select.setValue('platform')
    expect(wrapper.emitted('change-execution-mode')?.[0]).toEqual(['platform'])
    // 未变化不改动
    const platform = render({ execution_mode: 'platform' }, { canAdjust: true })
    expect(platform.text()).not.toContain('执行者 Agent 监督')
    await platform.find('[data-testid="goal-execution-mode"]').setValue('platform')
    expect(platform.emitted('change-execution-mode')).toBeUndefined()
    // 下拉框旁有「对比图」触发按钮，可打开两种执行方式的时序图对比
    const guideBtn = wrapper.find('[data-testid="goal-execution-mode-guide"]')
    expect(guideBtn.exists()).toBe(true)
    await guideBtn.trigger('click')
    await flushPromises()
    await nextTick()
    const guide = document.body.querySelector('[data-testid="execution-mode-guide"]') as HTMLElement
    expect(guide).toBeTruthy()
    expect(guide.querySelector('[data-testid="execution-mode-card-platform"]')).toBeTruthy()
    expect(guide.querySelector('[data-testid="execution-mode-card-executor"]')).toBeTruthy()
    ;(guide.querySelector('[data-testid="execution-mode-guide-close"]') as HTMLElement).click()
    await nextTick()
    expect(document.body.querySelector('[data-testid="execution-mode-guide"]')).toBeNull()
  })
})
