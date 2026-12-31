import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

const route = reactive({
  path: '/ops',
  params: {} as Record<string, string>,
  meta: { title: '运维平台' } as Record<string, any>,
})
const pushMock = vi.fn()

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: pushMock }),
}))

import { api, getOpsGpuHours, getOpsGpuLive, getOpsUsage } from '../src/api/client'
import App from '../src/App.vue'
import OpsView from '../src/views/OpsView.vue'
import { useAuthStore } from '../src/stores/auth'

const CATEGORIES = [
  { key: 'strategy', label: '战略与规划' },
  { key: 'dispatch', label: '实验调度' },
  { key: 'experiment', label: '实验执行' },
  { key: 'evaluation', label: '评估' },
  { key: 'breeding', label: '数据繁衍' },
  { key: 'system', label: '系统' },
]
const STATUSES = [
  { key: 'ok', label: '成功' },
  { key: 'error', label: '失败' },
  { key: 'info', label: '信息' },
]

function eventItem(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    firm_id: 1,
    project_id: 2,
    goal_id: 3,
    project_name: '声学项目',
    goal_name: '唤醒率目标',
    category: 'strategy',
    category_label: '战略与规划',
    action: 'strategy.generate',
    actor: 'model_expert',
    actor_label: '模型训练专家',
    status: 'ok',
    status_label: '成功',
    summary: '为目标「唤醒率目标」生成研究战略 v2',
    detail: { version: 2, model: 'demo' },
    created_at: '2026-12-24 12:00:00',
    ...overrides,
  }
}

function eventList(overrides: Record<string, any> = {}): any {
  return {
    items: [eventItem()],
    total: 1,
    limit: 50,
    offset: 0,
    categories: CATEGORIES,
    statuses: STATUSES,
    ...overrides,
  }
}

function overviewData(overrides: Record<string, any> = {}): any {
  return {
    counts: {
      running_experiments: 2,
      active_goals: 5,
      running_breeding: 1,
      events_24h: 42,
      errors_24h: 3,
      ok_24h: 38,
      info_24h: 1,
    },
    categories: [
      { key: 'strategy', label: '战略与规划', count_24h: 10, error_count_24h: 2 },
      { key: 'dispatch', label: '实验调度', count_24h: 32, error_count_24h: 1 },
    ],
    recent_errors: [
      eventItem({ id: 9, status: 'error', status_label: '失败', category: 'evaluation', category_label: '评估', action: 'evaluation.run', summary: '评估任务执行失败', detail: { error: '超时' } }),
    ],
    recent_events: [eventItem({ id: 10, summary: '调度了新实验' })],
    server: {
      started_at: '2026-12-24 10:00:00',
      uptime_seconds: 5400,
      generated_at: '2026-12-24 11:30:00',
      tick_seconds: 1.5,
      sim_autostart: true,
    },
    background_jobs: [
      { kind: 'strategy', project_id: 2, goal_id: 3, running: true, elapsed_seconds: 65 },
    ],
    statuses: STATUSES,
    actors: { system: '系统', model_expert: '模型训练专家' },
    ...overrides,
  }
}

function mockGet(handler: (path: string) => any) {
  vi.mocked(api.get).mockImplementation((path: string) => {
    const res = handler(String(path))
    return (res && typeof res.then === 'function' ? res : Promise.resolve(res)) as any
  })
}

function eventCalls(): string[] {
  return vi.mocked(api.get).mock.calls.map((c) => String(c[0])).filter((p) => p.startsWith('/ops/events'))
}

function lastEventUrl(): string {
  const calls = eventCalls()
  return calls[calls.length - 1]
}

function queryOf(url: string): Record<string, string> {
  return Object.fromEntries(new URLSearchParams(url.split('?')[1] || '').entries())
}

function mountOps() {
  return mount(OpsView)
}

beforeEach(() => {
  vi.clearAllMocks()
  mockGet((path) => {
    if (path.startsWith('/ops/events')) return eventList()
    if (path === '/ops/overview') return overviewData()
    if (path === '/admin/audit') return { logs: [] }
    return {}
  })
})

afterEach(() => {
  vi.useRealTimers()
})

