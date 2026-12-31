import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it } from 'vitest'
import { nextTick } from 'vue'
import GoalStateFlowDialog from '../src/components/GoalStateFlowDialog.vue'

const mounted: Array<{ unmount: () => void }> = []

function mountDialog(currentState = '研究中') {
  const wrapper = mount(GoalStateFlowDialog, { props: { currentState } })
  mounted.push(wrapper)
  return wrapper
}

async function openDialog(wrapper: any) {
  await wrapper.get('[data-testid="goal-state-trigger"]').trigger('click')
  await nextTick()
  return document.body.querySelector('[data-testid="goal-state-flow-dialog"]') as HTMLElement
}

afterEach(() => {
  while (mounted.length) mounted.pop()!.unmount()
})

describe('GoalStateFlowDialog 目标状态转换图', () => {
  it('状态胶囊是可点击按钮，点击后弹出状态转换图弹窗，包含全部状态节点与转换箭头', async () => {
    const wrapper = mountDialog('研究中')
    const trigger = wrapper.get('[data-testid="goal-state-trigger"]')
    expect(trigger.text()).toContain('研究中')
    expect(trigger.attributes('aria-haspopup')).toBe('dialog')
    expect(document.body.querySelector('[data-testid="goal-state-flow-dialog"]')).toBeNull()

    const dialog = await openDialog(wrapper)
    expect(dialog).not.toBeNull()
    expect(dialog.textContent).toContain('目标状态转换图')
    // 8 个状态节点全部在图中
    for (const s of ['待开始', '研究中', '已暂停', '干预中', '达标收尾', '已达成', '已终止', '已修订']) {
      expect(dialog.querySelector(`[data-testid="gsf-node-${s}"]`)).not.toBeNull()
    }
    // 主流程箭头：待开始→研究中、研究中→达标收尾、达标收尾→已达成
    expect(dialog.querySelector('[data-testid="gsf-edge-待开始-研究中"]')).not.toBeNull()
    expect(dialog.querySelector('[data-testid="gsf-edge-研究中-达标收尾"]')).not.toBeNull()
    expect(dialog.querySelector('[data-testid="gsf-edge-达标收尾-已达成"]')).not.toBeNull()
    // 持续优化提示
    expect(dialog.textContent).toContain('目标持续优化')
  })

  it('高亮当前状态并列出从当前状态可执行的转换', async () => {
    const wrapper = mountDialog('研究中')
    const dialog = await openDialog(wrapper)
    const node = dialog.querySelector('[data-testid="gsf-node-研究中"]') as HTMLElement
    expect(node.classList.contains('is-current')).toBe(true)
    expect(node.textContent).toContain('当前')
    expect((dialog.querySelector('[data-testid="gsf-node-待开始"]') as HTMLElement).classList.contains('is-current')).toBe(false)

    const outgoing = dialog.querySelector('[data-testid="gsf-outgoing"]') as HTMLElement
    expect(outgoing.textContent).toContain('从「研究中」出发可执行')
    expect(outgoing.textContent).toContain('暂停')
    expect(outgoing.textContent).toContain('干预中')
    expect(outgoing.textContent).toContain('已终止')
    expect(outgoing.textContent).toContain('达标收尾')
  })

  it('终态（已达成 / 已终止 / 已修订）高亮对应节点且无后续转换', async () => {
    for (const state of ['已达成', '已终止', '已修订']) {
      const wrapper = mountDialog(state)
      const dialog = await openDialog(wrapper)
      const node = dialog.querySelector(`[data-testid="gsf-node-${state}"]`) as HTMLElement
      expect(node.classList.contains('is-current')).toBe(true)
      expect(dialog.querySelector('[data-testid="gsf-outgoing-empty"]')).not.toBeNull()
      wrapper.unmount()
      mounted.pop()
    }
  })

  it('过渡态（暂停中 / 恢复中 / 终止中）作为过渡态展示并映射到基础状态', async () => {
    const wrapper = mountDialog('暂停中')
    const dialog = await openDialog(wrapper)
    expect(dialog.textContent).toContain('过渡态')
    expect(dialog.textContent).toContain('转入「研究中」')
    const node = dialog.querySelector('[data-testid="gsf-node-研究中"]') as HTMLElement
    expect(node.classList.contains('is-current')).toBe(true)
  })

  it('可通过关闭按钮、点击遮罩和 Esc 关闭', async () => {
    const wrapper = mountDialog('待开始')
    await openDialog(wrapper)
    ;(document.body.querySelector('[data-testid="goal-state-flow-close"]') as HTMLElement).click()
    await flushPromises()
    await nextTick()
    expect(document.body.querySelector('[data-testid="goal-state-flow-dialog"]')).toBeNull()

    await openDialog(wrapper)
    const backdrop = document.body.querySelector('[data-testid="goal-state-flow-dialog"]') as HTMLElement
    backdrop.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await nextTick()
    expect(document.body.querySelector('[data-testid="goal-state-flow-dialog"]')).toBeNull()

    await openDialog(wrapper)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await nextTick()
    expect(document.body.querySelector('[data-testid="goal-state-flow-dialog"]')).toBeNull()
  })
})
