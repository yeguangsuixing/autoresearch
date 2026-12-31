import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())
vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

import { ElMessage } from 'element-plus/es/components/message/index'
import { api, getDirectorReviewSettings, listDirectorReviews, saveDirectorReviewSettings, triggerDirectorReview } from '../src/api/client'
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

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () => (props.modelValue ? h('div', { class: 'el-dialog' }, [h('h3', props.title || ''), slots.default?.()]) : null)
  },
})

function mountPanel(props: Record<string, any> = {}) {
  return mount(DirectorChatPanel, {
    props: { projectId: 7, goalId: 4, ...props },
    global: { stubs: { teleport: true, 'el-dialog': ElDialogStub } },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] })
  vi.mocked(api.get).mockResolvedValue(history())
  vi.mocked(listDirectorReviews).mockResolvedValue({ reviews: [] } as any)
  vi.mocked(triggerDirectorReview).mockResolvedValue({ started: true } as any)
  vi.mocked(getDirectorReviewSettings).mockResolvedValue({ interval_minutes: 60 } as any)
  vi.mocked(saveDirectorReviewSettings).mockImplementation(((pid: number, minutes: number) => Promise.resolve({ ok: true, interval_minutes: minutes })) as any)
  vi.mocked(api.post).mockResolvedValue({ running: false, already: false, elapsed_seconds: 0, error: '', finished: true } as any)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('DirectorChatPanel 定时复盘设置 + 模型训练专家生成战略按钮', () => {
  it('页面只展示当前复盘间隔与编辑按钮；点击弹窗内输入 0 提示不开启复盘，保存调用 PUT 并关闭弹窗', async () => {
    const wrapper = mountPanel()
    await flushPromises()

    expect(getDirectorReviewSettings).toHaveBeenCalledWith(7)
    // 页面只做展示，不再放输入框与保存按钮
    expect(wrapper.find('[data-testid="director-review-interval-value"]').text()).toBe('60 分钟')
    expect(wrapper.find('[data-testid="director-review-interval-input"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="director-review-interval-save"]').exists()).toBe(false)

    await wrapper.find('[data-testid="director-review-interval-edit"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="director-review-interval-dialog"]')
    expect(dialog.exists()).toBe(true)
    const input = dialog.find('[data-testid="director-review-interval-input"]')
    expect((input.element as HTMLInputElement).value).toBe('60')
    expect(input.element.getAttribute('placeholder')).toBe('每 N 分钟')
    expect(wrapper.find('[data-testid="director-review-interval-off"]').exists()).toBe(false)

    await input.setValue('0')
    expect(wrapper.find('[data-testid="director-review-interval-off"]').text()).toContain('0 表示不开启复盘')
    await dialog.find('[data-testid="director-review-interval-save"]').trigger('click')
    await flushPromises()
    expect(saveDirectorReviewSettings).toHaveBeenCalledWith(7, 0)
    expect(ElMessage.success).toHaveBeenCalledWith('定时复盘设置已保存')
    expect(wrapper.find('[data-testid="director-review-interval-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="director-review-interval-value"]').text()).toBe('0 分钟')

    await wrapper.find('[data-testid="director-review-interval-edit"]').trigger('click')
    await flushPromises()
    const dialog2 = wrapper.find('[data-testid="director-review-interval-dialog"]')
    await dialog2.find('[data-testid="director-review-interval-input"]').setValue('30')
    await dialog2.find('[data-testid="director-review-interval-save"]').trigger('click')
    await flushPromises()
    expect(saveDirectorReviewSettings).toHaveBeenLastCalledWith(7, 30)
    expect(wrapper.find('[data-testid="director-review-interval-value"]').text()).toBe('30 分钟')
    wrapper.unmount()
  })

  it('保存失败显示错误且弹窗保持打开；负数不合法时禁用保存', async () => {
    vi.mocked(saveDirectorReviewSettings).mockRejectedValueOnce(new Error('间隔需要在 0-10080 分钟之间'))
    const wrapper = mountPanel()
    await flushPromises()
    await wrapper.find('[data-testid="director-review-interval-edit"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="director-review-interval-dialog"]')
    await dialog.find('[data-testid="director-review-interval-input"]').setValue('15')
    await dialog.find('[data-testid="director-review-interval-save"]').trigger('click')
    await flushPromises()
    expect(dialog.find('[data-testid="director-review-interval-error"]').text()).toContain('间隔需要在 0-10080 分钟之间')
    expect(wrapper.find('[data-testid="director-review-interval-dialog"]').exists()).toBe(true)

    await dialog.find('[data-testid="director-review-interval-input"]').setValue('-5')
    expect(dialog.find('[data-testid="director-review-interval-save"]').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('取消编辑不调用保存接口', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    await wrapper.find('[data-testid="director-review-interval-edit"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.find('[data-testid="director-review-interval-dialog"]')
    await dialog.find('[data-testid="director-review-interval-input"]').setValue('5')
    await dialog.find('[data-testid="director-review-interval-cancel"]').trigger('click')
    await flushPromises()
    expect(saveDirectorReviewSettings).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="director-review-interval-value"]').text()).toBe('60 分钟')
    wrapper.unmount()
  })

  it('「模型训练专家生成战略」按钮紧跟复盘按钮右侧；点击 POST strategy/generate 并 emit strategy-generated', async () => {
    const wrapper = mountPanel()
    await flushPromises()

    const head = wrapper.find('.director-head')
    const buttons = head.findAll('button')
    const reviewIdx = buttons.findIndex((b) => b.attributes('data-testid') === 'director-review-btn')
    const strategyBtn = head.find('[data-testid="btn-research-strategy"]')
    expect(strategyBtn.exists()).toBe(true)
    expect(strategyBtn.text()).toBe('模型训练专家生成战略')
    expect(buttons[reviewIdx + 1].attributes('data-testid')).toBe('btn-research-strategy')

    await strategyBtn.trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/projects/7/strategy/generate', { goal_id: 4 })
    expect(wrapper.emitted('strategy-generated')?.[0]).toEqual([4])
    expect(wrapper.find('[data-testid="director-strategy-status"]').text()).toContain('战略已生成')
    wrapper.unmount()
  })

  it('strategy/generate 返回 running 时按钮显示生成中并轮询状态直到完成', async () => {
    vi.mocked(api.post).mockResolvedValueOnce({ running: true, already: false, elapsed_seconds: 0, error: '', finished: false } as any)
    let statusCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/projects/7/director/messages?goal_id=4') return Promise.resolve(history())
      if (url === '/projects/7/strategy/status?goal_id=4') {
        statusCalls += 1
        return Promise.resolve({ running: statusCalls === 1, already: false, elapsed_seconds: statusCalls, error: '', finished: statusCalls > 1 } as any)
      }
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = mountPanel()
    await flushPromises()
    const btn = wrapper.find('[data-testid="btn-research-strategy"]')
    await btn.trigger('click')
    await flushPromises()
    expect(btn.text()).toBe('生成中…')
    expect(btn.attributes('disabled')).toBeDefined()

    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    expect(statusCalls).toBe(1)
    expect(btn.text()).toBe('生成中…')

    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    expect(statusCalls).toBe(2)
    expect(btn.text()).toBe('模型训练专家生成战略')
    expect(wrapper.emitted('strategy-generated')?.[0]).toEqual([4])
    wrapper.unmount()
  })

  it('无 goalId 时禁用且提示先在目标详情页查看目标；无 goalId 不影响复盘按钮', async () => {
    const wrapper = mountPanel({ goalId: undefined })
    await flushPromises()
    const btn = wrapper.find('[data-testid="btn-research-strategy"]')
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.attributes('title')).toBe('请先在目标详情页查看一个目标后再生成战略')
    expect(wrapper.find('[data-testid="director-review-btn"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })
})