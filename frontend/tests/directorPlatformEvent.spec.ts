import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())
vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

import { api, getDirectorReviewSettings, listDirectorReviews } from '../src/api/client'
import DirectorChatPanel from '../src/components/DirectorChatPanel.vue'

function history(messages: any[]): any {
  return {
    messages,
    generating: false,
    available_tools: [],
    system_prompt: '',
    agent_ready: true,
    can_send: true,
  }
}

function mountPanel() {
  return mount(DirectorChatPanel, {
    props: { projectId: 7, goalId: 4 },
    global: { stubs: { teleport: true } },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  vi.mocked(listDirectorReviews).mockResolvedValue({ reviews: [] } as any)
  vi.mocked(getDirectorReviewSettings).mockResolvedValue({ interval_minutes: 60 } as any)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('DirectorChatPanel 平台复盘事件展示', () => {
  it('平台复盘事件显示为平台事件而非我；用户消息仍显示我且最后一条可编辑', async () => {
    vi.mocked(api.get).mockResolvedValue(
      history([
        { id: 1, role: 'user', content: '【定时复盘事件】目标 #4「x」', is_platform: true, user_id: null, created_at: '2026-12-23 10:00:00' },
        { id: 2, role: 'assistant', content: '已复盘并发送给协调者', tools: [], created_at: '2026-12-23 10:01:00' },
        { id: 3, role: 'user', content: '继续观察', user_id: 11, is_platform: false, created_at: '2026-12-23 10:02:00' },
      ]),
    )
    const wrapper = mountPanel()
    await flushPromises()

    const msgs = wrapper.findAll('[data-testid="director-chat-msg"]')
    const eventMsg = msgs.find((m) => m.text().includes('定时复盘事件'))
    const userMsg = msgs.find((m) => m.text().includes('继续观察'))
    expect(eventMsg).toBeTruthy()
    expect(eventMsg!.find('.who').text()).toContain('平台事件')
    expect(eventMsg!.find('.who').text()).not.toContain('我')
    expect(eventMsg!.classes()).toContain('platform-event')
    expect(eventMsg!.find('[data-testid="director-chat-edit"]').exists()).toBe(false)

    expect(userMsg).toBeTruthy()
    expect(userMsg!.find('.who').text()).toContain('我')
    expect(userMsg!.find('[data-testid="director-chat-edit"]').exists()).toBe(true)
    wrapper.unmount()
  })
})