describe('OpsView 后台活动审计', () => {
  it('默认进入后台活动审计并请求 /ops/events，渲染行、总数、类别/状态与详情展开', async () => {
    mockGet((path) => {
      if (path.startsWith('/ops/events')) {
        return eventList({
          total: 123,
          offset: 0,
          items: [
            eventItem({ id: 1, detail: { version: 2, model: 'demo' } }),
            eventItem({
              id: 2,
              category: 'dispatch',
              category_label: '实验调度',
              action: 'dispatch.experiment',
              status: 'error',
              status_label: '失败',
              summary: '调度实验失败',
              detail: {},
            }),
          ],
        })
      }
      return {}
    })
    const wrapper = mountOps()
    await flushPromises()

    expect(wrapper.find('[data-testid="ops-tab-background"]').classes()).toContain('on')
    expect(eventCalls()[0]).toBe('/ops/events?limit=50&offset=0')

    const rows = wrapper.findAll('[data-testid="ops-event-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('2026-12-24 12:00:00')
    expect(rows[0].text()).toContain('战略与规划')
    expect(rows[0].text()).toContain('strategy.generate')
    expect(rows[0].text()).toContain('为目标「唤醒率目标」生成研究战略 v2')
    expect(rows[0].text()).toContain('模型训练专家')
    expect(rows[0].text()).toContain('项目：声学项目')
    expect(rows[0].text()).toContain('目标：唤醒率目标')

    const status1 = wrapper.find('[data-testid="ops-event-status-1"]')
    expect(status1.text()).toBe('成功')
    expect(status1.classes()).toContain('run')
    const status2 = wrapper.find('[data-testid="ops-event-status-2"]')
    expect(status2.text()).toBe('失败')
    expect(status2.classes()).toContain('fail')

    expect(wrapper.find('[data-testid="ops-total"]').text()).toBe('共 123 条 · 第 1-50 条')
    expect(wrapper.find('[data-testid="ops-page"]').text()).toBe('第 1 / 3 页')

    // 有 detail 才能展开；空 detail 显示 — 且无按钮
    expect(wrapper.find('[data-testid="ops-event-toggle-1"]').text()).toBe('展开')
    expect(wrapper.find('[data-testid="ops-event-toggle-2"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ops-event-detail"]').exists()).toBe(false)

    await wrapper.find('[data-testid="ops-event-toggle-1"]').trigger('click')
    const detail = wrapper.find('[data-testid="ops-event-detail"]')
    expect(detail.exists()).toBe(true)
    expect(detail.text()).toBe(JSON.stringify({ version: 2, model: 'demo' }, null, 2))
    expect(wrapper.find('[data-testid="ops-event-toggle-1"]').text()).toBe('收起')

    await wrapper.find('[data-testid="ops-event-toggle-1"]').trigger('click')
    expect(wrapper.find('[data-testid="ops-event-detail"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('类别/状态/项目 ID/目标 ID/关键词筛选拼接查询参数并重置 offset，重置清空条件', async () => {
    mockGet((path) => (path.startsWith('/ops/events') ? eventList({ total: 120, offset: 0 }) : {}))
    const wrapper = mountOps()
    await flushPromises()
    expect(lastEventUrl()).toBe('/ops/events?limit=50&offset=0')

    // 先翻到第二页，再筛选应从 offset=0 开始
    mockGet((path) => (path.startsWith('/ops/events') ? eventList({ total: 120, offset: 50 }) : {}))
    await wrapper.find('[data-testid="ops-next"]').trigger('click')
    await flushPromises()
    expect(queryOf(lastEventUrl()).offset).toBe('50')

    mockGet((path) => (path.startsWith('/ops/events') ? eventList({ total: 5 }) : {}))
    await wrapper.find('[data-testid="ops-filter-category"]').setValue('strategy')
    await flushPromises()
    expect(lastEventUrl()).toBe('/ops/events?category=strategy&limit=50&offset=0')

    await wrapper.find('[data-testid="ops-filter-status"]').setValue('error')
    await flushPromises()
    expect(queryOf(lastEventUrl())).toEqual({ category: 'strategy', status: 'error', limit: '50', offset: '0' })

    await wrapper.find('[data-testid="ops-filter-project"]').setValue('2')
    await wrapper.find('[data-testid="ops-filter-goal"]').setValue('3')
    await wrapper.find('[data-testid="ops-filter-q"]').setValue('战略 生成')
    await wrapper.find('[data-testid="ops-search"]').trigger('click')
    await flushPromises()
    expect(queryOf(lastEventUrl())).toEqual({
      category: 'strategy',
      status: 'error',
      project_id: '2',
      goal_id: '3',
      q: '战略 生成',
      limit: '50',
      offset: '0',
    })

    await wrapper.find('[data-testid="ops-filter-project"]').setValue('')
    await wrapper.find('[data-testid="ops-filter-goal"]').setValue('')
    await wrapper.find('[data-testid="ops-filter-q"]').setValue('')
    await wrapper.find('[data-testid="ops-search"]').trigger('click')
    await flushPromises()
    expect(lastEventUrl()).toBe('/ops/events?category=strategy&status=error&limit=50&offset=0')

    await wrapper.find('[data-testid="ops-reset"]').trigger('click')
    await flushPromises()
    expect(lastEventUrl()).toBe('/ops/events?limit=50&offset=0')
    expect((wrapper.find('[data-testid="ops-filter-category"]').element as HTMLSelectElement).value).toBe('')
    expect((wrapper.find('[data-testid="ops-filter-status"]').element as HTMLSelectElement).value).toBe('')
    expect((wrapper.find('[data-testid="ops-filter-project"]').element as HTMLInputElement).value).toBe('')
    expect((wrapper.find('[data-testid="ops-filter-goal"]').element as HTMLInputElement).value).toBe('')
    expect((wrapper.find('[data-testid="ops-filter-q"]').element as HTMLInputElement).value).toBe('')
    wrapper.unmount()
  })

  it('分页 next/prev 正确构造 offset 并按边界禁用', async () => {
    mockGet((path) => (path.startsWith('/ops/events') ? eventList({ total: 120, offset: 0 }) : {}))
    const wrapper = mountOps()
    await flushPromises()

    const prev = () => wrapper.find('[data-testid="ops-prev"]')
    const next = () => wrapper.find('[data-testid="ops-next"]')
    expect(prev().attributes('disabled')).toBeDefined()
    expect(next().attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="ops-total"]').text()).toBe('共 120 条 · 第 1-50 条')

    await next().trigger('click')
    await flushPromises()
    expect(queryOf(lastEventUrl()).offset).toBe('50')
    expect(wrapper.find('[data-testid="ops-page"]').text()).toBe('第 2 / 3 页')
    expect(wrapper.find('[data-testid="ops-total"]').text()).toBe('共 120 条 · 第 51-100 条')
    expect(prev().attributes('disabled')).toBeUndefined()
    expect(next().attributes('disabled')).toBeUndefined()

    await next().trigger('click')
    await flushPromises()
    expect(queryOf(lastEventUrl()).offset).toBe('100')
    expect(wrapper.find('[data-testid="ops-total"]').text()).toBe('共 120 条 · 第 101-120 条')
    expect(next().attributes('disabled')).toBeDefined()

    await prev().trigger('click')
    await flushPromises()
    expect(queryOf(lastEventUrl()).offset).toBe('50')
    expect(wrapper.find('[data-testid="ops-page"]').text()).toBe('第 2 / 3 页')
    wrapper.unmount()
  })

  it('自动刷新按 15 秒重载当前筛选与 offset，卸载后清理定时器', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] })
    mockGet((path) => (path.startsWith('/ops/events') ? eventList({ total: 120, offset: 0 }) : {}))
    const wrapper = mountOps()
    await flushPromises()
    expect(eventCalls()).toHaveLength(1)

    await wrapper.find('[data-testid="ops-filter-q"]').setValue('战略')
    await wrapper.find('[data-testid="ops-search"]').trigger('click')
    await flushPromises()
    mockGet((path) => (path.startsWith('/ops/events') ? eventList({ total: 120, offset: 50 }) : {}))
    await wrapper.find('[data-testid="ops-next"]').trigger('click')
    await flushPromises()
    const before = eventCalls().length
    expect(queryOf(lastEventUrl())).toMatchObject({ q: '战略', offset: '50' })

    await wrapper.find('[data-testid="ops-auto-refresh"]').setValue(true)
    vi.advanceTimersByTime(14999)
    await flushPromises()
    expect(eventCalls()).toHaveLength(before)

    vi.advanceTimersByTime(1)
    await flushPromises()
    expect(eventCalls()).toHaveLength(before + 1)
    expect(queryOf(lastEventUrl())).toMatchObject({ q: '战略', offset: '50' })

    vi.advanceTimersByTime(15000)
    await flushPromises()
    expect(eventCalls()).toHaveLength(before + 2)

    wrapper.unmount()
    vi.advanceTimersByTime(60000)
    await flushPromises()
    expect(eventCalls()).toHaveLength(before + 2)
  })

  it('忽略过期的活动列表响应（竞态保护）', async () => {
    let resolveFirst: (v: any) => void = () => {}
    const first = new Promise((resolve) => {
      resolveFirst = resolve
    })
    let call = 0
    mockGet((path) => {
      if (path === '/ops/overview') return overviewData()
      if (!path.startsWith('/ops/events')) return {}
      call += 1
      if (call === 1) return first
      return eventList({ items: [eventItem({ id: 22, summary: '第二次请求的结果' })], total: 1 })
    })
    const wrapper = mountOps()
    await flushPromises()

    // 第一次请求未返回时切到概览再切回，触发第二次活动列表请求
    await wrapper.find('[data-testid="ops-tab-overview"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="ops-tab-background"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ops-events-table"]').text()).toContain('第二次请求的结果')

    resolveFirst(eventList({ items: [eventItem({ id: 11, summary: '过期的第一次结果' })], total: 1 }))
    await flushPromises()
    expect(wrapper.find('[data-testid="ops-events-table"]').text()).toContain('第二次请求的结果')
    expect(wrapper.find('[data-testid="ops-events-table"]').text()).not.toContain('过期的第一次结果')
    wrapper.unmount()
  })

  it('加载失败时展示错误信息；403 显示管理员权限提示', async () => {
    const err: any = new Error('需要管理员权限')
    err.status = 403
    mockGet(() => Promise.reject(err))
    const forbidden = mountOps()
    await flushPromises()
    const box = forbidden.find('[data-testid="ops-error"]')
    expect(box.exists()).toBe(true)
    expect(box.text()).toContain('需要管理员权限')
    expect(box.text()).toContain('仅企业管理员或平台管理员')
    forbidden.unmount()

    mockGet((path) => (path.startsWith('/ops/events') ? Promise.reject(new Error('服务暂时不可用')) : {}))
    const failed = mountOps()
    await flushPromises()
    expect(failed.find('[data-testid="ops-error"]').text()).toBe('服务暂时不可用')
    failed.unmount()
  })

  it('无数据时显示空状态', async () => {
    mockGet((path) => (path.startsWith('/ops/events') ? eventList({ items: [], total: 0 }) : {}))
    const wrapper = mountOps()
    await flushPromises()
    expect(wrapper.find('[data-testid="ops-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="ops-events-table"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ops-total"]').text()).toBe('共 0 条 · 第 0-0 条')
    expect(wrapper.find('[data-testid="ops-prev"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="ops-next"]').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('自动刷新在筛选请求在途时再次触发，旧筛选响应晚到不覆盖最新筛选结果', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] })
    mockGet((path) => (path.startsWith('/ops/events') ? eventList({ total: 120, offset: 0 }) : {}))
    const wrapper = mountOps()
    await flushPromises()
    expect(eventCalls()).toHaveLength(1)

    // 开启自动刷新
    await wrapper.find('[data-testid="ops-auto-refresh"]').setValue(true)

    // 第一次筛选请求挂起（模拟慢响应），随后自动刷新触发第二次请求
    let resolveSlow: (v: any) => void = () => {}
    const slow = new Promise((resolve) => { resolveSlow = resolve })
    let seq = 0
    mockGet((path) => {
      if (!path.startsWith('/ops/events')) return {}
      seq += 1
      if (seq === 1) return slow
      return eventList({ items: [eventItem({ id: 77, summary: '自动刷新后的新结果' })], total: 1 })
    })

    await wrapper.find('[data-testid="ops-filter-q"]').setValue('条件一')
    await wrapper.find('[data-testid="ops-search"]').trigger('click')
    expect(seq).toBe(1)
    expect(queryOf(lastEventUrl())).toMatchObject({ q: '条件一', offset: '0' })

    // 15 秒后自动刷新触发，基于当前筛选条件重新请求并返回
    vi.advanceTimersByTime(15000)
    await flushPromises()
    expect(seq).toBe(2)
    expect(queryOf(lastEventUrl())).toMatchObject({ q: '条件一', offset: '0' })
    expect(wrapper.find('[data-testid="ops-events-table"]').text()).toContain('自动刷新后的新结果')

    // 旧的慢响应晚到，不应覆盖自动刷新得到的新结果
    resolveSlow(eventList({ items: [eventItem({ id: 55, summary: '过期旧结果' })], total: 120 }))
    await flushPromises()
    expect(wrapper.find('[data-testid="ops-events-table"]').text()).toContain('自动刷新后的新结果')
    expect(wrapper.find('[data-testid="ops-events-table"]').text()).not.toContain('过期旧结果')
    wrapper.unmount()
  })
})

