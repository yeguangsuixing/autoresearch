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

function notif(overrides: Record<string, any> = {}): any {
  return {
    id: 9,
    kind: 'experiment_failed',
    severity: 'critical',
    title: '实验执行失败',
    body: '目标「唤醒率提升」第 3 次实验在训练环境上失败：exit code 1',
    target_type: 'goal',
    target_id: 7,
    link_path: '/goals/7',
    state: 'unread',
    created_at: '2026-12-24 09:30:15',
    read_at: null,
    ...overrides,
  }
}

function listResult(items: any[], unread?: number): any {
  return { items, unread: typeof unread === 'number' ? unread : items.filter((i) => i.state === 'unread').length }
}

type Handler = () => any

let listHandler: Handler
let unreadHandler: Handler
let readHandler: (body: any) => any

function asPromise(v: any): Promise<any> {
  return v && typeof v.then === 'function' ? v : Promise.resolve(v)
}

function setupApi() {
  vi.mocked(api.get).mockImplementation((path: string) => {
    const p = String(path)
    if (p === '/auth/me') return Promise.resolve(makeUser() as any)
    if (p === '/auth/demo-accounts') return Promise.resolve([] as any)
    if (p === '/me/agent-config') return Promise.resolve({ model: 'demo', configured: true } as any)
    if (p === '/pending-questions') return Promise.resolve({ items: [], total: 0 } as any)
    if (p === '/notifications/unread-count') return asPromise(unreadHandler())
    if (p.startsWith('/notifications?')) return asPromise(listHandler())
    return Promise.resolve({} as any)
  })
  vi.mocked(api.post).mockImplementation((path: string, body?: any) => {
    const p = String(path)
    if (p === '/notifications/read') return asPromise(readHandler(body))
    return Promise.resolve({} as any)
  })
}

function unreadCalls(): number {
  return vi.mocked(api.get).mock.calls.filter((c) => String(c[0]) === '/notifications/unread-count').length
}

function listCalls(): number {
  return vi.mocked(api.get).mock.calls.filter((c) => String(c[0]).startsWith('/notifications?')).length
}

function readCalls(): any[][] {
  return vi.mocked(api.post).mock.calls.filter((c) => String(c[0]) === '/notifications/read') as any[][]
}

async function mountApp() {
  route.path = '/'
  route.meta = { title: '全局总览' }
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.token = 'tok-1'
  auth.user = makeUser()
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
  listHandler = () => listResult([notif()])
  unreadHandler = () => ({ unread: 1 })
  readHandler = () => ({ updated: 1 })
  setupApi()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }))
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  delete (document as any).hidden
})

