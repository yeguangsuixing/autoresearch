import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

vi.mock('../src/api/client', async () =>
  (await import('./helpers/mockApiClient')).apiClientMock({
    getGoalHypotheses: vi.fn().mockResolvedValue({ hypotheses: [], counts: { total: 0, open: 0, testing: 0, supported: 0, refuted: 0, inconclusive: 0, dropped: 0 } }),
  }),
)

vi.mock('element-plus/es/components/message/index', async () => (await import('./helpers/elementPlusMessageMock')).elementPlusMessageMock())

vi.mock('element-plus/es/components/message-box/index', () => ({
  ElMessageBox: { confirm: vi.fn() },
}))

const route = reactive({ params: { id: '4' } as Record<string, string>, meta: { title: '研究详情' } as Record<string, any> })

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn() }),
}))

import { api } from '../src/api/client'
import ResearchView from '../src/views/ResearchView.vue'
import { useTopbarTitle } from '../src/composables/useTopbarTitle'
import { APP_TITLE, formatPageTitle, joinTitleParts } from '../src/utils/pageTitle'

function goalDetail(id = 4, overrides: Record<string, any> = {}): any {
  return {
    id,
    project_id: 7,
    project_name: 'CNN 手写数字分类',
    name: '提升准确率',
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
    mine: false,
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
  return { goal_id: goalId, mode: 'focus', hist_count: 0, live_count: 0, ghost_count: 0, node_count: 0, hidden_count: 0, nodes: [], edges: [] }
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
  'el-dialog': true,
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
}

function mockGoalApi(goal: any = goalDetail()) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4') return Promise.resolve(goal)
    if (url.startsWith('/goals/4/graph')) return Promise.resolve(graphData())
    if (url === '/goals/4/coordinator/messages') return Promise.resolve({ messages: [] })
    if (url === '/projects/7') return Promise.resolve({ id: 7, base_metrics: [] })
    return Promise.reject(new Error('unexpected ' + url))
  })
}

function setRect(el: Element, rect: Partial<DOMRect>) {
  const full = { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON: () => ({}), ...rect } as DOMRect
  el.getBoundingClientRect = () => full
}

beforeEach(() => {
  vi.clearAllMocks()
  route.params.id = '4'
  route.meta = { title: '研究详情' }
  setActivePinia(createPinia())
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  mockGoalApi()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('页面标题工具', () => {
  it('formatPageTitle / joinTitleParts 统一格式并过滤空值', () => {
    expect(formatPageTitle('全局总览')).toBe(`${APP_TITLE} - 全局总览`)
    expect(formatPageTitle('')).toBe(APP_TITLE)
    expect(formatPageTitle(null)).toBe(APP_TITLE)
    expect(joinTitleParts('CNN 手写数字分类', '提升准确率')).toBe('CNN 手写数字分类 - 提升准确率')
    expect(joinTitleParts('', '  ', null)).toBe('')
  })
})

describe('ResearchView 标签页标题与顶栏置顶标题', () => {
  it('加载目标后 document.title 为 项目名称 - 目标名称', async () => {
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(document.title).toBe(`${APP_TITLE} - CNN 手写数字分类 - 提升准确率`)
    wrapper.unmount()
  })

  it('目标字段缺失时回退到路由默认标题', async () => {
    mockGoalApi(goalDetail(4, { project_name: '', name: '' }))
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    expect(document.title).toBe(`${APP_TITLE} - 研究详情`)
    wrapper.unmount()
  })

  it('页内目标标题滚到顶栏下方时设置顶栏置顶标题，滚回顶部后清空，卸载时清理', async () => {
    const wrapper = mount(ResearchView, { global: { stubs } })
    await flushPromises()
    const { stickyTitle } = useTopbarTitle()
    expect(stickyTitle.value).toBe('')

    const el = wrapper.find('[data-testid="goal-title"]').element
    // 滚动后：目标标题完全滚到顶栏上方（bottom <= topbarBottom）
    setRect(el, { top: -40, bottom: -10, height: 30 })
    window.dispatchEvent(new Event('scroll'))
    await flushPromises()
    expect(stickyTitle.value).toBe('CNN 手写数字分类 - 提升准确率')

    // 滚回顶部：标题重新可见
    setRect(el, { top: 80, bottom: 120, height: 40 })
    window.dispatchEvent(new Event('scroll'))
    await flushPromises()
    expect(stickyTitle.value).toBe('')

    // 再次滚出后卸载页面，应清空共享状态
    setRect(el, { top: -40, bottom: -10, height: 30 })
    window.dispatchEvent(new Event('scroll'))
    await flushPromises()
    expect(stickyTitle.value).toBe('CNN 手写数字分类 - 提升准确率')
    wrapper.unmount()
    expect(stickyTitle.value).toBe('')
  })
})