describe('OpsView 运维概览', () => {
  it('切换到运维概览请求 /ops/overview 并渲染统计、服务信息、类别统计、后台任务与最近失败', async () => {
    const wrapper = mountOps()
    await flushPromises()
    expect(vi.mocked(api.get)).not.toHaveBeenCalledWith('/ops/overview')

    await wrapper.find('[data-testid="ops-tab-overview"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="ops-tab-overview"]').classes()).toContain('on')
    expect(wrapper.find('[data-testid="ops-tab-background"]').classes()).not.toContain('on')
    expect(vi.mocked(api.get)).toHaveBeenCalledWith('/ops/overview')

    expect(wrapper.find('[data-testid="ops-count-running-experiments"]').text()).toBe('2')
    expect(wrapper.find('[data-testid="ops-count-active-goals"]').text()).toBe('5')
    expect(wrapper.find('[data-testid="ops-count-running-breeding"]').text()).toBe('1')
    expect(wrapper.find('[data-testid="ops-count-events-24h"]').text()).toBe('42')
    expect(wrapper.find('[data-testid="ops-count-errors-24h"]').text()).toBe('3')

    const server = wrapper.find('[data-testid="ops-server-info"]')
    expect(server.text()).toContain('2026-12-24 10:00:00')
    expect(server.text()).toContain('1 小时 30 分')
    expect(server.text()).toContain('1.5 秒')
    expect(server.text()).toContain('开启')
    expect(wrapper.find('[data-testid="ops-server-uptime"]').text()).toBe('1 小时 30 分')

    const catTable = wrapper.find('[data-testid="ops-category-counts"]')
    expect(wrapper.find('[data-testid="ops-category-row-strategy"]').text()).toContain('战略与规划')
    expect(wrapper.find('[data-testid="ops-category-row-strategy"]').text()).toContain('10')
    expect(wrapper.find('[data-testid="ops-category-row-dispatch"]').text()).toContain('32')
    expect(catTable.text()).toContain('失败数')

    const jobs = wrapper.find('[data-testid="ops-background-jobs"]')
    expect(jobs.text()).toContain('战略生成')
    expect(jobs.text()).toContain('运行中')
    expect(jobs.text()).toContain('1 分 5 秒')

    const recentErrors = wrapper.find('[data-testid="ops-recent-errors"]')
    expect(recentErrors.text()).toContain('评估任务执行失败')
    expect(recentErrors.text()).toContain('评估')
    expect(wrapper.find('[data-testid="ops-recent-events"]').text()).toContain('调度了新实验')

    // 切回后台活动审计会重新加载列表
    const before = eventCalls().length
    await wrapper.find('[data-testid="ops-tab-background"]').trigger('click')
    await flushPromises()
    expect(eventCalls().length).toBe(before + 1)
    wrapper.unmount()
  })

  it('概览加载失败时展示错误', async () => {
    mockGet((path) => {
      if (path.startsWith('/ops/events')) return eventList()
      if (path === '/ops/overview') return Promise.reject(new Error('概览加载失败'))
      return {}
    })
    const wrapper = mountOps()
    await flushPromises()
    await wrapper.find('[data-testid="ops-tab-overview"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ops-overview-error"]').text()).toBe('概览加载失败')
    wrapper.unmount()
  })
})

