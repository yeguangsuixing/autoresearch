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
  getApiBase: vi.fn(() => ''),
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
import { ElMessage } from 'element-plus/es/components/message/index'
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

function pendingResult(overrides: Record<string, any> = {}): any {
  return {
    items: [
      {
        kind: 'draft',
        target_id: 12,
        title: '声学唤醒项目',
        questions: [
          { text: '请确认训练数据目录？', options: ['/data/a', '/data/b'], purpose: '确定数据来源' },
        ],
        purpose: '完善项目创建信息',
        created_at: '2026-12-24 09:30:00',
        status_label: '待回答',
      },
      {
        kind: 'goal',
        target_id: 7,
        title: '唤醒率提升目标',
        questions: [{ text: '是否接受当前最佳结果？' }],
        purpose: null,
        created_at: '2026-12-25 08:00:00',
        question_id: 'gq-7',
      },
    ],
    total: 2,
    ...overrides,
  }
}

function pendingCalls(): number {
  return vi.mocked(api.get).mock.calls.filter((c) => String(c[0]) === '/pending-questions').length
}

type PendingHandler = () => Promise<any> | any

let pendingHandler: PendingHandler
let meUser: any = makeUser()

function setupGet() {
  vi.mocked(api.get).mockImplementation((path: string) => {
    const p = String(path)
    if (p === '/auth/me') return Promise.resolve(meUser as any)
    if (p === '/auth/demo-accounts') return Promise.resolve([] as any)
    if (p === '/me/agent-config') return Promise.resolve({ model: 'demo', configured: true } as any)
    if (p === '/pending-questions') {
      const res = pendingHandler()
      return (res && typeof (res as any).then === 'function' ? res : Promise.resolve(res)) as any
    }
    return Promise.resolve({} as any)
  })
}

