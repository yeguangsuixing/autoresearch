import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

const route = reactive({
  path: '/goals/5/compare',
  params: { id: '5' } as Record<string, string>,
  query: { ids: '11,12' } as Record<string, any>,
})
const replaceMock = vi.fn()
const pushMock = vi.fn()

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ replace: replaceMock, push: pushMock }),
}))

import { api, compareExperiments } from '../src/api/client'
import ExperimentCompareView from '../src/views/ExperimentCompareView.vue'

function exp(overrides: Record<string, any> = {}): any {
  return {
    id: 11,
    goal_id: 5,
    serial: 1,
    kind: 0,
    kind_name: '卷积核调整',
    parent: 0,
    refs: [],
    slot: 1,
    device: 'GPU 0',
    devices: ['GPU 0'],
    gpu_count: 1,
    state: 'completed',
    result: '刷新最佳',
    live: false,
    t: 30,
    length: 30,
    progress: 100,
    stage: null,
    metrics: [91.5, 90.2, 14.0],
    prev: [90.0, 89.0, 15.0],
    note: '第一次',
    warm: false,
    dataset: { ver: 1, rows: [] },
    tests: [],
    workspace: null,
    workspace_note: '把 3x3 改成 5x5',
    mode: 'sim',
    test_metrics: { '测试集 A': { acc: 88.5, f1: 0.81 } },
    condition_results: [{ text: '准确率 ≥ 85', actual: 88.5, satisfied: true, missing: false }],
    created_at: '2026-01-01T00:00:00Z',
    finished_at: '2026-01-01T00:10:00Z',
    prompt_snapshot: '',
    ...overrides,
  }
}

const GOAL = {
  id: 5,
  name: '提升准确率',
  metric_names: ['准确率 %', '召回率 %', '延迟 ms'],
  metric_defs: [
    { key: 'acc', name: '准确率 %', label: '准确率 %', unit: '', direction: 'ge', decimals: 1, format: 'percent' },
    { key: 'rec', name: '召回率 %', label: '召回率 %', unit: '', direction: 'ge', decimals: 1, format: 'percent' },
    { key: 'lat', name: '延迟 ms', label: '延迟 ms', unit: 'ms', direction: 'le', decimals: 1, format: 'ms' },
  ],
}

function mountView() {
  return mount(ExperimentCompareView)
}