describe('App 顶栏通知中心', () => {
  it('未读徽标：有未读显示数量，0 时隐藏，超过 99 显示 99+', async () => {
    const first = await mountApp()
    expect(first.wrapper.find('[data-testid="notifications-btn"]').exists()).toBe(true)
    expect(first.wrapper.find('[data-testid="notifications-badge"]').text()).toBe('1')
    first.wrapper.unmount()

    listHandler = () => listResult([], 0)
    unreadHandler = () => ({ unread: 0 })
    const second = await mountApp()
    expect(second.wrapper.find('[data-testid="notifications-btn"]').exists()).toBe(true)
    expect(second.wrapper.find('[data-testid="notifications-badge"]').exists()).toBe(false)
    second.wrapper.unmount()

    listHandler = () => listResult([notif()], 128)
    unreadHandler = () => ({ unread: 128 })
    const third = await mountApp()
    expect(third.wrapper.find('[data-testid="notifications-badge"]').text()).toBe('99+')
    third.wrapper.unmount()
  })

  it('打开面板展示标题、正文、完整日期时间与严重度，已读条目弱化', async () => {
    listHandler = () =>
      listResult(
        [
          notif(),
          notif({
            id: 10,
            kind: 'restart_resumed',
            severity: 'warning',
            title: '实验重启后继续运行',
            body: '目标「唤醒率提升」的实验已自动恢复',
            target_type: 'goal',
            target_id: 7,
            link_path: '/goals/7',
            state: 'read',
            created_at: '2026-12-25 08:05:00',
          }),
        ],
        1,
      )
    const { wrapper } = await mountApp()
    expect(wrapper.find('[data-testid="notifications-panel"]').exists()).toBe(false)

    await wrapper.find('[data-testid="notifications-btn"]').trigger('click')
    await flushPromises()
    const panel = wrapper.find('[data-testid="notifications-panel"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('通知')
    expect(panel.text()).toContain('全部已读')

    const items = wrapper.findAll('[data-testid="notification-item"]')
    expect(items.length).toBe(2)
    expect(items[0].find('[data-testid="notification-severity"]').text()).toBe('严重')
    expect(items[0].text()).toContain('实验执行失败')
    expect(items[0].text()).toContain('exit code 1')
    expect(items[0].find('[data-testid="notification-time"]').text()).toBe('2026-12-24 09:30:15')
    expect(items[1].find('[data-testid="notification-severity"]').text()).toBe('警告')
    expect(items[1].find('[data-testid="notification-time"]').text()).toBe('2026-12-25 08:05:00')
    expect(items[0].classes()).not.toContain('read')
    expect(items[1].classes()).toContain('read')
    wrapper.unmount()
  })

  it('点击未读条目先标记已读再按 link_path 跳转，无 link_path 时按目标类型推导', async () => {
    listHandler = () =>
      listResult(
        [
          notif(),
          notif({
            id: 11,
            kind: 'question',
            severity: 'info',
            title: '需要确认训练环境',
            body: '请选择本次实验使用的环境',
            target_type: 'project',
            target_id: 3,
            link_path: '',
            created_at: '2026-12-24 10:00:00',
          }),
          notif({
            id: 12,
            severity: 'info',
            title: '系统维护',
            body: '今晚 23:00 起维护',
            target_type: 'system',
            target_id: null,
            link_path: '',
            created_at: '2026-12-24 11:00:00',
          }),
        ],
        3,
      )
    const { wrapper } = await mountApp()
    await wrapper.find('[data-testid="notifications-btn"]').trigger('click')
    await flushPromises()

    await wrapper.findAll('[data-testid="notification-item"]')[0].trigger('click')
    await flushPromises()
    expect(readCalls()).toHaveLength(1)
    expect(readCalls()[0][1]).toEqual({ ids: [9] })
    expect(pushMock).toHaveBeenCalledWith('/goals/7')
    expect(wrapper.find('[data-testid="notifications-panel"]').exists()).toBe(false)

    await wrapper.find('[data-testid="notifications-btn"]').trigger('click')
    await flushPromises()
    await wrapper.findAll('[data-testid="notification-item"]')[1].trigger('click')
    await flushPromises()
    expect(readCalls()).toHaveLength(2)
    expect(readCalls()[1][1]).toEqual({ ids: [11] })
    expect(pushMock).toHaveBeenCalledWith('/projects/3')

    // 推导不出目标的条目只标记已读，不跳转
    const before = pushMock.mock.calls.length
    await wrapper.find('[data-testid="notifications-btn"]').trigger('click')
    await flushPromises()
    await wrapper.findAll('[data-testid="notification-item"]')[2].trigger('click')
    await flushPromises()
    expect(readCalls()).toHaveLength(3)
    expect(readCalls()[2][1]).toEqual({ ids: [12] })
    expect(pushMock.mock.calls.length).toBe(before)
    wrapper.unmount()
  })

  it('全部已读调用 all:true 并刷新列表与未读数', async () => {
    let allRead = false
    listHandler = () => (allRead ? listResult([notif({ state: 'read' })], 0) : listResult([notif()], 1))
    unreadHandler = () => ({ unread: allRead ? 0 : 1 })
    readHandler = () => {
      allRead = true
      return { updated: 1 }
    }
    const { wrapper } = await mountApp()
    await wrapper.find('[data-testid="notifications-btn"]').trigger('click')
    await flushPromises()
    const beforeList = listCalls()

    await wrapper.find('[data-testid="notifications-read-all"]').trigger('click')
    await flushPromises()
    expect(readCalls()).toHaveLength(1)
    expect(readCalls()[0][1]).toEqual({ all: true })
    expect(listCalls()).toBeGreaterThan(beforeList)
    expect(unreadCalls()).toBeGreaterThan(1)
    expect(wrapper.find('[data-testid="notifications-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="notification-item"]').classes()).toContain('read')
    wrapper.unmount()
  })

  it('没有通知时显示空态', async () => {
    listHandler = () => ({ items: [], unread: 0 })
    unreadHandler = () => ({ unread: 0 })
    const { wrapper } = await mountApp()
    await wrapper.find('[data-testid="notifications-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="notifications-empty"]').text()).toBe('暂时没有通知')
    expect(wrapper.findAll('[data-testid="notification-item"]').length).toBe(0)
    wrapper.unmount()
  })

  it('加载失败显示错误与重试，重试成功后展示列表', async () => {
    let fail = true
    listHandler = () => (fail ? Promise.reject(new Error('网络异常')) : Promise.resolve(listResult([notif()])))
    unreadHandler = () => ({ unread: 1 })
    const { wrapper } = await mountApp()
    await wrapper.find('[data-testid="notifications-btn"]').trigger('click')
    await flushPromises()
    const err = wrapper.find('[data-testid="notifications-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('网络异常')
    expect(wrapper.findAll('[data-testid="notification-item"]').length).toBe(0)

    fail = false
    await wrapper.find('[data-testid="notifications-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="notifications-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="notification-item"]').length).toBe(1)
    wrapper.unmount()
  })

  it('每 30 秒轮询未读数，document.hidden 时跳过，卸载后停止', async () => {
    vi.useFakeTimers()
    const { wrapper } = await mountApp()
    const base = unreadCalls()
    expect(base).toBe(1)

    await vi.advanceTimersByTimeAsync(30000)
    await flushPromises()
    expect(unreadCalls()).toBe(base + 1)

    let hidden = true
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden })
    await vi.advanceTimersByTimeAsync(30000)
    await flushPromises()
    expect(unreadCalls()).toBe(base + 1)

    hidden = false
    await vi.advanceTimersByTimeAsync(30000)
    await flushPromises()
    expect(unreadCalls()).toBe(base + 2)

    wrapper.unmount()
    const afterUnmount = unreadCalls()
    await vi.advanceTimersByTimeAsync(90000)
    await flushPromises()
    expect(unreadCalls()).toBe(afterUnmount)
  })

  it('收到 orbit:event 后去抖刷新未读数', async () => {
    vi.useFakeTimers()
    const { wrapper } = await mountApp()
    const base = unreadCalls()

    for (let i = 0; i < 3; i++) {
      window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'experiment.failed', goal_id: 7 } }))
    }
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(unreadCalls()).toBe(base)

    await vi.advanceTimersByTimeAsync(100)
    await flushPromises()
    expect(unreadCalls()).toBe(base + 1)
    wrapper.unmount()
  })

  it('点击外部或再次点击铃铛关闭面板', async () => {
    const { wrapper } = await mountApp()
    const btn = wrapper.find('[data-testid="notifications-btn"]')
    await btn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="notifications-panel"]').exists()).toBe(true)

    wrapper.find('[data-testid="notifications-panel"]').element.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    await flushPromises()
    expect(wrapper.find('[data-testid="notifications-panel"]').exists()).toBe(true)

    document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    await flushPromises()
    expect(wrapper.find('[data-testid="notifications-panel"]').exists()).toBe(false)

    await btn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="notifications-panel"]').exists()).toBe(true)
    await btn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="notifications-panel"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
