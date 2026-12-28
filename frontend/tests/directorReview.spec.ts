import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

import { api, listDirectorReviews, triggerDirectorReview } from '../src/api/client'
import DirectorChatPanel from '../src/components/DirectorChatPanel.vue'

function history(overrides: Record<string, any> = {}): any {
  return {
    messages: [{ id: 1, role: 'user', content: '最近为什么停滞？', tools: [], created_at: '2026-12-23 10:00:00' }],
    generating: false,
    available_tools: [],
    system_prompt: '',
    agent_ready: true,
    can_send: true,
    ...overrides,
  }
}

function review(overrides: Record<string, any> = {}): any {
  return {
    id: 11,
    project_id: 7,
    goal_id: 4,
    trigger: 'manual',
    status: 'done',
    window_minutes: 120,
    summary: '协调者近期重复尝试相同学习率，实验无提升。',
    details: {
      summary: '协调者近期重复尝试相同学习率，实验无提升。',
      findings: [
        { title: '重复实验', evidence: '最近 3 次实验配置完全相同', severity: 'high' },
        { title: '假设未更新', evidence: '假设列表 2 天未变化', severity: 'low' },
      ],
      suggestions: [
        {
          priority: 1,
          title: '调整学习率搜索范围',
          action: '将学习率下调一个数量级后重跑',
          rationale: '当前配置连续无提升',
          expected_effect: '可能带来 1-2 个点提升',
        },
      ],
      coordinator_message: '请关注重复实验问题，优先调整学习率。',
    },
    coordinator_message: '请关注重复实验问题，优先调整学习率。',
    sent: true,
    notice_id: 3,
    model: 'gpt-test',
    error: '',
    created_at: '2026-12-28 08:00:00',
    finished_at: '2026-12-28 08:01:00',
    ...overrides,
  }
}

