import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick, reactive } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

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
import { useWindowsStore } from '../src/stores/windows'
import { setTopbarStickyTitle } from '../src/composables/useTopbarTitle'

const NAV_KEY = 'orbit.nav.collapsed'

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

function setViewport(width: number, height = 768) {
  Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: width })
  Object.defineProperty(window, 'innerHeight', { configurable: true, writable: true, value: height })
}

function setupApi() {
  vi.mocked(api.get).mockImplementation((path: string) => {
    const p = String(path)
    if (p === '/auth/me') return Promise.resolve(makeUser() as any)
    if (p === '/auth/demo-accounts') return Promise.resolve([] as any)
    if (p === '/me/agent-config') return Promise.resolve({ model: 'demo', configured: true } as any)
    if (p === '/pending-questions') return Promise.resolve({ items: [], total: 0 } as any)
    if (p === '/notifications/unread-count') return Promise.resolve({ unread: 0 } as any)
    if (p.startsWith('/notifications?')) return Promise.resolve({ items: [], unread: 0 } as any)
    return Promise.resolve({} as any)
  })
  vi.mocked(api.post).mockResolvedValue({} as any)
}

async function mountApp(opts: { setup?: (windows: ReturnType<typeof useWindowsStore>) => void } = {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.token = 'tok-1'
  auth.user = makeUser()
  const windows = useWindowsStore()
  opts.setup?.(windows)
  const wrapper = mount(App, {
    global: {
      plugins: [pinia],
      stubs: { 'router-view': true, AgentSettings: true, ChangePasswordDialog: true, 'el-select': true, 'el-option': true },
    },
  })
  await flushPromises()
  return { wrapper, windows }
}

beforeEach(() => {
  vi.clearAllMocks()
  pushMock.mockReset()
  window.localStorage.clear()
  setViewport(1024)
  route.path = '/'
  route.meta = { title: '全局总览' }
  setupApi()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }))
})

