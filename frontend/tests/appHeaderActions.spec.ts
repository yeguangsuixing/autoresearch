import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  listPendingQuestions: vi.fn(),
  streamGet: vi.fn(),
  streamRequest: vi.fn(),
  connectEvents: vi.fn(() => () => {}),
  getToken: vi.fn(() => ''),
  setToken: vi.fn(),
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

const route = reactive({
  path: '/',
  params: {} as Record<string, string>,
  meta: { title: '全局总览' } as Record<string, any>,
})
const pushMock = vi.fn()

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: pushMock }),
}))

import { api } from '../src/api/client'
import App from '../src/App.vue'
import { useAuthStore } from '../src/stores/auth'

function makeUser(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    name: '测试用户',
    email: 'u@example.com',
    role: 'member',
    firm_id: 1,
    firm_name: '测试企业',
    is_admin: false,
    is_platform_admin: false,
    ...overrides,
  }
}

function setupApi(user: any) {
  vi.mocked(api.get).mockImplementation((path: string) => {
    const p = String(path)
    if (p === '/auth/me') return Promise.resolve(user as any)
    if (p === '/auth/demo-accounts') return Promise.resolve([] as any)
    if (p === '/me/agent-config') return Promise.resolve({ model: 'demo', configured: true } as any)
    if (p === '/pending-questions') return Promise.resolve({ items: [], total: 0 } as any)
    if (p === '/notifications/unread-count') return Promise.resolve({ unread: 0 } as any)
    if (p.startsWith('/notifications?')) return Promise.resolve({ items: [], unread: 0 } as any)
    return Promise.resolve({} as any)
  })
  vi.mocked(api.post).mockResolvedValue({} as any)
}

async function mountApp(user: any = makeUser()) {
  setupApi(user)
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.token = 'tok-1'
  auth.user = user
  const wrapper = mount(App, {
    global: {
      plugins: [pinia],
      stubs: { 'router-view': true, AgentSettings: true, ChangePasswordDialog: true, 'el-select': true, 'el-option': true },
    },
  })
  await flushPromises()
  return { wrapper, auth }
}

beforeEach(() => {
  vi.clearAllMocks()
  pushMock.mockReset()
  window.localStorage.clear()
  route.path = '/'
  route.meta = { title: '全局总览' }
  Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: 1400 })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }))
})

afterEach(() => {
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

describe('App 顶栏操作按钮', () => {
  it('顶栏不再提供「＋ 新建项目」按钮（普通成员）', async () => {
    const { wrapper } = await mountApp()
    const actions = wrapper.find('.top-actions')
    expect(actions.exists()).toBe(true)
    expect(wrapper.find('[data-testid="new-project"]').exists()).toBe(false)
    expect(actions.text()).not.toContain('新建项目')
    wrapper.unmount()
  })

  it('平台管理员同样看不到「新建项目」按钮', async () => {
    const { wrapper } = await mountApp(makeUser({ is_platform_admin: true, role: 'platform_admin' }))
    expect(wrapper.find('[data-testid="new-project"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('open-settings / change-password / logout 仍在顶栏', async () => {
    const { wrapper } = await mountApp()
    const actions = wrapper.find('.top-actions')
    expect(actions.find('[data-testid="open-settings"]').exists()).toBe(true)
    expect(actions.find('[data-testid="change-password"]').exists()).toBe(true)
    expect(actions.find('[data-testid="logout"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('退出按钮仍然清空登录态并跳转登录页', async () => {
    const { wrapper, auth } = await mountApp()
    await wrapper.find('[data-testid="logout"]').trigger('click')
    await flushPromises()
    expect(auth.token).toBe('')
    expect(pushMock).toHaveBeenCalledWith('/login')
    wrapper.unmount()
  })
})