describe('OpsView 操作审计', () => {
  it('切换到操作审计请求 /admin/audit 并支持前端搜索过滤', async () => {
    const logs = [
      { id: 1, action: 'project.create', detail: { name: '声学项目' }, created_at: '2026-12-24 10:00:00' },
      { id: 2, action: 'goal.update', detail: '调整目标阈值', created_at: '2026-12-24 11:00:00' },
      { id: 3, action: 'member.invite', detail: { email: 'a@example.com' }, created_at: '2026-12-23 09:00:00' },
    ]
    mockGet((path) => {
      if (path.startsWith('/ops/events')) return eventList()
      if (path === '/admin/audit') return { logs }
      return {}
    })
    const wrapper = mountOps()
    await flushPromises()

    await wrapper.find('[data-testid="ops-tab-audit"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ops-tab-audit"]').classes()).toContain('on')
    expect(vi.mocked(api.get)).toHaveBeenCalledWith('/admin/audit')
    expect(wrapper.findAll('[data-testid="ops-audit-row"]')).toHaveLength(3)
    expect(wrapper.find('[data-testid="ops-audit-count"]').text()).toBe('共 3 条 · 最近 100 条')
    expect(wrapper.find('[data-testid="ops-audit-table"]').text()).toContain('调整目标阈值')

    const search = wrapper.find('[data-testid="ops-audit-search"]')
    await search.setValue('GOAL')
    expect(wrapper.findAll('[data-testid="ops-audit-row"]')).toHaveLength(1)
    expect(wrapper.find('[data-testid="ops-audit-table"]').text()).toContain('goal.update')
    expect(wrapper.find('[data-testid="ops-audit-count"]').text()).toBe('共 1 条 · 最近 100 条')

    await search.setValue('声学')
    expect(wrapper.findAll('[data-testid="ops-audit-row"]')).toHaveLength(1)
    expect(wrapper.find('[data-testid="ops-audit-table"]').text()).toContain('project.create')

    await search.setValue('2026-12-23')
    expect(wrapper.findAll('[data-testid="ops-audit-row"]')).toHaveLength(1)
    expect(wrapper.find('[data-testid="ops-audit-table"]').text()).toContain('member.invite')

    await search.setValue('不存在的关键字')
    expect(wrapper.findAll('[data-testid="ops-audit-row"]')).toHaveLength(0)
    expect(wrapper.find('[data-testid="ops-audit-empty"]').exists()).toBe(true)

    await search.setValue('')
    expect(wrapper.findAll('[data-testid="ops-audit-row"]')).toHaveLength(3)
    wrapper.unmount()
  })

  it('操作审计无记录时显示空状态', async () => {
    mockGet((path) => {
      if (path.startsWith('/ops/events')) return eventList()
      if (path === '/admin/audit') return { logs: [] }
      return {}
    })
    const wrapper = mountOps()
    await flushPromises()
    await wrapper.find('[data-testid="ops-tab-audit"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ops-audit-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="ops-audit-table"]').exists()).toBe(false)
    wrapper.unmount()
  })
})

