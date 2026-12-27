import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it } from 'vitest'
import { nextTick } from 'vue'
import ExecutionModeGuide from '../src/components/ExecutionModeGuide.vue'

const mounted: Array<{ unmount: () => void }> = []

function mountGuide(mode: 'platform' | 'executor' = 'platform') {
  const wrapper = mount(ExecutionModeGuide, { props: { mode } })
  mounted.push(wrapper)
  return wrapper
}

async function openGuide(wrapper: { get: (s: string) => any }) {
  await wrapper.get('[data-testid="execution-mode-guide-btn"]').trigger('click')
  await nextTick()
  return document.body.querySelector('[data-testid="execution-mode-guide"]') as HTMLElement
}

afterEach(() => {
  while (mounted.length) mounted.pop()!.unmount()
})

describe('ExecutionModeGuide 执行方式对比时序图与建议', () => {
  it('下拉框旁展示触发按钮，点击后弹出两张模式的时序图对比', async () => {
    const wrapper = mountGuide('platform')
    expect(wrapper.find('[data-testid="execution-mode-guide-btn"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('对比图与建议')
    expect(document.body.querySelector('[data-testid="execution-mode-guide"]')).toBeNull()

    const dialog = await openGuide(wrapper)
    expect(dialog).not.toBeNull()
    expect(dialog.textContent).toContain('两种执行方式对比')
    expect(dialog.textContent).toContain('平台托管（默认）')
    expect(dialog.textContent).toContain('执行者 Agent 监督')
    expect(dialog.querySelector('[data-testid="execution-mode-card-platform"]')).not.toBeNull()
    expect(dialog.querySelector('[data-testid="execution-mode-card-executor"]')).not.toBeNull()
    // 两个模式都用带箭头的时序图：角色列 + 箭头 + 自身动作
    expect(dialog.querySelectorAll('.seq-actor').length).toBe(3 + 4)
    expect(dialog.querySelectorAll('.seq-arrow').length).toBeGreaterThanOrEqual(8)
    expect(dialog.querySelectorAll('.seq-self').length).toBeGreaterThanOrEqual(3)
    // 既有向右箭头，也有返回（reverse）与虚线箭头
    await nextTick()
    await nextTick()
    expect(dialog.querySelectorAll('.seq-arrow.reverse').length).toBeGreaterThanOrEqual(2)
    expect(dialog.querySelectorAll('.seq-arrow.dashed').length).toBeGreaterThanOrEqual(3)
  })

  it('高亮当前所选模式，并展示两种模式各自适用场景与选择建议', async () => {
    const platformWrapper = mountGuide('platform')
    const platformDialog = await openGuide(platformWrapper)
    const pCard = platformDialog.querySelector('[data-testid="execution-mode-card-platform"]') as HTMLElement
    const eCard = platformDialog.querySelector('[data-testid="execution-mode-card-executor"]') as HTMLElement
    expect(pCard.classList.contains('active')).toBe(true)
    expect(eCard.classList.contains('active')).toBe(false)
    expect(pCard.textContent).toContain('当前选择')
    expect(eCard.textContent).not.toContain('当前选择')
    expect(platformDialog.textContent).toContain('什么时候用')
    expect(platformDialog.textContent).toContain('常规实验')
    const advice = platformDialog.querySelector('[data-testid="execution-mode-guide-advice"]') as HTMLElement
    expect(advice.textContent).toContain('拿不准就先用「平台托管」')
    expect(advice.textContent).toContain('只对之后派发的实验生效')
    ;(platformDialog.querySelector('[data-testid="execution-mode-guide-close"]') as HTMLElement).click()
    await nextTick()
    expect(document.body.querySelector('[data-testid="execution-mode-guide"]')).toBeNull()

    const executorWrapper = mountGuide('executor')
    const executorDialog = await openGuide(executorWrapper)
    const pCard2 = executorDialog.querySelector('[data-testid="execution-mode-card-platform"]') as HTMLElement
    const eCard2 = executorDialog.querySelector('[data-testid="execution-mode-card-executor"]') as HTMLElement
    expect(pCard2.classList.contains('active')).toBe(false)
    expect(eCard2.classList.contains('active')).toBe(true)
    expect(eCard2.textContent).toContain('当前选择')
    expect(executorDialog.textContent).toContain('finish_experiment')
    expect(executorDialog.textContent).toContain('abort_experiment')
    ;(executorDialog.querySelector('[data-testid="execution-mode-guide-close"]') as HTMLElement).click()
    await nextTick()
    expect(document.body.querySelector('[data-testid="execution-mode-guide"]')).toBeNull()
  })

  it('可通过关闭按钮、点击遮罩和 Esc 关闭', async () => {
    const wrapper = mountGuide('platform')
    await openGuide(wrapper)
    const closeBtn = document.body.querySelector('[data-testid="execution-mode-guide-close"]') as HTMLElement
    closeBtn.click()
    await flushPromises()
    await nextTick()
    expect(document.body.querySelector('[data-testid="execution-mode-guide"]')).toBeNull()

    await openGuide(wrapper)
    const backdrop = document.body.querySelector('[data-testid="execution-mode-guide"]') as HTMLElement
    backdrop.click()
    await flushPromises()
    await nextTick()
    expect(document.body.querySelector('[data-testid="execution-mode-guide"]')).toBeNull()

    await openGuide(wrapper)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    await nextTick()
    expect(document.body.querySelector('[data-testid="execution-mode-guide"]')).toBeNull()
  })

  it('支持自定义触发按钮文案与 data-testid', async () => {
    const wrapper = mount(ExecutionModeGuide, {
      props: { mode: 'executor', triggerLabel: '对比图', triggerTestId: 'goal-execution-mode-guide' },
    })
    mounted.push(wrapper)
    const btn = wrapper.get('[data-testid="goal-execution-mode-guide"]')
    expect(btn.text()).toContain('对比图')
    expect(btn.attributes('aria-expanded')).toBe('false')
    await btn.trigger('click')
    await nextTick()
    expect(btn.attributes('aria-expanded')).toBe('true')
    expect(document.body.querySelector('[data-testid="execution-mode-guide"]')).not.toBeNull()
  })
})
