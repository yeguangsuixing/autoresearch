import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

const pushMock = vi.fn()
vi.mock('vue-router', () => ({
  useRoute: () => ({ path: '/quality', params: {}, meta: {} }),
  useRouter: () => ({ push: pushMock }),
}))

import { api } from '../src/api/client'
import QualityView from '../src/views/QualityView.vue'

const OVERVIEW = {
  window_hours: 24,
  generated_at: '2026-12-26 12:00:00',
  metrics: [
    { key: 'turn_error_rate', label: '对话轮次失败率', value: 5.5, unit: '%', numerator: 1, denominator: 18, basis: 'ChatTurn.status=error' },
    { key: 'edit_resend_rate', label: '用户纠偏率（编辑重发）', value: 11.11, unit: '%', numerator: 2, denominator: 18, basis: '质量信号 edit_resend / 对话轮次' },
    { key: 'stop_rate', label: '用户停止率', value: null, unit: '%', numerator: 0, denominator: 0, basis: 'ChatTurn.status=stopped' },
    { key: 'experiment_fail_rate', label: '实验失败率', value: 0, unit: '%', numerator: 0, denominator: 4, basis: 'Experiment.result=失败' },
    { key: 'dispatch_fail_rate', label: '实验派发失败率', value: 25, unit: '%', numerator: 1, denominator: 4, basis: '质量信号 dispatch_failed / 实验派发量' },
  ],
  counts: {
    turns: 18, turn_error: 1, turn_stopped: 0, turn_interrupted: 0, edit_resend: 2,
    quality_events: 3, experiments: 4, experiments_done: 4, experiments_failed: 0,
    experiments_interrupted: 0, experiments_best: 1, llm_requests: 25, llm_errors: 0,
  },
  llm_avg_ms: 1200,
  turn_kinds: [{ kind: 'coordinator', total: 18, errors: 1 }],
  event_kinds: [
    { key: 'edit_resend', label: '编辑重发（用户纠偏）', count: 2 },
    { key: 'stop', label: '用户停止', count: 1 },
  ],
  trend: Array.from({ length: 24 }, (_, i) => ({
    start: `2026-12-26 ${String(i).padStart(2, '0')}:00:00`,
    turn_error: i === 5 ? 1 : 0,
    edit_resend: i === 7 ? 2 : 0,
  })),
  top_issues: [
    { goal_id: 3, goal_name: '唤醒率目标', turn_errors: 1, edit_resend: 2, experiment_failed: 0 },
  ],
  recent_events: [
    { id: 9, kind: 'edit_resend', kind_label: '编辑重发（用户纠偏）', user_id: 1, goal_id: 3, project_id: 2, target_type: 'coordinator_message', target_id: 5, detail: { surface: 'coordinator' }, created_at: '2026-12-26 11:30:00' },
  ],
}

beforeEach(() => {
  vi.mocked(api.get).mockReset()
  pushMock.mockReset()
})