describe('App 运维平台菜单', () => {
  function user(overrides: Record<string, any> = {}): any {
    return {
      id: 1,
      name: '测试用户',
      email: 'u@example.com',
      role: 'firm_admin',
      firm_id: 1,
      firm_name: '测试企业',
      is_admin: true,
      is_platform_admin: false,
      ...overrides,
    }
  }

  function mountApp(u: any) {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = u
    return mount(App, {
      global: {
        plugins: [pinia],
        stubs: { 'router-view': true, AgentSettings: true, 'el-select': true, 'el-option': true },
      },
    })
  }

  beforeEach(() => {
    route.path = '/ops'
    pushMock.mockReset()
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }))
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('企业管理员看到运维平台与账号管理，点击进入 /ops 且高亮', async () => {
    const wrapper = mountApp(user())
    await flushPromises()
    const ops = wrapper.find('[data-testid="nav-ops"]')
    expect(ops.exists()).toBe(true)
    expect(ops.text()).toContain('运维平台')
    expect(wrapper.find('[data-testid="nav-admin"]').exists()).toBe(true)
    expect(ops.classes()).toContain('on')

    await ops.trigger('click')
    await flushPromises()
    expect(pushMock).toHaveBeenCalledWith('/ops')
    wrapper.unmount()
  })

  it('平台管理员看到运维平台与账号管理', async () => {
    const wrapper = mountApp(user({ role: 'platform_admin', is_platform_admin: true }))
    await flushPromises()
    expect(wrapper.find('[data-testid="nav-ops"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="nav-admin"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('普通成员看不到运维平台', async () => {
    route.path = '/'
    const wrapper = mountApp(user({ role: 'member', is_admin: false, is_platform_admin: false }))
    await flushPromises()
    expect(wrapper.find('[data-testid="nav-ops"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="nav-admin"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="nav-overview"]').exists()).toBe(true)
    wrapper.unmount()
  })
})


describe('OpsView 用量与成本', () => {
  function usageAgg(overrides: Record<string, any> = {}): any {
    return {
      pricing_version: '2026-12-25a',
      totals: {
        requests: 12, prompt_tokens: 1000, completion_tokens: 400, reasoning_tokens: 100,
        total_tokens: 1500, input_cost: 0.01, output_cost: 0.02, total_cost: 0.03, estimated_requests: 1,
        ...(overrides.totals || {}),
      },
      groups: overrides.groups || [
        { model: 'deepseek-chat', requests: 8, prompt_tokens: 800, completion_tokens: 300, reasoning_tokens: 0, total_tokens: 1100, input_cost: 0.005, output_cost: 0.01, total_cost: 0.015, estimated_requests: 0 },
        { model: 'qwen-plus', requests: 4, prompt_tokens: 200, completion_tokens: 100, reasoning_tokens: 100, total_tokens: 400, input_cost: 0.005, output_cost: 0.01, total_cost: 0.015, estimated_requests: 1 },
      ],
    }
  }

  it('切换到用量与成本页签请求 /ops/usage，渲染汇总与按模型明细', async () => {
    vi.mocked(getOpsUsage).mockResolvedValue(usageAgg())
    const wrapper = mountOps()
    await flushPromises()
    await wrapper.find('[data-testid="ops-tab-usage"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="ops-tab-usage"]').classes()).toContain('on')
    expect(getOpsUsage).toHaveBeenCalledTimes(1)
    const q = vi.mocked(getOpsUsage).mock.calls[0][0] as any
    expect(q.group_by).toBe('model')
    expect(typeof q.since).toBe('string')

    expect(wrapper.find('[data-testid="ops-usage-requests"]').text()).toBe('12')
    expect(wrapper.find('[data-testid="ops-usage-tokens"]').text()).toBe('1500')
    expect(wrapper.find('[data-testid="ops-usage-cost"]').text()).toBe('$0.0300')
    expect(wrapper.find('[data-testid="ops-usage-pricing"]').text()).toContain('2026-12-25a')
    const rows = wrapper.findAll('[data-testid="ops-usage-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('deepseek-chat')
    expect(rows[1].text()).toContain('qwen-plus')
  })

  it('切换分组与时间范围重新请求，重置恢复默认', async () => {
    vi.mocked(getOpsUsage).mockResolvedValue(usageAgg({
      groups: [{ scope_type: 'coordinator', requests: 3, prompt_tokens: 10, completion_tokens: 5, reasoning_tokens: 0, total_tokens: 15, input_cost: 0.001, output_cost: 0.001, total_cost: 0.002, estimated_requests: 0 }],
    }))
    const wrapper = mountOps()
    await flushPromises()
    await wrapper.find('[data-testid="ops-tab-usage"]').trigger('click')
    await flushPromises()

    await wrapper.find('[data-testid="ops-usage-group"]').setValue('scope_type')
    await flushPromises()
    expect((vi.mocked(getOpsUsage).mock.calls.at(-1) as any)[0].group_by).toBe('scope_type')
    expect(wrapper.findAll('[data-testid="ops-usage-row"]')[0].text()).toContain('协调者')

    await wrapper.find('[data-testid="ops-usage-range"]').setValue('all')
    await flushPromises()
    expect((vi.mocked(getOpsUsage).mock.calls.at(-1) as any)[0].since).toBeUndefined()

    await wrapper.find('[data-testid="ops-usage-reset"]').trigger('click')
    await flushPromises()
    const last = (vi.mocked(getOpsUsage).mock.calls.at(-1) as any)[0]
    expect(last.group_by).toBe('model')
    expect(typeof last.since).toBe('string')
  })

  it('请求失败显示错误信息', async () => {
    vi.mocked(getOpsUsage).mockRejectedValue(new Error('需要管理员权限'))
    const wrapper = mountOps()
    await flushPromises()
    await wrapper.find('[data-testid="ops-tab-usage"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ops-usage-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="ops-usage-error"]').text()).toContain('需要管理员权限')
  })
})


