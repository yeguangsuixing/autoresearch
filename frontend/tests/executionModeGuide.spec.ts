import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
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
    // 两种模式角色列一致（4 列）：协调者、平台、执行者、远端训练
    expect(dialog.querySelectorAll('.seq-actor').length).toBe(4 + 4)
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

  it('箭头线条起止点落在起止角色列中心（与角色按钮/生命线对齐）', async () => {
    const wrapper = mountGuide('platform')
    const dialog = await openGuide(wrapper)
    await nextTick()
    const cards = dialog.querySelectorAll('.exec-card')
    for (const card of Array.from(cards)) {
      const actors = Array.from(card.querySelectorAll('.seq-actor')) as HTMLElement[]
      const n = actors.length
      // 角色列数与 .seq 的 --cols 一致；每条箭头都在自身 style 上声明 --line-inset，
      // 供线条左右内缩到起止角色列中心（跨 k 列时为 100%/(2k) - (6 - 6/k)px）
      expect((card.querySelector('.seq') as HTMLElement).style.getPropertyValue('--cols')).toBe(String(n))
      const arrows = Array.from(card.querySelectorAll('.seq-arrow')) as HTMLElement[]
      expect(arrows.length).toBeGreaterThan(0)
      for (const arrow of arrows) {
        const label = arrow.querySelector('.seq-arrow-label')!.textContent || ''
        expect(arrow.style.getPropertyValue('--line-inset')).toMatch(/calc\(100% \/ (2|4|6) - [\d.]+px\)/)
        expect(label.length).toBeGreaterThan(0)
      }
      // 按箭头跨列数 k 计算期望内缩：calc(100% / (2k) - (6 - 6/k)px)
      for (const arrow of arrows) {
        const [start, end] = arrow.style.gridColumn.split('/').map((v) => Number(v.trim()))
        const k = end - start
        const expected = `calc(100% / ${2 * k} - ${(6 - 6 / k).toFixed(4)}px)`
        expect(arrow.style.getPropertyValue('--line-inset')).toBe(expected)
      }
    }
    // 生命线位置也按角色列中心计算（gap 4px）
    const lifelines = Array.from(dialog.querySelectorAll('.seq-lifeline')) as HTMLElement[]
    expect(lifelines.length).toBe(4 + 4)
    for (const ll of lifelines) {
      expect(ll.style.left).toMatch(/^calc\(/)
    }
    ;(dialog.querySelector('[data-testid="execution-mode-guide-close"]') as HTMLElement).click()
    await nextTick()
  })

  it('平台托管卡片执行者列正常激活并标注仅准备阶段，执行者模式卡片执行者全程在线', async () => {
    const wrapper = mountGuide('platform')
    const dialog = await openGuide(wrapper)
    const pCard = dialog.querySelector('[data-testid="execution-mode-card-platform"]') as HTMLElement
    const eCard = dialog.querySelector('[data-testid="execution-mode-card-executor"]') as HTMLElement

    // 两张卡片角色列一致且顺序相同
    const pActors = Array.from(pCard.querySelectorAll('.seq-actor')) as HTMLElement[]
    const eActors = Array.from(eCard.querySelectorAll('.seq-actor')) as HTMLElement[]
    expect(pActors.map((a) => a.dataset.actor)).toEqual(['协调者', '平台', '执行者', '远端训练'])
    expect(eActors.map((a) => a.dataset.actor)).toEqual(['协调者', '平台', '执行者', '远端训练'])

    // 平台托管：执行者列正常激活（仅准备阶段，is-prep），生命线正常，无任何未激活/不参与标注
    const pExecutorActor = pActors.find((a) => a.dataset.actor === '执行者')!
    expect(pExecutorActor.classList.contains('is-prep')).toBe(true)
    expect(pExecutorActor.classList.contains('is-inactive')).toBe(false)
    expect(pExecutorActor.classList.contains('is-agent')).toBe(false)
    expect(pExecutorActor.textContent).toContain('执行者')
    expect(pExecutorActor.textContent).toContain('仅准备阶段')
    const prepNote = pCard.querySelector('[data-testid="platform-executor-prep-note"]') as HTMLElement
    expect(prepNote).not.toBeNull()
    expect(prepNote.textContent).toContain('提交训练后会话结束')
    expect(pCard.querySelector('[data-testid="platform-executor-inactive"]')).toBeNull()
    expect(pCard.querySelectorAll('.seq-lifeline.is-inactive').length).toBe(0)
    expect(pCard.querySelectorAll('.seq-lifeline').length).toBe(4)
    // 平台托管时间线包含执行者准备阶段与提交训练动作
    const pLabels = Array.from(pCard.querySelectorAll('.seq-arrow-label')).map((el) => el.textContent || '')
    expect(pLabels.some((t) => t.includes('准备阶段') && t.includes('提交训练'))).toBe(true)
    expect(pLabels.some((t) => t.includes('提交训练') && t.includes('执行者会话结束'))).toBe(true)
    // 不出现「不参与」的错误说法
    expect(pCard.textContent).not.toContain('不参与')
    expect(pCard.textContent).not.toContain('未唤醒')
    expect(pCard.textContent).not.toContain('执行者不介入')
    expect(pCard.textContent).not.toContain('执行者不接管')
    expect(pCard.textContent).toContain('执行者仅负责准备阶段提交训练')
    expect(pCard.textContent).toContain('训练/评估阶段无执行者会话')
    expect(pCard.querySelector('[data-testid="platform-mode-desc"]')!.textContent).toContain('准备阶段')

    // 执行者模式：执行者列激活（紫色，全程在线），无仅准备阶段标注
    const eExecutorActor = eActors.find((a) => a.dataset.actor === '执行者')!
    expect(eExecutorActor.classList.contains('is-agent')).toBe(true)
    expect(eExecutorActor.classList.contains('is-prep')).toBe(false)
    expect(eExecutorActor.classList.contains('is-inactive')).toBe(false)
    expect(eExecutorActor.textContent).not.toContain('仅准备阶段')
    expect(eExecutorActor.textContent).not.toContain('不参与')
    expect(eCard.querySelector('[data-testid="platform-executor-inactive"]')).toBeNull()
    expect(eCard.querySelectorAll('.seq-lifeline.is-inactive').length).toBe(0)
    expect(eCard.textContent).toContain('执行者会话全程保持在线')
    expect(eCard.textContent).toContain('执行者 Agent 接管')

    // 图例不再出现「不参与 / 未激活」文案
    const legend = dialog.querySelector('.exec-legend') as HTMLElement
    expect(legend.textContent).not.toContain('不参与')
    expect(legend.textContent).not.toContain('未激活')
    expect(legend.textContent).toContain('执行者仅准备阶段')
    expect(legend.textContent).toContain('执行者全程在线')

    // 底部选择建议补充核心差异说明
    const advice = dialog.querySelector('[data-testid="execution-mode-guide-advice"]') as HTMLElement
    expect(advice.textContent).toContain('核心差异')
    expect(advice.textContent).toContain('两种模式下执行者都参与准备阶段')
    expect(advice.textContent).toContain('提交训练后会话结束')
    expect(advice.textContent).toContain('全程在线')
    expect(advice.textContent).not.toContain('没有执行者角色参与')
    expect(advice.textContent).not.toContain('执行者不参与')
    ;(dialog.querySelector('[data-testid="execution-mode-guide-close"]') as HTMLElement).click()
    await nextTick()
  })

  it('弹窗尺寸放大：宽度上限 1240px，卡片最小列宽允许 1240 宽下左右并排', async () => {
    const wrapper = mountGuide('platform')
    const dialog = await openGuide(wrapper)
    expect(dialog.querySelector('.exec-guide-modal')).not.toBeNull()
    const source = readFileSync(resolve(process.cwd(), 'src/components/ExecutionModeGuide.vue'), 'utf8')
    expect(source).toContain('width: min(1240px, 100%)')
    expect(source).toContain('minmax(min(100%, 480px), 1fr)')
    ;(dialog.querySelector('[data-testid="execution-mode-guide-close"]') as HTMLElement).click()
    await nextTick()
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

  it('打开后焦点进入弹窗（.exec-guide-modal），关闭后 aria-expanded 同步回 false', async () => {
    const wrapper = mountGuide('platform')
    const trigger = wrapper.get('[data-testid="execution-mode-guide-btn"]')
    expect(trigger.attributes('aria-expanded')).toBe('false')
    await trigger.trigger('click')
    await nextTick()
    await nextTick()
    const modal = document.body.querySelector('.exec-guide-modal') as HTMLElement | null
    expect(modal).not.toBeNull()
    expect(document.activeElement).toBe(modal)
    expect(trigger.attributes('aria-expanded')).toBe('true')

    ;(modal!.querySelector('[data-testid="execution-mode-guide-close"]') as HTMLElement).click()
    await nextTick()
    expect(document.body.querySelector('[data-testid="execution-mode-guide"]')).toBeNull()
    expect(trigger.attributes('aria-expanded')).toBe('false')
  })
})