async function mountApp(opts: { token?: string; user?: any; publicPage?: boolean } = {}) {
  route.path = opts.publicPage ? '/login' : '/'
  route.meta = opts.publicPage ? { public: true, title: '登录' } : { title: '全局总览' }
  meUser = opts.user ?? makeUser()
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuthStore()
  auth.token = opts.token ?? 'tok-1'
  auth.user = meUser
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
  meUser = makeUser()
  pendingHandler = () => pendingResult()
  setupGet()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }))
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('App 待回答问题提醒', () => {
  it('有数据时显示按钮与数量徽标，打开面板展示列表、类型、标题、问题、选项与 purpose', async () => {
    const { wrapper } = await mountApp()
    const btn = wrapper.find('[data-testid="pending-questions-btn"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toContain('待回答')
    const badge = wrapper.find('[data-testid="pending-questions-count"]')
    expect(badge.text()).toBe('2')
    expect(badge.classes()).not.toContain('zero')
    expect(btn.classes()).toContain('has-pending')
    expect(wrapper.find('[data-testid="pending-questions-panel"]').exists()).toBe(false)

    await btn.trigger('click')
    await flushPromises()
    const panel = wrapper.find('[data-testid="pending-questions-panel"]')
    expect(panel.exists()).toBe(true)
    const items = wrapper.findAll('[data-testid="pending-question-item"]')
    expect(items.length).toBe(2)
    expect(items[0].text()).toContain('草稿')
    expect(items[0].text()).toContain('声学唤醒项目')
    expect(items[0].text()).toContain('待回答')
    expect(items[0].text()).toContain('请确认训练数据目录？')
    expect(items[0].text()).toContain('/data/a')
    expect(items[0].text()).toContain('/data/b')
    expect(items[0].text()).toContain('完善项目创建信息')
    expect(items[0].text()).toContain('12-24 09:30:00')
    expect(items[1].text()).toContain('目标')
    expect(items[1].text()).toContain('唤醒率提升目标')
    expect(items[1].text()).toContain('是否接受当前最佳结果？')
    wrapper.unmount()
  })

  it('首次加载完成前不显示按钮，加载出待回答后显示数量并可展开', async () => {
    let resolve!: (v: any) => void
    pendingHandler = () => new Promise((r) => (resolve = r))
    const { wrapper } = await mountApp()
    expect(wrapper.find('[data-testid="pending-questions-btn"]').exists()).toBe(false)
    resolve(pendingResult())
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-questions-count"]').text()).toBe('2')
    await wrapper.find('[data-testid="pending-questions-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('[data-testid="pending-question-item"]').length).toBe(2)
    wrapper.unmount()
  })

  it('加载失败且无数据时不显示入口', async () => {
    pendingHandler = () => Promise.reject(new Error('网络异常'))
    const { wrapper } = await mountApp()
    expect(wrapper.find('[data-testid="pending-questions-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="pending-questions-panel"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('已有待回答时刷新失败显示错误与重试', async () => {
    let fail = false
    pendingHandler = () => (fail ? Promise.reject(new Error('网络异常')) : Promise.resolve(pendingResult()))
    const { wrapper } = await mountApp()
    fail = true
    await wrapper.find('[data-testid="pending-questions-btn"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="pending-questions-refresh"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-questions-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="pending-questions-error"]').text()).toContain('网络异常')

    fail = false
    await wrapper.find('[data-testid="pending-questions-reload"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-questions-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="pending-question-item"]').length).toBe(2)
    expect(wrapper.find('[data-testid="pending-questions-count"]').text()).toBe('2')
    wrapper.unmount()
  })

  it('total=0 时不显示按钮与徽标', async () => {
    pendingHandler = () => ({ items: [], total: 0 })
    const { wrapper } = await mountApp()
    expect(wrapper.find('[data-testid="pending-questions-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="pending-questions-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="pending-questions-panel"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('点击外部或按 Esc 关闭面板', async () => {
    const { wrapper } = await mountApp()
    const btn = wrapper.find('[data-testid="pending-questions-btn"]')
    await btn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-questions-panel"]').exists()).toBe(true)

    document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-questions-panel"]').exists()).toBe(false)

    await btn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-questions-panel"]').exists()).toBe(true)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-questions-panel"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('面板内点击不会触发外部关闭', async () => {
    const { wrapper } = await mountApp()
    await wrapper.find('[data-testid="pending-questions-btn"]').trigger('click')
    await flushPromises()
    wrapper.find('[data-testid="pending-questions-panel"]').element.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-questions-panel"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('点击草稿项跳转 /chat/:draftId，点击目标项跳转 /goals/:id，并关闭面板', async () => {
    pendingHandler = () => pendingResult()
    const { wrapper } = await mountApp()
    await wrapper.find('[data-testid="pending-questions-btn"]').trigger('click')
    await flushPromises()
    const items = wrapper.findAll('[data-testid="pending-question-item"]')
    await items[0].trigger('click')
    await flushPromises()
    expect(pushMock).toHaveBeenCalledWith('/chat/12')
    expect(wrapper.find('[data-testid="pending-questions-panel"]').exists()).toBe(false)

    await wrapper.find('[data-testid="pending-questions-btn"]').trigger('click')
    await flushPromises()
    await wrapper.findAll('[data-testid="pending-question-item"]')[1].trigger('click')
    await flushPromises()
    expect(pushMock).toHaveBeenCalledWith('/goals/7')
    expect(wrapper.find('[data-testid="pending-questions-panel"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('未登录时不显示按钮也不请求', async () => {
    route.meta = { title: '全局总览' }
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.token = ''
    auth.user = null
    const wrapper = mount(App, {
      global: {
        plugins: [pinia],
        stubs: { 'router-view': true, AgentSettings: true, ChangePasswordDialog: true, 'el-select': true, 'el-option': true },
      },
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-questions-btn"]').exists()).toBe(false)
    expect(pendingCalls()).toBe(0)
    wrapper.unmount()
  })

  it('公开页不显示按钮也不请求', async () => {
    const { wrapper } = await mountApp({ publicPage: true })
    expect(wrapper.find('[data-testid="pending-questions-btn"]').exists()).toBe(false)
    expect(wrapper.find('.public-shell').exists()).toBe(true)
    expect(pendingCalls()).toBe(0)
    wrapper.unmount()
  })

  it('平台管理员（firm_id=null）不请求', async () => {
    const { wrapper } = await mountApp({
      user: makeUser({ id: 4, role: 'platform_admin', is_platform_admin: true, firm_id: null }),
    })
    expect(pendingCalls()).toBe(0)
    expect(wrapper.find('[data-testid="pending-questions-btn"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('超过 total 时提示仅显示前 M 条', async () => {
    pendingHandler = () => pendingResult({ total: 120 })
    const { wrapper } = await mountApp()
    expect(wrapper.find('[data-testid="pending-questions-count"]').text()).toBe('120')
    await wrapper.find('[data-testid="pending-questions-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-questions-more"]').text()).toContain('共 120 条，仅显示前 2 条')
    wrapper.unmount()
  })

  it('每 30 秒轮询一次，卸载后清理定时器', async () => {
    vi.useFakeTimers()
    const { wrapper } = await mountApp()
    const base = pendingCalls()
    expect(base).toBe(1)

    await vi.advanceTimersByTimeAsync(30000)
    await flushPromises()
    expect(pendingCalls()).toBe(base + 1)

    await vi.advanceTimersByTimeAsync(30000)
    await flushPromises()
    expect(pendingCalls()).toBe(base + 2)

    wrapper.unmount()
    const afterUnmount = pendingCalls()
    await vi.advanceTimersByTimeAsync(90000)
    await flushPromises()
    expect(pendingCalls()).toBe(afterUnmount)
  })

  it('轮询失败时保留已有数量且不显示错误', async () => {
    vi.useFakeTimers()
    let fail = false
    pendingHandler = () => (fail ? Promise.reject(new Error('超时')) : Promise.resolve(pendingResult()))
    const { wrapper } = await mountApp()
    expect(wrapper.find('[data-testid="pending-questions-count"]').text()).toBe('2')
    fail = true
    await vi.advanceTimersByTimeAsync(30000)
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-questions-count"]').text()).toBe('2')
    expect(wrapper.find('[data-testid="pending-questions-panel"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('收到 orbit:event 相关事件后去抖 500ms 刷新一次', async () => {
    vi.useFakeTimers()
    const { wrapper } = await mountApp()
    const base = pendingCalls()

    for (let i = 0; i < 3; i++) {
      window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'goal.chat', goal_id: 7 } }))
    }
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(pendingCalls()).toBe(base)
    await vi.advanceTimersByTimeAsync(100)
    await flushPromises()
    expect(pendingCalls()).toBe(base + 1)

    // 无关事件不触发刷新
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'experiment.tick', goal_id: 7 } }))
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    expect(pendingCalls()).toBe(base + 1)
    wrapper.unmount()
  })

  it('登录后事件携带目标被回答，数量随刷新更新', async () => {
    vi.useFakeTimers()
    let answered = false
    pendingHandler = () => (answered ? { items: [], total: 0 } : pendingResult())
    const { wrapper } = await mountApp()
    expect(wrapper.find('[data-testid="pending-questions-count"]').text()).toBe('2')
    answered = true
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'goal.chat', goal_id: 7 } }))
    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()
    // 全部回答后入口隐藏
    expect(wrapper.find('[data-testid="pending-questions-btn"]').exists()).toBe(false)

    // 又出现新问题时入口重新显示
    answered = false
    window.dispatchEvent(new CustomEvent('orbit:event', { detail: { type: 'goal.chat', goal_id: 7 } }))
    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-questions-count"]').text()).toBe('2')
    wrapper.unmount()
  })

  it('桌面端快捷回答目标提问：提交体携带 question_id；提交失败（409 过期）提示后端原因', async () => {
    const quickHandlers: Record<string, (payload: any) => void> = {}
    const sendHandlers: Record<string, (payload: any) => void> = {}
    const syncPending = vi.fn().mockResolvedValue({ ok: true })
    const syncQuickTargets = vi.fn().mockResolvedValue({ ok: true })
    ;(window as any).orbitDesktop = {
      syncPending,
      syncQuickTargets,
      onQuickAnswer: (fn: (payload: any) => void) => {
        quickHandlers.quickAnswer = fn
      },
      onQuickSend: (fn: (payload: any) => void) => {
        sendHandlers.quickSend = fn
      },
    }
    // POST 始终返回 409（提问已过期），渲染进程应提示后端 detail；只关心快捷回答/发送的 POST
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve({
        ok: false,
        status: 409,
        json: () => Promise.resolve({ detail: '该问题已过期或已被新问题替代，请刷新后重新作答' }),
      }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const quickPosts = () =>
      fetchMock.mock.calls.filter((c: any[]) => /\/coordinator\/messages\/stream/.test(String(c[0])))
    try {
      const { wrapper } = await mountApp()
      // /pending-questions 填了 question_id（目标 pending.id）→ 同步给桌面端托盘条目
      expect(syncPending).toHaveBeenCalledWith(
        expect.arrayContaining([expect.objectContaining({ kind: 'goal', targetId: 7, questionId: 'gq-7' })]),
      )
      expect(typeof quickHandlers.quickAnswer).toBe('function')
      expect(typeof sendHandlers.quickSend).toBe('function')

      // 托盘面板快捷回答：携带 question_id；409 过期提示后端 detail
      quickHandlers.quickAnswer({ kind: 'goal', targetId: 7, answer: '接受', questionId: 'gq-7' })
      await flushPromises()
      expect(quickPosts().length).toBe(1)
      let [url, init] = quickPosts()[0] as any[]
      expect(String(url)).toBe('/api/v1/goals/7/coordinator/messages/stream')
      expect(JSON.parse(init.body)).toEqual({ text: '接受', question_id: 'gq-7' })
      expect(ElMessage.error).toHaveBeenCalledWith('该问题已过期或已被新问题替代，请刷新后重新作答')

      // 没有 question_id 时保持旧 body（兼容旧后端）
      quickHandlers.quickAnswer({ kind: 'goal', targetId: 7, answer: '继续', questionId: '' })
      await flushPromises()
      expect(quickPosts().length).toBe(2)
      expect(JSON.parse((quickPosts()[1] as any[])[1].body)).toEqual({ text: '继续' })

      // 全局快速发送：目标处于待回答且带 question_id → 视为回答并携带 question_id
      sendHandlers.quickSend({ target: { kind: 'goal', id: 7, title: '唤醒率提升目标', pending: true, questionId: 'gq-7' }, text: '同意' })
      await flushPromises()
      expect(quickPosts().length).toBe(3)
      ;[url, init] = quickPosts()[2] as any[]
      expect(String(url)).toBe('/api/v1/goals/7/coordinator/messages/stream')
      expect(JSON.parse(init.body)).toEqual({ text: '同意', question_id: 'gq-7' })

      // 非待回答目标：普通消息不带 question_id
      sendHandlers.quickSend({ target: { kind: 'goal', id: 7, title: '唤醒率提升目标', pending: false, questionId: 'gq-7' }, text: '进展如何' })
      await flushPromises()
      expect(quickPosts().length).toBe(4)
      expect(JSON.parse((quickPosts()[3] as any[])[1].body)).toEqual({ text: '进展如何' })
      wrapper.unmount()
    } finally {
      delete (window as any).orbitDesktop
    }
  })

  it('退出登录后停止轮询并隐藏提醒', async () => {
    vi.useFakeTimers()
    const { wrapper, auth } = await mountApp()
    const before = pendingCalls()
    auth.logout()
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-questions-btn"]').exists()).toBe(false)
    await vi.advanceTimersByTimeAsync(90000)
    await flushPromises()
    expect(pendingCalls()).toBe(before)
    wrapper.unmount()
  })
})