afterEach(() => {
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

describe('App 顶栏菜单折叠', () => {
  it('窄屏（<1100px）默认折叠，点击切换展开/折叠并持久化', async () => {
    const { wrapper } = await mountApp()
    const shell = wrapper.find('.shell')
    expect(shell.classes()).toContain('nav-collapsed')

    const toggle = wrapper.find('[data-testid="nav-collapse-toggle"]')
    expect(toggle.exists()).toBe(true)
    expect(toggle.attributes('aria-expanded')).toBe('false')

    await toggle.trigger('click')
    expect(shell.classes()).not.toContain('nav-collapsed')
    expect(window.localStorage.getItem(NAV_KEY)).toBe('0')

    await toggle.trigger('click')
    expect(shell.classes()).toContain('nav-collapsed')
    expect(window.localStorage.getItem(NAV_KEY)).toBe('1')
  })

  it('手动选择优先于屏幕宽度默认值', async () => {
    window.localStorage.setItem(NAV_KEY, '0')
    setViewport(900)
    const expanded = await mountApp()
    expect(expanded.wrapper.find('.shell').classes()).not.toContain('nav-collapsed')
    expanded.wrapper.unmount()

    window.localStorage.setItem(NAV_KEY, '1')
    setViewport(1400)
    const collapsed = await mountApp()
    expect(collapsed.wrapper.find('.shell').classes()).toContain('nav-collapsed')
  })

  it('宽屏默认展开；无手动选择时随窗口宽度自动折叠', async () => {
    setViewport(1400)
    const { wrapper } = await mountApp()
    expect(wrapper.find('.shell').classes()).not.toContain('nav-collapsed')

    setViewport(900)
    window.dispatchEvent(new Event('resize'))
    await nextTick()
    expect(wrapper.find('.shell').classes()).toContain('nav-collapsed')

    // 手动展开后写入偏好，后续 resize 不再强制折叠
    await wrapper.find('[data-testid="nav-collapse-toggle"]').trigger('click')
    setViewport(800)
    window.dispatchEvent(new Event('resize'))
    await nextTick()
    expect(wrapper.find('.shell').classes()).not.toContain('nav-collapsed')
  })
})

describe('App 顶栏窗口坞', () => {
  it('展示所有最小化窗口图标，点击同路由只恢复窗口', async () => {
    route.path = '/goals/7'
    const { wrapper, windows } = await mountApp({
      setup: (store) => {
        store.register('chat', { title: '协调者对话', icon: '💬', path: '/goals/7', width: 600, height: 400 })
        store.minimize('chat')
      },
    })

    const dock = wrapper.find('[data-testid="window-dock"]')
    expect(dock.exists()).toBe(true)
    const items = wrapper.findAll('[data-testid="window-dock-item"]')
    expect(items).toHaveLength(1)
    expect(items[0].text()).toBe('💬')
    expect(items[0].attributes('title')).toBe('协调者对话')

    await items[0].trigger('click')
    await flushPromises()

    expect(pushMock).not.toHaveBeenCalled()
    expect(windows.items.chat.minimized).toBe(false)
    expect(windows.items.chat.open).toBe(true)
    expect(windows.restoreSeq).toBe(1)
    expect(wrapper.find('[data-testid="window-dock"]').exists()).toBe(false)
  })

  it('窗口带 path 且当前路由不同时，先跳转再恢复', async () => {
    route.path = '/'
    const { wrapper, windows } = await mountApp({
      setup: (store) => {
        store.register('chat', { title: '协调者对话', icon: '💬', path: '/goals/7', width: 600, height: 400 })
        store.minimize('chat')
      },
    })

    await wrapper.find('[data-testid="window-dock-item"]').trigger('click')
    await flushPromises()

    expect(pushMock).toHaveBeenCalledTimes(1)
    expect(pushMock).toHaveBeenCalledWith('/goals/7')
    expect(windows.items.chat.minimized).toBe(false)
    expect(windows.restoreSeq).toBe(1)
  })

  it('没有最小化窗口时不渲染窗口坞', async () => {
    const { wrapper } = await mountApp()
    expect(wrapper.find('[data-testid="window-dock"]').exists()).toBe(false)
  })
})

describe('侧栏底部折叠入口与品牌文案', () => {
  it('唯一折叠按钮位于侧栏底部，顶栏与品牌区不再有折叠按钮', async () => {
    setViewport(1400)
    const { wrapper } = await mountApp()
    const shell = wrapper.find('.shell')
    expect(shell.classes()).not.toContain('nav-collapsed')

    // 全页只有侧栏底部一个折叠按钮
    const allToggles = wrapper.findAll('[data-testid="nav-collapse-toggle"]')
    expect(allToggles).toHaveLength(1)
    expect(wrapper.find('[data-testid="nav-collapse-toggle-side"]').exists()).toBe(false)
    expect(wrapper.find('.brand [data-testid="nav-collapse-toggle"]').exists()).toBe(false)
    expect(wrapper.find('.topbar [data-testid="nav-collapse-toggle"]').exists()).toBe(false)
    expect(wrapper.find('.sidebar .side-foot [data-testid="nav-collapse-toggle"]').exists()).toBe(true)

    const side = allToggles[0]
    expect(side.attributes('aria-expanded')).toBe('true')
    expect(side.attributes('aria-label')).toBe('折叠菜单')
    expect(side.text()).toContain('折叠菜单')

    await side.trigger('click')
    expect(shell.classes()).toContain('nav-collapsed')
    expect(wrapper.find('[data-testid="nav-collapse-toggle"]').attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-testid="nav-collapse-toggle"]').attributes('aria-label')).toBe('展开菜单')
    expect(window.localStorage.getItem(NAV_KEY)).toBe('1')
    // 折叠态下底部按钮仍可见
    expect(wrapper.find('.side-foot [data-testid="nav-collapse-toggle"]').exists()).toBe(true)

    await wrapper.find('[data-testid="nav-collapse-toggle"]').trigger('click')
    expect(shell.classes()).not.toContain('nav-collapsed')
    expect(window.localStorage.getItem(NAV_KEY)).toBe('0')
  })

  it('侧栏副标题为英文品牌，底部旧文案已移除', async () => {
    const { wrapper } = await mountApp()
    expect(wrapper.find('.brand-sub').text()).toBe('auto research platform')
    const html = wrapper.html()
    expect(html).not.toContain('自主研究平台')
    expect(html).not.toContain('全栈原型')
    expect(html).not.toContain('实验与 Agent 由 Orbit 后端引擎驱动')
  })
})

describe('浏览器标签页标题与顶栏置顶标题', () => {
  it('document.title 随路由 meta.title 变化为 Orbit Auto Research Platform - XXXX', async () => {
    route.path = '/'
    route.meta = { title: '全局总览' }
    const { wrapper } = await mountApp()
    expect(document.title).toBe('Orbit Auto Research Platform - 全局总览')

    route.path = '/projects'
    route.meta = { title: '项目中心' }
    await nextTick()
    expect(document.title).toBe('Orbit Auto Research Platform - 项目中心')
    expect(wrapper.find('.topbar .page-title').text()).toBe('项目中心')
  })

  it('顶栏置顶标题可见时替换默认标题，路由切换后清空恢复', async () => {
    route.path = '/goals/7'
    route.meta = { title: '研究详情' }
    const { wrapper } = await mountApp()
    expect(wrapper.find('[data-testid="topbar-sticky-title"]').exists()).toBe(false)

    setTopbarStickyTitle('CNN 手写数字分类 - 提升准确率')
    await nextTick()
    const sticky = wrapper.find('[data-testid="topbar-sticky-title"]')
    expect(sticky.exists()).toBe(true)
    expect(sticky.text()).toBe('CNN 手写数字分类 - 提升准确率')
    expect(sticky.attributes('title')).toBe('CNN 手写数字分类 - 提升准确率')
    // 替换显示，不并排展示两个标题
    expect(wrapper.findAll('.topbar .page-title')).toHaveLength(1)

    route.path = '/projects'
    route.meta = { title: '项目中心' }
    await nextTick()
    expect(wrapper.find('[data-testid="topbar-sticky-title"]').exists()).toBe(false)
    expect(wrapper.find('.topbar .page-title').text()).toBe('项目中心')
  })
})
