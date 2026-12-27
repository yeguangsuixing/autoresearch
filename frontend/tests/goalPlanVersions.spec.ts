import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', async () =>
  (await import('./helpers/mockApiClient')).apiClientMock(),
)

import { listGoalPlans } from '../src/api/client'
import GoalPlanCard from '../src/components/GoalPlanCard.vue'

function plan(over: Record<string, any> = {}): any {
  return {
    id: 31, goal_id: 4, kind: 'plan', status: 'ok', plan_version: 2,
    provider: 'api.example', base_url: '', model: 'deepseek-chat', latency_ms: 0,
    created_at: '2026-12-25 10:30:00', prompt: '', response: '', error: '',
    result: {
      summary: '先做几何增强，再调学习率',
      ideas: [{ title: '几何增强', change: '加入随机裁剪' }, { title: '学习率衰减', change: '改用余弦退火' }],
      next_steps: ['完成 #3 后复核验证集'],
    },
    ...over,
  }
}

const V1 = plan({
  id: 30, plan_version: 1, created_at: '2026-12-25 09:00:00', model: 'deepseek-chat',
  result: { summary: '第一版计划', ideas: [{ title: '热身阶段', change: '加入 warmup' }], next_steps: ['跑基线'] },
})

beforeEach(() => {
  vi.clearAllMocks()
})

describe('GoalPlanCard 计划版本', () => {
  it('显示最新计划版本号', () => {
    const wrapper = mount(GoalPlanCard, { props: { latestPlan: plan(), goalId: 4 } })
    expect(wrapper.find('[data-testid="goal-plan-version"]').text()).toBe('v2')
    expect(wrapper.find('[data-testid="goal-plan-history-btn"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('无版本号时不显示版本标签与历史按钮', () => {
    const legacy = plan({ plan_version: null })
    const wrapper = mount(GoalPlanCard, { props: { latestPlan: legacy, goalId: 4 } })
    expect(wrapper.find('[data-testid="goal-plan-version"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-plan-history-btn"]').exists()).toBe(true)
    const wrapper2 = mount(GoalPlanCard, { props: { latestPlan: plan() } })
    expect(wrapper2.find('[data-testid="goal-plan-history-btn"]').exists()).toBe(false)
    wrapper.unmount()
    wrapper2.unmount()
  })

  it('展开历史版本并切换到旧版本查看，可回到最新', async () => {
    vi.mocked(listGoalPlans).mockResolvedValue({
      goal_id: 4, owner: true, total: 2, latest_version: 2,
      items: [plan(), V1],
    } as any)
    const wrapper = mount(GoalPlanCard, { props: { latestPlan: plan(), goalId: 4 } })
    await wrapper.find('[data-testid="goal-plan-history-btn"]').trigger('click')
    await flushPromises()

    expect(listGoalPlans).toHaveBeenCalledWith(4, 50)
    expect(wrapper.find('[data-testid="goal-plan-history"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-plan-history-item-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-plan-history-item-2"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-plan-history-btn"]').text()).toBe('收起历史')

    // 切换到 v1：摘要、候选方向与版本标签随之变化，并标记为历史版本
    await wrapper.find('[data-testid="goal-plan-history-item-1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-plan-version"]').text()).toBe('v1')
    expect(wrapper.find('[data-testid="goal-plan-summary"]').text()).toContain('第一版计划')
    expect(wrapper.find('[data-testid="goal-plan-viewing-old"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="goal-plan-idea"]').text()).toContain('热身阶段')

    // 回到最新
    await wrapper.find('[data-testid="goal-plan-back-latest"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-plan-version"]').text()).toBe('v2')
    expect(wrapper.find('[data-testid="goal-plan-summary"]').text()).toContain('先做几何增强')
    expect(wrapper.find('[data-testid="goal-plan-viewing-old"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('加载历史失败时显示错误', async () => {
    vi.mocked(listGoalPlans).mockRejectedValue(new Error('接口失败'))
    const wrapper = mount(GoalPlanCard, { props: { latestPlan: plan(), goalId: 4 } })
    await wrapper.find('[data-testid="goal-plan-history-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-plan-history-error"]').text()).toContain('接口失败')
    wrapper.unmount()
  })

  it('新版本写入后自动回到最新版并重新加载历史', async () => {
    vi.mocked(listGoalPlans).mockResolvedValue({
      goal_id: 4, owner: true, total: 2, latest_version: 2,
      items: [plan(), V1],
    } as any)
    const wrapper = mount(GoalPlanCard, { props: { latestPlan: plan(), goalId: 4 } })
    await wrapper.find('[data-testid="goal-plan-history-btn"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="goal-plan-history-item-1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-plan-version"]').text()).toBe('v1')

    const v3 = plan({ id: 33, plan_version: 3, result: { summary: '第三版计划', ideas: [{ title: 'X', change: 'x' }], next_steps: [] } })
    vi.mocked(listGoalPlans).mockResolvedValue({
      goal_id: 4, owner: true, total: 3, latest_version: 3, items: [v3, plan(), V1],
    } as any)
    await wrapper.setProps({ latestPlan: v3 })
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-plan-version"]').text()).toBe('v3')
    expect(wrapper.find('[data-testid="goal-plan-summary"]').text()).toContain('第三版计划')
    expect(listGoalPlans).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })
})
