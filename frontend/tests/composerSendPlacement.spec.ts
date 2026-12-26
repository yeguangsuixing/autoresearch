import { mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  streamGet: vi.fn(),
  streamRequest: vi.fn(),
  steerCoordinatorMessage: vi.fn(),
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
  listCoordinatorSessions: vi.fn(),
  createCoordinatorSession: vi.fn(),
  renameCoordinatorSession: vi.fn(),
  deleteCoordinatorSession: vi.fn(),
  compactCoordinator: vi.fn(),
  getCoordinatorSummary: vi.fn(),
  exportCoordinatorChat: vi.fn(),
  getCoordinatorLlmRequests: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))
vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

import CoordinatorChatPanel from '../src/components/CoordinatorChatPanel.vue'

beforeEach(() => {
  setActivePinia(createPinia())
})

function mountPanel() {
  return mount(CoordinatorChatPanel, {
    props: { goalId: 4, sessionId: 1, projectId: 7, sessionTitle: '与协调者对话', isDefault: true, goalMine: true },
    global: { stubs: { teleport: true, 'el-dialog': true, 'el-dropdown': true, 'el-dropdown-menu': true, 'el-dropdown-item': true, LlmRequestDialog: true } },
  })
}

describe('协调者输入区：发送按钮位于输入框右下角', () => {
  it('发送按钮位于输入框容器内，输入框不再承载底部说明行', async () => {
    const wrapper = mountPanel()
    await Promise.resolve()
    const wrap = wrapper.find('.composer-input-wrap')
    expect(wrap.exists()).toBe(true)
    expect(wrap.find('[data-testid="goal-chat-input"]').exists()).toBe(true)
    expect(wrap.find('[data-testid="goal-chat-send"]').exists()).toBe(true)
    expect(wrap.find('.composer-actions').exists()).toBe(true)
    // 底部说明文字改为占位符内提示，不再占据输入框外的整行
    expect(wrapper.find('.composer-foot').exists()).toBe(false)
    expect(wrapper.find('[data-testid="goal-chat-input"]').attributes('placeholder')).toContain('每轮都会读取目标最新状态')
    wrapper.unmount()
  })
})