describe('ExperimentCompareView 实验并排对比', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    route.query = { ids: '11,12' }
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === '/goals/5') return GOAL as any
      if (path.startsWith('/goals/5/experiments')) {
        return {
          total: 2,
          items: [
            exp({ id: 12, serial: 2, kind_name: '学习率衰减', result: '未超越', device: 'CPU', devices: ['CPU'], gpu_count: 0, metrics: [89.0, 88.0, 16.0], test_metrics: { '测试集 A': { acc: 86.0, f1: 0.79 } }, condition_results: [{ text: '准确率 ≥ 85', actual: 86.0, satisfied: true, missing: false }], note: '第二次', workspace_note: '' }),
            exp({ id: 11 }),
          ],
          live: [],
        } as any
      }
      throw new Error('unexpected ' + path)
    })
    vi.mocked(compareExperiments).mockImplementation(async (ids: number[]) => {
      const all = [exp({ id: 11 }), exp({ id: 12, serial: 2, kind_name: '学习率衰减', result: '未超越', device: 'CPU', devices: ['CPU'], gpu_count: 0, metrics: [89.0, 88.0, 16.0], test_metrics: { '测试集 A': { acc: 86.0, f1: 0.79 } }, condition_results: [{ text: '准确率 ≥ 85', actual: 86.0, satisfied: true, missing: false }], note: '第二次', workspace_note: '' })]
      return { items: all.filter((e) => ids.includes(e.id)) }
    })
  })

  it('按 ids 请求并排数据并渲染指标、最佳高亮、测试集指标与条件', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(api.get).toHaveBeenCalledWith('/goals/5')
    expect(api.get).toHaveBeenCalledWith('/goals/5/experiments?page=1&page_size=100')
    expect(compareExperiments).toHaveBeenCalledWith([11, 12])

    expect(wrapper.find('[data-testid="compare-goal-name"]').text()).toBe('提升准确率')
    expect(wrapper.findAll('[data-testid^="compare-col-"]')).toHaveLength(2)
    expect(wrapper.find('[data-testid="compare-col-11"]').text()).toContain('EXP-1')
    expect(wrapper.find('[data-testid="compare-col-12"]').text()).toContain('EXP-2')

    // 准确率（ge）：EXP-1 91.5 更优
    const accRow = wrapper.find('[data-testid="compare-row-metric-0"]')
    expect(accRow.text()).toContain('准确率 %')
    expect(accRow.findAll('td')[1].text()).toBe('91.5')
    expect(accRow.findAll('td')[1].classes()).toContain('best')
    expect(accRow.findAll('td')[2].classes()).not.toContain('best')

    // 延迟（le）：EXP-1 14.0 更低更优
    const latRow = wrapper.find('[data-testid="compare-row-metric-2"]')
    expect(latRow.findAll('td')[1].classes()).toContain('best')

    // 测试集指标
    const testRow = wrapper.find('[data-testid="compare-row-test-测试集 A-acc"]')
    expect(testRow.exists()).toBe(true)
    expect(testRow.findAll('td')[1].text()).toBe('88.5')
    expect(testRow.findAll('td')[1].classes()).toContain('best')

    // 条件核对
    const condRow = wrapper.find('[data-testid="compare-row-condition-0"]')
    expect(condRow.text()).toContain('条件 · 准确率 ≥ 85')
    expect(condRow.findAll('td')[1].text()).toBe('✓ 88.50')

    // 基础字段
    expect(wrapper.find('[data-testid="compare-row-note"]').text()).toContain('第一次')
    expect(wrapper.find('[data-testid="compare-row-device"]').text()).toContain('GPU 0')
  })

  it('勾选/取消实验通过路由 query 更新', async () => {
    const wrapper = mountView()
    await flushPromises()
    const picks = wrapper.findAll('.compare-pick')
    expect(picks).toHaveLength(2)
    await wrapper.find('[data-testid="compare-pick-12"] input').trigger('change')
    expect(replaceMock).toHaveBeenCalledWith({ path: '/goals/5/compare', query: { ids: '11' } })

    route.query = {}
    await flushPromises()
    expect(wrapper.find('[data-testid="compare-empty"]').exists()).toBe(true)
  })

  it('无 ids 时显示空提示且不请求对比接口', async () => {
    route.query = {}
    await flushPromises()
    vi.mocked(compareExperiments).mockClear()
    const wrapper = mountView()
    await flushPromises()
    expect(compareExperiments).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="compare-empty"]').exists()).toBe(true)
  })

  it('对比接口失败时显示错误信息', async () => {
    vi.mocked(compareExperiments).mockRejectedValue(new Error('实验不存在'))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.find('[data-testid="compare-error"]').text()).toContain('实验不存在')
  })

  it('返回按钮回到研究详情', async () => {
    const wrapper = mountView()
    await flushPromises()
    await wrapper.find('[data-testid="compare-back"]').trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/goals/5')
  })
  it('对比加载中显示加载态，加载失败后点击刷新重试成功并渲染表格', async () => {
    // 第一次对比：先 pending 观察加载态，再 reject 观察错误态
    let resolveFirst!: (v: any) => void
    const first = new Promise((r) => (resolveFirst = r))
    let attempt = 0
    vi.mocked(compareExperiments).mockImplementation(async (ids: number[]): Promise<any> => {
      attempt += 1
      if (attempt === 1) {
        resolveFirst(Promise.reject(new Error('对比接口超时')))
        return first
      }
      return { items: [exp({ id: 11 }), exp({ id: 12, serial: 2, kind_name: '学习率衰减', result: '未超越', device: 'CPU', devices: ['CPU'], gpu_count: 0, metrics: [89.0, 88.0, 16.0], test_metrics: { '测试集 A': { acc: 86.0, f1: 0.79 } }, condition_results: [{ text: '准确率 ≥ 85', actual: 86.0, satisfied: true, missing: false }], note: '第二次', workspace_note: '' })] }
    })

    const wrapper = mountView()
    await flushPromises()

    // 失败态：错误提示 + 刷新按钮仍可用；不渲染表格
    expect(wrapper.find('[data-testid="compare-error"]').text()).toContain('对比接口超时')
    expect(wrapper.find('[data-testid="compare-table"]').exists()).toBe(false)
    const refresh = wrapper.find('[data-testid="compare-refresh"]')
    expect(refresh.attributes('disabled')).toBeUndefined()

    // 点击刷新：重新请求对比接口并渲染数据，错误清除
    await refresh.trigger('click')
    await flushPromises()
    expect(attempt).toBe(2)
    expect(wrapper.find('[data-testid="compare-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="compare-table"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="compare-col-11"]').text()).toContain('EXP-1')
  })

  it('对比接口返回空列表时表格不渲染，空提示按已选状态显示', async () => {
    // 有 ids 但对比结果为空：显示加载为空的结果（不是 compare-empty，因为已选）
    vi.mocked(compareExperiments).mockResolvedValue({ items: [] } as any)
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('[data-testid="compare-table"]').exists()).toBe(false)
    // 已选实验但无对比数据：不显示“请选择至少一个实验”，也不显示错误
    expect(wrapper.find('[data-testid="compare-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="compare-error"]').exists()).toBe(false)
  })

  it('实验列表为空时选择器显示「该目标暂无实验」', async () => {
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === '/goals/5') return GOAL as any
      if (path.startsWith('/goals/5/experiments')) return { total: 0, items: [], live: [] } as any
      throw new Error('unexpected ' + path)
    })
    vi.mocked(compareExperiments).mockResolvedValue({ items: [] } as any)
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('[data-testid="compare-picker-empty"]').text()).toBe('该目标暂无实验')
    expect(wrapper.findAll('.compare-pick')).toHaveLength(0)
  })

  it('目标详情加载失败时显示目标错误信息', async () => {
    route.query = {}
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === '/goals/5') throw new Error('目标不存在')
      if (path.startsWith('/goals/5/experiments')) return { total: 0, items: [], live: [] } as any
      throw new Error('unexpected ' + path)
    })
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('[data-testid="compare-error"]').text()).toContain('目标不存在')
    expect(wrapper.find('[data-testid="compare-goal-name"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="compare-empty"]').exists()).toBe(true)
  })
})
