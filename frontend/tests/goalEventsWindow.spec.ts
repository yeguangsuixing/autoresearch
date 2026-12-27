import { mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

import GoalEventsPanel from '../src/components/GoalEventsPanel.vue'
import { GOAL_EVENTS_WINDOW_INITIAL, GOAL_EVENTS_WINDOW_STEP } from '../src/composables/useGoalEvents'

function makeEvents(n: number, startId = 1): any[] {
  return Array.from({ length: n }, (_, i) => {
    const id = startId + i
    return {
      id,
      created_at: `2026-12-25 10:${String(Math.floor(id / 60) % 60).padStart(2, '0')}:${String(id % 60).padStart(2, '0')}`,
      serial: id % 3 === 0 ? null : id,
      text: `事件 #${id} 普通通知`,
    }
  })
}

function makeGoal(events: any[], overrides: Record<string, any> = {}): any {
  return {
    id: 4,
    mine: false,
    log: [],
    coordinator_events: events,
    ...overrides,
  }
}

function mountPanel(goal: any) {
  return mount(GoalEventsPanel, { props: { goal } })
}

describe('GoalEventsPanel 事件列表窗口化', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('事件不超过窗口上限时全部渲染，不显示「加载更早」', () => {
    const events = makeEvents(5)
    const wrapper = mountPanel(makeGoal(events))
    expect(wrapper.findAll('[data-testid="event-list"] > li').length).toBeGreaterThan(0)
    expect(wrapper.find('[data-testid="goal-events-load-earlier"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('事件 #1 普通通知')
    expect(wrapper.text()).toContain('事件 #5 普通通知')
    wrapper.unmount()
  })

  it('事件超出窗口时默认只渲染最近 100 条，按钮显示剩余条数，点击后向前补齐', async () => {
    const events = makeEvents(250)
    const wrapper = mountPanel(makeGoal(events))
    const list = wrapper.find('[data-testid="event-list"]')
    expect(list.findAll('li').length).toBe(GOAL_EVENTS_WINDOW_INITIAL)
    expect(list.text()).toContain('事件 #250 普通通知')
    expect(list.text()).toContain('事件 #151 普通通知')
    expect(list.text()).not.toContain('事件 #150 普通通知')

    const btn = wrapper.find('[data-testid="goal-events-load-earlier"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toContain(String(GOAL_EVENTS_WINDOW_STEP))
    expect(btn.text()).toContain('150')
    expect(btn.text()).toContain('剩余')
    // 标题里的总数保持不变
    expect(wrapper.find('[data-testid="coordinator-events"]').text()).toContain('250')

    await btn.trigger('click')
    const afterFirst = wrapper.find('[data-testid="event-list"]')
    expect(afterFirst.findAll('li').length).toBe(200)
    expect(afterFirst.text()).toContain('事件 #51 普通通知')
    expect(afterFirst.text()).not.toContain('事件 #50 普通通知')
    expect(wrapper.find('[data-testid="goal-events-load-earlier"]').text()).toContain('50')

    await wrapper.find('[data-testid="goal-events-load-earlier"]').trigger('click')
    expect(wrapper.find('[data-testid="event-list"]').findAll('li').length).toBe(250)
    expect(wrapper.find('[data-testid="goal-events-load-earlier"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('单个分组内事件很多时同样按事件条数裁剪（不是整组渲染）', () => {
    const events = Array.from({ length: 300 }, (_, i) => ({
      id: `${700 + i}:dispatch`,
      created_at: '2026-12-25 10:00:00',
      serial: 12,
      text: `实验事件 #${i + 1}`,
    }))
    const wrapper = mountPanel(makeGoal(events))
    const list = wrapper.find('[data-testid="event-list"]')
    // 外层只有 1 个分组项；组内只渲染窗口内的最近 100 条
    expect(list.findAll(':scope > li').length).toBe(1)
    expect(wrapper.findAll('[data-testid="event-list"] li li').length).toBe(GOAL_EVENTS_WINDOW_INITIAL)
    expect(list.text()).toContain('实验事件 #300')
    expect(list.text()).not.toContain('实验事件 #200 ')
    // 分组头显示的是当前窗口内该实验的条数
    const group = wrapper.find('[data-testid="event-group-12"]')
    expect(group.exists()).toBe(true)
    expect(group.find('summary').text()).toContain(`${GOAL_EVENTS_WINDOW_INITIAL} 条`)
    wrapper.unmount()
  })

  it('同一实验的连续事件折叠成一组，可折叠/展开且不触发全量渲染；重新打开后保留窗口', async () => {
    const events: any[] = []
    for (let i = 1; i <= 60; i++) {
      events.push({ id: `${i}:a`, created_at: '2026-12-25 10:00:00', serial: 9, text: `实验 #9 步骤 ${i}` })
    }
    for (let i = 1; i <= 120; i++) {
      events.push({ id: 1000 + i, created_at: '2026-12-25 10:01:00', serial: 9, text: `实验 #9 后续 ${i}` })
    }
    // 分组：前 60 条 / 后 120 条（中间缺少分隔，serial 相同会被合并成一组）
    const wrapper = mountPanel(makeGoal(events))
    const group = wrapper.find('[data-testid="event-group-9"]')
    expect(group.exists()).toBe(true)
    // 默认渲染最近 100 条（同一组内）
    expect(group.findAll('li').length).toBe(GOAL_EVENTS_WINDOW_INITIAL)
    const details = group.element as HTMLDetailsElement
    expect(details.open).toBe(true)

    // 用户收起分组：折叠状态保留（不再由 :open 强开）；forceAll 只影响已渲染的条目，不放大窗口
    details.open = false
    details.dispatchEvent(new Event('toggle'))
    const afterCollapse = wrapper.find('[data-testid="event-group-9"]')
    expect((afterCollapse.element as HTMLDetailsElement).open).toBe(false)
    // 同一 serial 的分组片段一起联动折叠
    expect(afterCollapse.find('summary').text()).toContain(`${GOAL_EVENTS_WINDOW_INITIAL} 条`)

    // 再次展开：恢复窗口显示
    const details2 = afterCollapse.element as HTMLDetailsElement
    details2.open = true
    details2.dispatchEvent(new Event('toggle'))
    const afterExpand = wrapper.find('[data-testid="event-group-9"]')
    expect((afterExpand.element as HTMLDetailsElement).open).toBe(true)
    expect(afterExpand.findAll('li').length).toBe(GOAL_EVENTS_WINDOW_INITIAL)
    wrapper.unmount()
  })

  it('筛选切换到非「全部」时渲染筛选后的全部事件（不受窗口限制）', async () => {
    const events: any[] = []
    for (let i = 1; i <= 150; i++) {
      if (i === 7) events.push({ id: 9001, created_at: '2026-12-25 09:00:00', serial: null, text: '协调者处理失败：派发退避中' })
      else events.push({ id: i, created_at: '2026-12-25 10:00:00', serial: null, text: `平台通知 ${i}` })
    }
    const wrapper = mountPanel(makeGoal(events))
    expect(wrapper.find('[data-testid="event-list"]').findAll('li').length).toBe(GOAL_EVENTS_WINDOW_INITIAL)
    expect(wrapper.find('[data-testid="goal-events-load-earlier"]').exists()).toBe(true)

    await wrapper.find('[data-testid="event-filter-warn"]').trigger('click')
    const warnItems = wrapper.find('[data-testid="event-list"]').findAll('li')
    expect(warnItems.length).toBe(1)
    expect(warnItems[0].text()).toContain('派发退避中')
    // 筛选状态下没有隐藏条目，不显示「加载更早」
    expect(wrapper.find('[data-testid="goal-events-load-earlier"]').exists()).toBe(false)

    // 切回全部：窗口恢复
    await wrapper.find('[data-testid="event-filter-all"]').trigger('click')
    expect(wrapper.find('[data-testid="event-list"]').findAll('li').length).toBe(GOAL_EVENTS_WINDOW_INITIAL)
    wrapper.unmount()
  })

  it('轮询到来新事件：默认仍停留在最新窗口，已加载的更早历史不被冲掉', async () => {
    const wrapper = mountPanel(makeGoal(makeEvents(250)))
    await wrapper.find('[data-testid="goal-events-load-earlier"]').trigger('click')
    expect(wrapper.find('[data-testid="event-list"]').findAll('li').length).toBe(200)
    let list = wrapper.find('[data-testid="event-list"]')
    expect(list.text()).toContain('事件 #51 普通通知')

    // 轮询刷新：追加 3 条新事件（模拟后端返回的新列表）
    await wrapper.setProps({ goal: makeGoal(makeEvents(253)) })
    list = wrapper.find('[data-testid="event-list"]')
    // 已加载的 200 条（51..250）+ 新增 3 条 = 203 条，已加载的历史不被挤出
    expect(list.findAll('li').length).toBe(203)
    expect(list.text()).toContain('事件 #253 普通通知')
    // 刚才加载到的最早一条仍在
    expect(list.text()).toContain('事件 #51 普通通知')
    expect(wrapper.find('[data-testid="goal-events-load-earlier"]').text()).toContain('剩余 50 条')

    // 未加载更早的默认窗口：新事件到来后仍只渲染最近 100 条
    const wrapper2 = mountPanel(makeGoal(makeEvents(250)))
    await wrapper2.setProps({ goal: makeGoal(makeEvents(252)) })
    const list2 = wrapper2.find('[data-testid="event-list"]')
    expect(list2.findAll('li').length).toBe(GOAL_EVENTS_WINDOW_INITIAL)
    expect(list2.text()).toContain('事件 #252 普通通知')
    expect(list2.text()).not.toContain('事件 #152 普通通知')
    expect(list2.text()).toContain('事件 #153 普通通知')
    wrapper.unmount()
    wrapper2.unmount()
  })

  it('默认窗口未点「加载更早」时，旧头部事件被新事件挤出属于预期（窗口始终是最后 N 条）', async () => {
    const wrapper = mountPanel(makeGoal(makeEvents(150)))
    // 未加载更早：窗口为 51..150
    expect(wrapper.find('[data-testid="event-list"]').findAll('li').length).toBe(100)
    await wrapper.setProps({ goal: makeGoal(makeEvents(151)) })
    const list = wrapper.find('[data-testid="event-list"]')
    expect(list.findAll('li').length).toBe(100)
    expect(list.text()).toContain('事件 #151 普通通知')
    expect(list.text()).not.toContain('事件 #51 普通通知')
    wrapper.unmount()
  })

  it('后端只保留最近 200 条时，新事件挤掉最旧 5 条后已加载历史的锚点仍然保留', async () => {
    const wrapper = mountPanel(makeGoal(makeEvents(200)))
    await wrapper.find('[data-testid="goal-events-load-earlier"]').trigger('click')
    expect(wrapper.find('[data-testid="event-list"]').findAll('li').length).toBe(200)

    // 轮询：新 5 条（201..205）进来，最旧 1..5 被后端裁掉
    await wrapper.setProps({ goal: makeGoal(makeEvents(200, 6)) })
    const list = wrapper.find('[data-testid="event-list"]')
    expect(list.findAll('li').length).toBe(200)
    expect(list.text()).toContain('事件 #205 普通通知')
    expect(list.text()).toContain('事件 #6 普通通知')
    expect(list.text()).not.toContain('事件 #5 普通通知')
    expect(wrapper.find('[data-testid="goal-events-load-earlier"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('reset()（切换目标）后事件窗口回到默认最近 100 条，并回到时间线视图', async () => {
    const wrapper = mountPanel(makeGoal(makeEvents(250)))
    await wrapper.find('[data-testid="goal-events-load-earlier"]').trigger('click')
    expect(wrapper.find('[data-testid="event-list"]').findAll('li').length).toBe(200)
    ;(wrapper.vm as any).reset()
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="event-list"]').findAll('li').length).toBe(GOAL_EVENTS_WINDOW_INITIAL)
    const label = wrapper.find('[data-testid="goal-events-view-timeline"]').attributes('aria-selected')
    expect(label).toBe('true')
    wrapper.unmount()
  })

  it('showView("audit") 等既有交互不受影响', async () => {
    const wrapper = mountPanel(makeGoal(makeEvents(10), { mine: true }))
    ;(wrapper.vm as any).showView('audit')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="goal-events-view-audit"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.find('[data-testid="goal-audit-panel"]').isVisible()).toBe(true)
    ;(wrapper.vm as any).showView('timeline')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="goal-events-view-timeline"]').attributes('aria-selected')).toBe('true')
    wrapper.unmount()
  })
})
