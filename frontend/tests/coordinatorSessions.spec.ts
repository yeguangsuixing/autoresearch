import { flushPromises, mount } from '@vue/test-utils'
import { openCoordinatorWindow } from './coordinatorWindow'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'
import { defineComponent, h } from 'vue'

vi.mock('../src/api/client', async () =>
  (await import('./helpers/mockApiClient')).apiClientMock({
    getGoalHypotheses: vi.fn().mockResolvedValue({ hypotheses: [], counts: { total: 0, open: 0, testing: 0, supported: 0, refuted: 0, inconclusive: 0, dropped: 0 } }),
  }),
)

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn(), prompt: vi.fn() },
}))

const route = reactive({ params: { id: '4' } })

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn() }),
}))

import { api, streamRequest } from '../src/api/client'
import { ElMessage } from 'element-plus/es/components/message/index'
import ResearchView from '../src/views/ResearchView.vue'
import { useWindowsStore } from '../src/stores/windows'

function goalDetail(id = 4, overrides: Record<string, any> = {}): any {
  return {
    id,
    project_id: 7,
    project_name: '测试项目',
    name: '测试目标',
    domain: 0,
    metric_names: ['准确率 %'],
    labels: [],
    target: [90],
    desc: '',
    state: '研究中',
    n: 2,
    slots: null,
    tests: [['测试集A', '/data/a', '', '']],
    dataset: { ver: 1, rows: [] },
    dataset_version: 1,
    best: [80],
    top: 1,
    top_exp_id: null,
    serial: 1,
    guide: '',
    held: [],
    from_goal_id: null,
    brief: '',
    version: 1,
    config_version: 1,
    config_version_id: 1,
    owner_name: '测试用户',
    mine: true,
    share: false,
    live_count: 0,
    hist_count: 0,
    refresh_count: 0,
    max_concurrency: 2,
    device_usage: [],
    live: [],
    trend: [],
    log: [],
    can_revise: false,
    prompt_snapshot: '',
    metric_defs: [],
    conditions: [],
    base_metrics: [null],
    ...overrides,
  }
}

function graphData(goalId = 4): any {
  return {
    goal_id: goalId,
    mode: 'focus',
    hist_count: 0,
    live_count: 0,
    ghost_count: 0,
    node_count: 0,
    hidden_count: 0,
    nodes: [],
    edges: [],
  }
}

const stubs = {
  GraphView: true,
  ReportDrawer: true,
  ReviewDialog: true,
  TargetDialog: true,
  GoalSlotPanel: true,
  SlotTimeline: true,
  TrendChart: true,
  GoalEditDialog: true,
  DatasetEditorDialog: true,
  ExperimentAgentDialog: true,
  teleport: true,
  'el-dialog': defineComponent({
    name: 'ElDialog',
    props: { modelValue: Boolean, title: String },
    emits: ['update:modelValue'],
    setup(props, { slots }) {
      return () => (props.modelValue ? h('div', { class: 'el-dialog' }, [h('h3', props.title || ''), slots.default?.()]) : null)
    },
  }),
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
}

interface SessionFixture {
  id: number
  title: string
  is_default: boolean
  created_at?: string
  updated_at?: string
  message_count?: number
  last_message_at?: string | null
  last_message_preview?: string
  generating?: boolean
}

function session(overrides: Partial<SessionFixture> & { id: number; is_default: boolean }): any {
  return {
    title: '',
    created_at: '2026-12-23 09:00:00',
    updated_at: '2026-12-23 10:00:00',
    message_count: 0,
    last_message_at: null,
    last_message_preview: '',
    generating: false,
    ...overrides,
  }
}

function defaultSession(overrides: Partial<SessionFixture> = {}): any {
  return session({ id: 1, title: '与协调者对话', is_default: true, ...overrides })
}

interface ChatMockOptions {
  sessions: () => SessionFixture[]
  active?: () => Record<string, boolean>
  history?: (url: string) => any
}