describe('QualityView', () => {
  it('renders metrics, counts, trend, top issues and events', async () => {
    vi.mocked(api.get).mockResolvedValue(OVERVIEW)
    const wrapper = mount(QualityView)
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/quality/overview?hours=24')
    expect(wrapper.find('[data-testid="quality-metric-turn_error_rate"]').text()).toContain('5.5')
    expect(wrapper.find('[data-testid="quality-metric-edit_resend_rate"]').text()).toContain('11.11')
    expect(wrapper.find('[data-testid="quality-metric-stop_rate"]').text()).toContain('—')
    expect(wrapper.find('[data-testid="quality-count-turns"]').text()).toBe('18')
    expect(wrapper.find('[data-testid="quality-count-edit_resend"]').text()).toBe('2')
    expect(wrapper.find('[data-testid="quality-llm-avg"]').text()).toBe('1.2s')
    expect(wrapper.findAll('.quality-trend-col').length).toBe(24)
    expect(wrapper.find('[data-testid="quality-top-issue-row"]').text()).toContain('唤醒率目标')
    expect(wrapper.find('[data-testid="quality-events-table"]').text()).toContain('编辑重发')
  })

  it('switches window and reloads', async () => {
    vi.mocked(api.get).mockResolvedValue({ ...OVERVIEW, window_hours: 168 })
    const wrapper = mount(QualityView)
    await flushPromises()
    await wrapper.find('[data-testid="quality-window"]').setValue('168')
    await flushPromises()
    expect(api.get).toHaveBeenLastCalledWith('/quality/overview?hours=168')
  })

  it('filters events by kind', async () => {
    vi.mocked(api.get).mockImplementation((path: string) => {
      if (path.startsWith('/quality/events')) {
        return Promise.resolve({ items: [{ ...OVERVIEW.recent_events[0], id: 10, kind: 'stop', kind_label: '用户停止' }] })
      }
      return Promise.resolve(OVERVIEW)
    })
    const wrapper = mount(QualityView)
    await flushPromises()
    await wrapper.find('[data-testid="quality-kind-filter"]').setValue('stop')
    await flushPromises()
    expect(api.get).toHaveBeenLastCalledWith('/quality/events?kind=stop&limit=30')
    expect(wrapper.find('[data-testid="quality-events-table"]').text()).toContain('用户停止')
  })

  it('shows error when request fails', async () => {
    vi.mocked(api.get).mockRejectedValue({ detail: '需要管理员权限' })
    const wrapper = mount(QualityView)
    await flushPromises()
    expect(wrapper.find('[data-testid="quality-error"]').text()).toContain('需要管理员权限')
  })
  it('加载失败显示错误与重试按钮，点击刷新重新请求并渲染数据', async () => {
    // 第一次失败，之后成功
    vi.mocked(api.get)
      .mockRejectedValueOnce({ detail: '服务暂不可用' })
      .mockResolvedValue(OVERVIEW)
    const wrapper = mount(QualityView)
    await flushPromises()

    // 失败态：错误提示 + 无指标卡；刷新按钮可点
    expect(api.get).toHaveBeenCalledTimes(1)
    const errorBox = wrapper.find('[data-testid="quality-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.text()).toContain('服务暂不可用')
    expect(wrapper.find('[data-testid="quality-cards"]').exists()).toBe(false)
    const refresh = wrapper.find('[data-testid="quality-refresh"]')
    expect(refresh.attributes('disabled')).toBeUndefined()

    // 点击刷新：重新请求并渲染数据，错误消失
    await refresh.trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(api.get).toHaveBeenLastCalledWith('/quality/overview?hours=24')
    expect(wrapper.find('[data-testid="quality-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quality-metric-turn_error_rate"]').text()).toContain('5.5')
  })

  it('空数据：无信号/无问题时显示空态文案而不渲染数据行', async () => {
    const emptyOverview = {
      ...OVERVIEW,
      metrics: OVERVIEW.metrics.map((m: any) => ({ ...m, value: null })),
      top_issues: [],
      trend: [],
      event_kinds: [],
      recent_events: [],
      llm_avg_ms: null,
    }
    vi.mocked(api.get).mockResolvedValue(emptyOverview)
    const wrapper = mount(QualityView)
    await flushPromises()

    // 指标值为 null 显示 —，不显示 LLM 平均耗时
    expect(wrapper.find('[data-testid="quality-metric-stop_rate"]').text()).toContain('—')
    expect(wrapper.find('[data-testid="quality-llm-avg"]').exists()).toBe(false)
    // 问题目标空态
    expect(wrapper.find('[data-testid="quality-top-issue-row"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quality-top-issues"]').text()).toContain('窗口内没有问题记录')
    // 最近信号空态
    expect(wrapper.find('[data-testid="quality-events-table"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quality-events-empty"]').text()).toBe('暂无质量信号记录')
    // 趋势空：不渲染任何柱
    expect(wrapper.findAll('.quality-trend-col')).toHaveLength(0)
  })
})