describe('OpsView GPU 统计', () => {
  function gpuLiveResp() {
    return {
      envs: [{
        env_id: 1, env_name: 'A100 训练机', ok: true, error: '', checked_at: '2026-01-01T00:00:00Z',
        gpus: [{ index: 0, name: 'NVIDIA A100', utilization_gpu: 87, memory_used_mb: 21500, memory_total_mb: 81920, memory_used_pct: 26.2 }],
        summary: { count: 1, avg_utilization: 87, max_utilization: 87, memory_used_mb: 21500, memory_total_mb: 81920, memory_used_pct: 26.2 },
      }],
    } as any
  }

  function gpuHoursResp(overrides: Record<string, any> = {}) {
    return {
      group_by: 'day',
      since: null,
      until: null,
      totals: { gpu_hours: 6.5, experiments: 3, gpus: 4, running_experiments: 1, running_gpus: 1, ...(overrides.totals || {}) },
      groups: overrides.groups || [
        { bucket: '2026-01-10', label: '2026-01-10', gpu_hours: 5, experiments: 2, gpus: 3 },
        { bucket: '2026-01-11', label: '2026-01-11', gpu_hours: 1.5, experiments: 1, gpus: 1 },
      ],
    } as any
  }

  it('切换到 GPU 统计页签请求实时利用率与 GPU·小时并渲染', async () => {
    vi.mocked(getOpsGpuLive).mockResolvedValue(gpuLiveResp())
    vi.mocked(getOpsGpuHours).mockResolvedValue(gpuHoursResp())
    const wrapper = mountOps()
    await flushPromises()
    await wrapper.find('[data-testid="ops-tab-gpu"]').trigger('click')
    await flushPromises()

    expect(getOpsGpuLive).toHaveBeenCalledTimes(1)
    expect(getOpsGpuHours).toHaveBeenCalledTimes(1)
    expect((vi.mocked(getOpsGpuHours).mock.calls[0][0] as any).group_by).toBe('day')

    expect(wrapper.find('[data-testid="ops-gpu-env"]').text()).toContain('A100 训练机')
    expect(wrapper.find('[data-testid="ops-gpu-row"]').text()).toContain('87%')
    expect(wrapper.find('[data-testid="ops-gpu-hours-value"]').text()).toBe('6.5')
    expect(wrapper.find('[data-testid="ops-gpu-hours-running"]').text()).toBe('1 / 1')
    const rows = wrapper.findAll('[data-testid="ops-gpu-hours-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('2026-01-10')
  })

  it('切换分组维度重新请求 GPU·小时', async () => {
    vi.mocked(getOpsGpuLive).mockResolvedValue({ envs: [] } as any)
    vi.mocked(getOpsGpuHours).mockResolvedValue(gpuHoursResp({
      groups: [{ bucket: '1', label: 'GPU 项目', gpu_hours: 6.5, experiments: 3, gpus: 4 }],
    }))
    const wrapper = mountOps()
    await flushPromises()
    await wrapper.find('[data-testid="ops-tab-gpu"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="ops-gpu-group"]').setValue('project')
    await flushPromises()
    expect((vi.mocked(getOpsGpuHours).mock.calls.at(-1) as any)[0].group_by).toBe('project')
    expect(wrapper.findAll('[data-testid="ops-gpu-hours-row"]')[0].text()).toContain('GPU 项目')
    expect(wrapper.find('[data-testid="ops-gpu-live-empty"]').exists()).toBe(true)
  })

  it('请求失败显示错误信息', async () => {
    vi.mocked(getOpsGpuLive).mockRejectedValue(new Error('需要管理员权限'))
    vi.mocked(getOpsGpuHours).mockRejectedValue(new Error('需要管理员权限'))
    const wrapper = mountOps()
    await flushPromises()
    await wrapper.find('[data-testid="ops-tab-gpu"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ops-gpu-live-error"]').text()).toContain('需要管理员权限')
    expect(wrapper.find('[data-testid="ops-gpu-hours-error"]').text()).toContain('需要管理员权限')
  })
})