function mockApi(opts: ChatMockOptions) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goalDetail())
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
    if (url === '/goals/4/coordinator/sessions') {
      return Promise.resolve({ sessions: opts.sessions(), active: opts.active ? opts.active() : {} })
    }
    if (url.startsWith('/goals/4/coordinator/messages')) {
      if (opts.history) return Promise.resolve(opts.history(url))
      return Promise.resolve({ messages: [], notices: [], agent_ready: true })
    }
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
  vi.mocked(api.post).mockImplementation((url: string) => {
    if (url === '/goals/4/coordinator/messages/queue') return Promise.resolve({ ok: true, active: false, queued: 0 })
    return Promise.reject(new Error('unexpected ' + url))
  })
}

async function mountView() {
  const wrapper = mount(ResearchView, { global: { stubs } })
  await flushPromises()
  await openCoordinatorWindow(wrapper)
  return wrapper
}

function sessionItem(wrapper: any, sessionId: number) {
  return wrapper.find(`[data-testid="goal-chat-session"][data-session-id="${sessionId}"]`)
}

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  setActivePinia(createPinia())
  window.localStorage.clear()
  vi.mocked(streamRequest).mockResolvedValue(undefined as any)
  vi.mocked(ElMessage.success).mockReset()
  vi.mocked(ElMessage.error).mockReset()
  vi.mocked(ElMessage.warning).mockReset()
  vi.mocked(ElMessage.info).mockReset()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('目标详情页协调者对话多会话', () => {
  it('会话列表展示标题、主会话标记、最近消息时间/预览与生成中状态；默认会话窗口保持 goal-coordinator', async () => {
    mockApi({
      sessions: () => [
        defaultSession({ message_count: 3, last_message_at: '2026-12-23 10:00:00', last_message_preview: '默认会话最近消息' }),
        session({ id: 2, title: '讨论方案 B', is_default: false, generating: true, message_count: 4, last_message_at: '2026-12-23 11:00:00', last_message_preview: '方案 B 预览' }),
      ],
      history: (url) => {
        if (url.includes('session_id=2')) return { messages: [], notices: [], agent_ready: true }
        return {
          messages: [{ id: 1, role: 'user', content: '默认会话里的话', tools: [], created_at: '2026-12-23 10:00:00' }],
          notices: [],
          agent_ready: true,
        }
      },
    })
    const wrapper = await mountView()
    await flushPromises()

    expect(wrapper.find('[data-testid="goal-chat-sessions"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid="goal-chat-session"]')).toHaveLength(2)
    const def = sessionItem(wrapper, 1)
    expect(def.text()).toContain('与协调者对话')
    expect(def.find('[data-testid="goal-chat-session-default"]').text()).toBe('主会话')
    expect(def.find('[data-testid="goal-chat-session-time"]').text()).toContain('2026-12-23 10:00')
    expect(def.find('[data-testid="goal-chat-session-preview"]').text()).toBe('默认会话最近消息')
    expect(def.find('[data-testid="goal-chat-session-generating"]').exists()).toBe(false)

    const other = sessionItem(wrapper, 2)
    expect(other.text()).toContain('讨论方案 B')
    expect(other.find('[data-testid="goal-chat-session-default"]').exists()).toBe(false)
    expect(other.find('[data-testid="goal-chat-session-generating"]').text()).toBe('生成中')
    expect(other.find('[data-testid="goal-chat-session-preview"]').text()).toBe('方案 B 预览')

    // 默认会话窗口自动打开，沿用旧窗口 id 与标题
    const store = useWindowsStore()
    expect(store.items['goal-coordinator']).toBeTruthy()
    expect(store.items['goal-coordinator'].open).toBe(true)
    expect(store.items['goal-coordinator'].title).toBe('与协调者对话')
    expect(store.items['goal-coordinator'].path).toBe('/goals/4')
    expect(wrapper.find('[data-window-id="goal-coordinator"] [data-testid="goal-chat-tab"]').exists()).toBe(true)
    expect(wrapper.find('[data-window-id="goal-coordinator"]').text()).toContain('默认会话里的话')
    // 其他会话窗口尚未打开
    expect(store.items['goal-coordinator-2']).toBeUndefined()
    wrapper.unmount()
  })

  it('点击会话列表项打开对应会话窗口（id=goal-coordinator-<sessionId>），标题为会话名', async () => {
    mockApi({
      sessions: () => [
        defaultSession(),
        session({ id: 2, title: '讨论方案 B', is_default: false }),
      ],
      history: (url) => {
        if (url.includes('session_id=2')) {
          return { messages: [{ id: 21, role: 'assistant', content: '会话 B 的回复', tools: [], created_at: '2026-12-23 11:00:00' }], notices: [], agent_ready: true }
        }
        return { messages: [], notices: [], agent_ready: true }
      },
    })
    const wrapper = await mountView()
    await flushPromises()

    await sessionItem(wrapper, 2).find('[data-testid="goal-chat-session-open"]').trigger('click')
    await flushPromises()

    const store = useWindowsStore()
    expect(store.items['goal-coordinator-2']).toBeTruthy()
    expect(store.items['goal-coordinator-2'].open).toBe(true)
    expect(store.items['goal-coordinator-2'].title).toBe('讨论方案 B')
    expect(store.items['goal-coordinator-2'].path).toBe('/goals/4')
    const win = wrapper.find('[data-window-id="goal-coordinator-2"]')
    expect(win.exists()).toBe(true)
    expect(win.find('[data-testid="goal-chat-thread"]').text()).toContain('会话 B 的回复')
    // 请求带上该会话的 session_id
    const historyCalls = vi.mocked(api.get).mock.calls.map((c) => String(c[0]))
    expect(historyCalls).toContain('/goals/4/coordinator/messages?session_id=2')
    wrapper.unmount()
  })

  it('新建会话：POST /coordinator/sessions 后打开新会话窗口并刷新列表', async () => {
    const sessions = [defaultSession()]
    mockApi({ sessions: () => sessions.slice() })
    vi.mocked(api.post).mockImplementation((url: string, body: any) => {
      if (url === '/goals/4/coordinator/sessions') {
        const created = session({ id: 3, title: '自动命名会话', is_default: false })
        sessions.push(created)
        return Promise.resolve({ session: created })
      }
      if (url === '/goals/4/coordinator/messages/queue') return Promise.resolve({ ok: true, active: false, queued: 0 })
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = await mountView()
    await flushPromises()

    await wrapper.find('[data-testid="goal-chat-new-session"]').trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith('/goals/4/coordinator/sessions', {})
    const store = useWindowsStore()
    expect(store.items['goal-coordinator-3']).toBeTruthy()
    expect(store.items['goal-coordinator-3'].open).toBe(true)
    expect(store.items['goal-coordinator-3'].title).toBe('自动命名会话')
    expect(wrapper.find('[data-window-id="goal-coordinator-3"]').exists()).toBe(true)
    expect(sessionItem(wrapper, 3).exists()).toBe(true)
    expect(sessionItem(wrapper, 3).text()).toContain('自动命名会话')
    wrapper.unmount()
  })

  it('改名：点击会话改名按钮进入编辑，保存调用 PATCH 并同步窗口标题；标题超过 120 字不提交', async () => {
    const sessions = [
      defaultSession(),
      session({ id: 2, title: '旧标题', is_default: false }),
    ]
    mockApi({ sessions: () => sessions.slice() })
    vi.mocked(api.patch).mockImplementation((url: string, body: any) => {
      if (url === '/goals/4/coordinator/sessions/2') {
        sessions[1] = { ...sessions[1], title: body.title }
        return Promise.resolve({ session: sessions[1] })
      }
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = await mountView()
    await flushPromises()

    // 打开会话 2，便于检查窗口标题同步
    await sessionItem(wrapper, 2).find('[data-testid="goal-chat-session-open"]').trigger('click')
    await flushPromises()

    await sessionItem(wrapper, 2).find('[data-testid="goal-chat-rename-session"]').trigger('click')
    await flushPromises()
    // 列表项不再内联显示输入框；改名弹窗内才出现输入框
    expect(sessionItem(wrapper, 2).find('[data-testid="goal-chat-session-title-input"]').exists()).toBe(false)
    const dialog = wrapper.find('[data-testid="goal-chat-session-rename-dialog"]')
    expect(dialog.exists()).toBe(true)
    const input = dialog.find('[data-testid="goal-chat-session-title-input"]')
    expect(input.exists()).toBe(true)
    expect(input.attributes('maxlength')).toBe('120')
    expect((input.element as HTMLInputElement).value).toBe('旧标题')
    await input.setValue('新的会话名')
    await dialog.find('[data-testid="goal-chat-session-title-save"]').trigger('click')
    await flushPromises()

    expect(api.patch).toHaveBeenCalledWith('/goals/4/coordinator/sessions/2', { title: '新的会话名' })
    expect(sessionItem(wrapper, 2).text()).toContain('新的会话名')
    expect(useWindowsStore().items['goal-coordinator-2'].title).toBe('新的会话名')
    expect(wrapper.find('[data-testid="goal-chat-session-rename-dialog"]').exists()).toBe(false)

    // 超过 120 字：保存按钮禁用，不发起 PATCH
    await sessionItem(wrapper, 2).find('[data-testid="goal-chat-rename-session"]').trigger('click')
    await flushPromises()
    const dialog2 = wrapper.find('[data-testid="goal-chat-session-rename-dialog"]')
    const longInput = dialog2.find('[data-testid="goal-chat-session-title-input"]')
    await longInput.setValue('长'.repeat(121))
    expect(dialog2.find('[data-testid="goal-chat-session-title-save"]').attributes('disabled')).toBeDefined()
    expect(api.patch).toHaveBeenCalledTimes(1)
    // 取消编辑不调用接口
    await dialog2.find('[data-testid="goal-chat-session-title-cancel"]').trigger('click')
    await flushPromises()
    expect(api.patch).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="goal-chat-session-rename-dialog"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('默认会话不提供删除按钮；其他会话有删除按钮', async () => {
    mockApi({
      sessions: () => [defaultSession(), session({ id: 2, title: '会话 2', is_default: false })],
    })
    const wrapper = await mountView()
    await flushPromises()

    expect(sessionItem(wrapper, 1).find('[data-testid="goal-chat-delete-session"]').exists()).toBe(false)
    // 默认会话窗口标题栏也没有删除入口
    expect(wrapper.find('[data-window-id="goal-coordinator"] [data-testid="goal-chat-header-delete"]').exists()).toBe(false)
    expect(sessionItem(wrapper, 2).find('[data-testid="goal-chat-delete-session"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('删除运行中会话返回 409：用 ElMessage 提示且窗口保持打开', async () => {
    const sessions = [defaultSession(), session({ id: 2, title: '运行中的会话', is_default: false, generating: true })]
    mockApi({ sessions: () => sessions.slice() })
    vi.mocked(api.del).mockRejectedValue(Object.assign(new Error('会话正在生成中，无法删除'), { status: 409 }))
    const wrapper = await mountView()
    await flushPromises()

    await sessionItem(wrapper, 2).find('[data-testid="goal-chat-session-open"]').trigger('click')
    await flushPromises()
    await sessionItem(wrapper, 2).find('[data-testid="goal-chat-delete-session"]').trigger('click')
    await flushPromises()

    expect(api.del).toHaveBeenCalledWith('/goals/4/coordinator/sessions/2')
    expect(ElMessage.warning).toHaveBeenCalled()
    const store = useWindowsStore()
    expect(store.items['goal-coordinator-2']).toBeTruthy()
    expect(sessionItem(wrapper, 2).exists()).toBe(true)
    wrapper.unmount()
  })

  it('删除会话成功后注销对应窗口并刷新会话列表', async () => {
    const sessions = [defaultSession(), session({ id: 2, title: '可删除会话', is_default: false })]
    mockApi({ sessions: () => sessions.slice() })
    vi.mocked(api.del).mockImplementation((url: string) => {
      if (url === '/goals/4/coordinator/sessions/2') {
        const idx = sessions.findIndex((s) => s.id === 2)
        if (idx >= 0) sessions.splice(idx, 1)
        return Promise.resolve({ ok: true })
      }
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = await mountView()
    await flushPromises()

    await sessionItem(wrapper, 2).find('[data-testid="goal-chat-session-open"]').trigger('click')
    await flushPromises()
    const store = useWindowsStore()
    expect(store.items['goal-coordinator-2']).toBeTruthy()
    const sessionGetCallsBefore = vi
      .mocked(api.get)
      .mock.calls.filter((c) => String(c[0]) === '/goals/4/coordinator/sessions').length

    await sessionItem(wrapper, 2).find('[data-testid="goal-chat-delete-session"]').trigger('click')
    await flushPromises()

    expect(api.del).toHaveBeenCalledWith('/goals/4/coordinator/sessions/2')
    expect(store.items['goal-coordinator-2']).toBeUndefined()
    expect(wrapper.find('[data-window-id="goal-coordinator-2"]').exists()).toBe(false)
    expect(sessionItem(wrapper, 2).exists()).toBe(false)
    // 删除后重新拉取会话列表
    const sessionGetCallsAfter = vi
      .mocked(api.get)
      .mock.calls.filter((c) => String(c[0]) === '/goals/4/coordinator/sessions').length
    expect(sessionGetCallsAfter).toBeGreaterThan(sessionGetCallsBefore)
    // 默认窗口仍在
    expect(store.items['goal-coordinator']).toBeTruthy()
    wrapper.unmount()
  })

  it('两个会话窗口并排存在且消息互不串台；向非默认窗口发送只带该会话的 session_id', async () => {
    mockApi({
      sessions: () => [
        defaultSession({ title: '默认会话' }),
        session({ id: 2, title: '会话 A', is_default: false }),
      ],
      history: (url) => {
        if (url === '/goals/4/coordinator/messages?session_id=2') {
          return {
            messages: [{ id: 21, role: 'assistant', content: '这是 A 会话的消息', tools: [], created_at: '2026-12-23 11:00:00' }],
            notices: [],
            agent_ready: true,
          }
        }
        return {
          messages: [{ id: 1, role: 'assistant', content: '这是默认会话的消息', tools: [], created_at: '2026-12-23 10:00:00' }],
          notices: [],
          agent_ready: true,
        }
      },
    })
    const wrapper = await mountView()
    await flushPromises()

    await sessionItem(wrapper, 2).find('[data-testid="goal-chat-session-open"]').trigger('click')
    await flushPromises()

    const store = useWindowsStore()
    expect(store.items['goal-coordinator']).toBeTruthy()
    expect(store.items['goal-coordinator-2']).toBeTruthy()
    const winA = wrapper.find('[data-window-id="goal-coordinator-2"]')
    const winDefault = wrapper.find('[data-window-id="goal-coordinator"]')
    expect(winA.exists()).toBe(true)
    expect(winDefault.exists()).toBe(true)

    // A 窗口只显示 A 的消息；默认窗口只显示默认会话的消息
    expect(winA.find('[data-testid="goal-chat-thread"]').text()).toContain('这是 A 会话的消息')
    expect(winA.find('[data-testid="goal-chat-thread"]').text()).not.toContain('这是默认会话的消息')
    expect(winDefault.find('[data-testid="goal-chat-thread"]').text()).toContain('这是默认会话的消息')
    expect(winDefault.find('[data-testid="goal-chat-thread"]').text()).not.toContain('这是 A 会话的消息')

    // 向 A 窗口发送：只请求 A 的 session_id
    await winA.find('[data-testid="goal-chat-input"]').setValue('给 A 的问题')
    await winA.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    expect(streamRequest).toHaveBeenCalledTimes(1)
    const [path, body] = vi.mocked(streamRequest).mock.calls[0] as any[]
    expect(path).toBe('/goals/4/coordinator/messages/stream?session_id=2')
    expect(body).toEqual({ text: '给 A 的问题' })

    // 向默认窗口发送：缺省 session_id（后端按默认会话处理）
    await winDefault.find('[data-testid="goal-chat-input"]').setValue('给默认会话的问题')
    await winDefault.find('[data-testid="goal-chat-send"]').trigger('click')
    await flushPromises()
    expect(streamRequest).toHaveBeenCalledTimes(2)
    const [defaultPath, defaultBody] = vi.mocked(streamRequest).mock.calls[1] as any[]
    expect(defaultPath).toBe('/goals/4/coordinator/messages/stream')
    expect(defaultBody).toEqual({ text: '给默认会话的问题' })
    wrapper.unmount()
  })

  it('每个会话窗口最小化后各自出现在顶栏图标并可分别恢复', async () => {
    mockApi({
      sessions: () => [defaultSession(), session({ id: 2, title: '会话 A', is_default: false })],
    })
    const wrapper = await mountView()
    await flushPromises()

    await sessionItem(wrapper, 2).find('[data-testid="goal-chat-session-open"]').trigger('click')
    await flushPromises()
    const store = useWindowsStore()
    store.minimize('goal-coordinator')
    store.minimize('goal-coordinator-2')
    expect(store.items['goal-coordinator'].minimized).toBe(true)
    expect(store.items['goal-coordinator-2'].minimized).toBe(true)
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-window-id="goal-coordinator"]').exists()).toBe(false)
    expect(wrapper.find('[data-window-id="goal-coordinator-2"]').exists()).toBe(false)

    store.restore('goal-coordinator-2')
    await flushPromises()
    expect(store.items['goal-coordinator-2'].minimized).toBe(false)
    expect(wrapper.find('[data-window-id="goal-coordinator-2"]').exists()).toBe(true)
    expect(store.items['goal-coordinator'].minimized).toBe(true)
    wrapper.unmount()
  })

  it('会话列表每 10 秒刷新一次且页面隐藏时跳过；仅更新列表数据，不重新拉取对话消息', async () => {
    // 会话列表 10s 轮询由 usePolling（setTimeout 链）驱动
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] })
    let version = 1
    mockApi({
      sessions: () =>
        version === 1
          ? [defaultSession({ last_message_preview: '旧预览' })]
          : [defaultSession({ last_message_preview: '新预览', message_count: 5 })],
    })
    const wrapper = await mountView()
    await flushPromises()

    const sessionCalls = () =>
      vi.mocked(api.get).mock.calls.filter((c) => String(c[0]) === '/goals/4/coordinator/sessions').length
    const messageCalls = () =>
      vi.mocked(api.get).mock.calls.filter((c) => String(c[0]).startsWith('/goals/4/coordinator/messages')).length
    expect(sessionCalls()).toBe(1)
    // 初始加载：面板拉取一次对话历史
    expect(messageCalls()).toBe(1)
    expect(sessionItem(wrapper, 1).find('[data-testid="goal-chat-session-preview"]').text()).toBe('旧预览')

    // 关闭对话窗口（卸载面板、停止面板自身的 5 秒刷新），单独观察会话列表轮询
    useWindowsStore().setOpen('goal-coordinator', false)
    await flushPromises()

    // 未到 10 秒不刷新
    vi.advanceTimersByTime(9999)
    await flushPromises()
    expect(sessionCalls()).toBe(1)

    // 页面隐藏：跳过会话列表刷新
    const hiddenSpy = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
    version = 2
    vi.advanceTimersByTime(1)
    await flushPromises()
    expect(sessionCalls()).toBe(1)
    hiddenSpy.mockRestore()

    // 页面可见：下一个 10 秒周期刷新会话列表（只更新列表，不重拉消息）
    vi.advanceTimersByTime(9999)
    await flushPromises()
    expect(sessionCalls()).toBe(1)
    vi.advanceTimersByTime(1)
    await flushPromises()
    expect(sessionCalls()).toBe(2)
    expect(messageCalls()).toBe(1)
    expect(sessionItem(wrapper, 1).find('[data-testid="goal-chat-session-preview"]').text()).toBe('新预览')
    expect(sessionItem(wrapper, 1).find('[data-testid="goal-chat-session-count"]').text()).toContain('5')
    wrapper.unmount()
  })

  it('离开目标页注销全部会话窗口，回到默认会话时重新打开 goal-coordinator', async () => {
    mockApi({
      sessions: () => [defaultSession(), session({ id: 2, title: '会话 A', is_default: false })],
    })
    const wrapper = await mountView()
    await flushPromises()
    await sessionItem(wrapper, 2).find('[data-testid="goal-chat-session-open"]').trigger('click')
    await flushPromises()
    const store = useWindowsStore()
    expect(store.items['goal-coordinator']).toBeTruthy()
    expect(store.items['goal-coordinator-2']).toBeTruthy()

    wrapper.unmount()
    expect(store.items['goal-coordinator']).toBeUndefined()
    expect(store.items['goal-coordinator-2']).toBeUndefined()

    // 重新挂载：再次 GET sessions 并打开默认会话窗口
    const again = await mountView()
    await flushPromises()
    expect(store.items['goal-coordinator']).toBeTruthy()
    expect(store.items['goal-coordinator'].open).toBe(true)
    expect(store.items['goal-coordinator-2']).toBeUndefined()
    expect(again.find('[data-testid="goal-chat-session"]').exists()).toBe(true)
    again.unmount()
  })

  it('会话列表加载失败显示错误与重新加载按钮，点击后恢复列表且不残留占位会话', async () => {
    let fail = true
    const real = [defaultSession({ message_count: 2 })]
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4') return Promise.resolve(goalDetail())
      if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
      if (url === '/goals/4/coordinator/sessions') {
        if (fail) return Promise.reject(new Error('会话服务 503'))
        return Promise.resolve({ sessions: real.slice(), active: {} })
      }
      if (url.startsWith('/goals/4/coordinator/messages')) return Promise.resolve({ messages: [], notices: [], agent_ready: true })
      if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = await mountView()
    await flushPromises()

    // 失败态：显示错误与「重新加载」按钮；失败时仍保证默认会话占位可用
    const errBox = wrapper.find('[data-testid="goal-chat-sessions-error"]')
    expect(errBox.exists()).toBe(true)
    expect(errBox.text()).toContain('会话列表加载失败：会话服务 503')
    const reload = wrapper.find('[data-testid="goal-chat-sessions-reload"]')
    expect(reload.exists()).toBe(true)
    expect(reload.text()).toBe('重新加载')
    expect(wrapper.findAll('[data-testid="goal-chat-session"]')).toHaveLength(1)

    // 点击重新加载：请求成功后错误消失、列表渲染真实会话
    fail = false
    await reload.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="goal-chat-sessions-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="goal-chat-session"]')).toHaveLength(1)
    expect(wrapper.find('[data-testid="goal-chat-session"]').text()).toContain('与协调者对话')
    wrapper.unmount()
  })
})