function mountPanel(extra: Record<string, any> = {}) {
  return mount(DirectorChatPanel, {
    props: { projectId: 7, goalId: 4, ...extra },
    global: { stubs: { teleport: true } },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] })
  vi.mocked(api.get).mockResolvedValue(history())
  vi.mocked(listDirectorReviews).mockResolvedValue({ reviews: [] } as any)
  vi.mocked(triggerDirectorReview).mockResolvedValue({ started: true } as any)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('DirectorChatPanel 模型训练专家复盘', () => {
  it('挂载时加载最近复盘记录并渲染 summary / findings / suggestions / 已发送消息，且不轮询', async () => {
    vi.mocked(listDirectorReviews).mockResolvedValue({ reviews: [review()] } as any)
    const wrapper = mountPanel()
    await flushPromises()

    expect(listDirectorReviews).toHaveBeenCalledTimes(1)
    expect(listDirectorReviews).toHaveBeenCalledWith(7, { goalId: 4, limit: 5 })
    expect(wrapper.find('[data-testid="director-review-panel"]').exists()).toBe(true)
    const status = wrapper.find('[data-testid="director-review-status"]')
    expect(status.text()).toContain('手动复盘')
    expect(status.text()).toContain('已完成')
    expect(status.text()).toContain('2026-12-28 08:00:00')
    expect(wrapper.find('[data-testid="director-review-summary"]').text()).toContain('协调者近期重复尝试相同学习率')
    const findings = wrapper.find('[data-testid="director-review-findings"]')
    expect(findings.text()).toContain('重复实验')
    expect(findings.text()).toContain('最近 3 次实验配置完全相同')
    expect(findings.text()).toContain('高')
    expect(findings.text()).toContain('低')
    const suggestions = wrapper.find('[data-testid="director-review-suggestions"]')
    expect(suggestions.text()).toContain('调整学习率搜索范围')
    expect(suggestions.text()).toContain('将学习率下调一个数量级后重跑')
    expect(suggestions.text()).toContain('当前配置连续无提升')
    expect(suggestions.text()).toContain('可能带来 1-2 个点提升')
    expect(wrapper.find('[data-testid="director-review-message"]').text()).toContain('请关注重复实验问题，优先调整学习率。')
    expect(wrapper.find('[data-testid="director-review-message"]').text()).toContain('已发送给协调者')

    // 已完成记录不轮询
    vi.advanceTimersByTime(10000)
    await flushPromises()
    expect(listDirectorReviews).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('点击复盘按钮携带当前 goal_id；运行中禁用并轮询，结束后展示结果并停止轮询', async () => {
    const running = review({ id: 21, status: 'running', summary: '', details: {}, coordinator_message: '', sent: false, finished_at: null })
    const done = review({ id: 21, summary: '复盘完成摘要', status: 'done' })
    vi.mocked(triggerDirectorReview).mockResolvedValue({ started: true, review: running } as any)
    let pollCount = 0
    vi.mocked(listDirectorReviews).mockImplementation((() => {
      pollCount += 1
      if (pollCount === 1) return Promise.resolve({ reviews: [] })
      if (pollCount === 2) return Promise.resolve({ reviews: [running] })
      return Promise.resolve({ reviews: [done] })
    }) as any)

    const wrapper = mountPanel()
    await flushPromises()
    expect(listDirectorReviews).toHaveBeenCalledTimes(1)

    const btn = wrapper.find('[data-testid="director-review-btn"]')
    expect(btn.text()).toBe('复盘')
    await btn.trigger('click')
    await flushPromises()

    expect(triggerDirectorReview).toHaveBeenCalledWith(7, { goal_id: 4 })
    expect(btn.text()).toBe('复盘中…')
    expect(btn.attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="director-review-running"]').exists()).toBe(true)
    // 启动后立即轮询一次
    expect(listDirectorReviews).toHaveBeenCalledTimes(2)

    // 第二次轮询（间隔 2500ms）返回 done
    await vi.advanceTimersByTimeAsync(2500)
    await flushPromises()
    expect(listDirectorReviews).toHaveBeenCalledTimes(3)
    expect(wrapper.find('[data-testid="director-review-summary"]').text()).toContain('复盘完成摘要')
    expect(wrapper.find('[data-testid="director-review-suggestions"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="director-review-message"]').text()).toContain('请关注重复实验问题')
    expect(btn.text()).toBe('复盘')
    expect(btn.attributes('disabled')).toBeUndefined()

    // 结束后停止轮询
    await vi.advanceTimersByTimeAsync(10000)
    await flushPromises()
    expect(listDirectorReviews).toHaveBeenCalledTimes(3)
    wrapper.unmount()
  })

  it('sent=false 时显示未向协调者发送消息', async () => {
    vi.mocked(listDirectorReviews).mockResolvedValue({
      reviews: [review({ sent: false, coordinator_message: '', details: {}, notice_id: null })],
    } as any)
    const wrapper = mountPanel()
    await flushPromises()
    const msg = wrapper.find('[data-testid="director-review-message"]')
    expect(msg.text()).toContain('本次复盘未向协调者发送消息')
    wrapper.unmount()
  })

  it('status=failed 时展示错误信息', async () => {
    vi.mocked(listDirectorReviews).mockResolvedValue({
      reviews: [review({ status: 'failed', summary: '', details: {}, sent: false, coordinator_message: '', error: '模型调用失败：超时' })],
    } as any)
    const wrapper = mountPanel()
    await flushPromises()
    expect(wrapper.find('[data-testid="director-review-status"]').text()).toContain('失败')
    expect(wrapper.find('[data-testid="director-review-failed"]').text()).toContain('模型调用失败：超时')
    wrapper.unmount()
  })

  it('POST 失败时展示中文错误且不进入轮询', async () => {
    vi.mocked(triggerDirectorReview).mockRejectedValue(Object.assign(new Error('未配置模型，无法进行复盘'), { status: 409 }))
    const wrapper = mountPanel()
    await flushPromises()
    expect(listDirectorReviews).toHaveBeenCalledTimes(1)

    await wrapper.find('[data-testid="director-review-btn"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="director-review-error"]').text()).toContain('未配置模型，无法进行复盘')
    expect(wrapper.find('[data-testid="director-review-btn"]').attributes('disabled')).toBeUndefined()
    await vi.advanceTimersByTimeAsync(10000)
    await flushPromises()
    expect(listDirectorReviews).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('目标变化时按新 goal_id 重新加载复盘记录', async () => {
    vi.mocked(listDirectorReviews).mockResolvedValue({ reviews: [review()] } as any)
    const wrapper = mountPanel()
    await flushPromises()
    expect(listDirectorReviews).toHaveBeenLastCalledWith(7, { goalId: 4, limit: 5 })

    await wrapper.setProps({ goalId: 9 })
    await flushPromises()
    expect(listDirectorReviews).toHaveBeenLastCalledWith(7, { goalId: 9, limit: 5 })
    wrapper.unmount()
  })
})
