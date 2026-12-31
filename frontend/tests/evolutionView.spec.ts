import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

const { pushSpy } = vi.hoisted(() => ({ pushSpy: vi.fn() }))

vi.mock('vue-router', () => ({
  routerKey: Symbol.for('router'),
  useRoute: () => ({ path: '/evolution', params: {}, meta: {} }),
  useRouter: () => ({ push: pushSpy }),
}))

import { routerKey } from 'vue-router'
import { api } from '../src/api/client'
import EvolutionView from '../src/views/EvolutionView.vue'

const PROPOSALS = [
  {
    id: 1, layer: 'prompt', layer_label: '提示词优化', target: 'agent_config.system_prompt',
    title: '减少用户纠偏（规则补充）', hypothesis: '补充首轮澄清规则',
    patch: '【自进化规则补充】\n- 回答前先确认指标。',
    evidence: {}, eval: {}, status: 'draft', source: 'heuristic',
    created_at: '2026-12-26 11:00:00', updated_at: '2026-12-26 11:00:00',
  },
  {
    id: 2, layer: 'prompt', layer_label: '提示词优化', target: 'agent_config.system_prompt',
    title: '已回放提案', hypothesis: 'h', patch: 'p',
    evidence: {},
    eval: {
      ran_at: '2026-12-26 11:05:00', sample_count: 3, errors: 0,
      baseline: { ok_rate: 100, avg_chars: 40 },
      candidate: { ok_rate: 100, avg_chars: 60 },
    },
    status: 'accepted', source: 'llm',
    created_at: '2026-12-26 11:01:00', updated_at: '2026-12-26 11:02:00',
  },
  {
    id: 3, layer: 'code', layer_label: '代码补丁', target: 'hello.txt',
    title: '补充 world', hypothesis: 'h', patch: 'diff --git a/hello.txt b/hello.txt\n--- a/hello.txt\n+++ b/hello.txt\n@@ -1 +1,2 @@\n hello\n+world\n',
    evidence: {}, eval: {}, status: 'draft', source: 'manual',
    created_at: '2026-12-26 11:03:00', updated_at: '2026-12-26 11:03:00',
  },
]
const JOBS: any[] = []

function mockGet(proposals = PROPOSALS) {
  vi.mocked(api.get).mockImplementation((path: string) => {
    if (path.startsWith('/quality/self-improve/jobs')) return Promise.resolve({ items: JOBS })
    return Promise.resolve({ items: proposals })
  })
}

beforeEach(() => {
  vi.mocked(api.get).mockReset()
  vi.mocked(api.post).mockReset()
})

describe('EvolutionView', () => {
  it('renders proposals with controls by layer and status', async () => {
    mockGet()
    const wrapper = mount(EvolutionView)
    await flushPromises()
    expect(wrapper.findAll('[data-testid^="proposal-"]').length).toBeGreaterThan(0)
    const first = wrapper.find('[data-testid="proposal-1"]')
    expect(first.text()).toContain('减少用户纠偏')
    expect(first.find('[data-testid="proposal-replay"]').exists()).toBe(true)
    expect(first.find('[data-testid="proposal-accept"]').exists()).toBe(true)
    expect(first.find('[data-testid="proposal-apply"]').exists()).toBe(true)
    expect(first.find('[data-testid="proposal-self-improve"]').exists()).toBe(false)
    const second = wrapper.find('[data-testid="proposal-2"]')
    expect(second.text()).toContain('基线 ok 100%')
    expect(second.text()).toContain('候选 ok 100%')
    expect(second.find('[data-testid="proposal-accept"]').exists()).toBe(false)
    const third = wrapper.find('[data-testid="proposal-3"]')
    expect(third.find('[data-testid="proposal-self-improve"]').exists()).toBe(true)
    expect(third.find('[data-testid="proposal-replay"]').exists()).toBe(false)
  })

  it('generates prompt proposals and reloads', async () => {
    mockGet()
    vi.mocked(api.post).mockResolvedValue({ created: 1, items: [PROPOSALS[0]] })
    const wrapper = mount(EvolutionView)
    await flushPromises()
    await wrapper.find('[data-testid="evolution-generate-prompt"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/quality/proposals/generate?layer=prompt')
    expect(wrapper.find('[data-testid="evolution-notice"]').text()).toContain('新生成 1 条提案')
  })

  it('replays, accepts and applies', async () => {
    mockGet()
    vi.mocked(api.post).mockResolvedValue({ eval: { sample_count: 2, errors: 0 } })
    const wrapper = mount(EvolutionView)
    await flushPromises()
    const card = wrapper.find('[data-testid="proposal-1"]')
    await card.find('[data-testid="proposal-replay"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/quality/proposals/1/replay')
    expect(wrapper.find('[data-testid="evolution-notice"]').text()).toContain('样本 2')
    await card.find('[data-testid="proposal-accept"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/quality/proposals/1/decide', { action: 'accept' })
    await card.find('[data-testid="proposal-apply"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/quality/proposals/1/apply')
  })

  it('runs self-improve for code proposal and shows job list', async () => {
    mockGet()
    vi.mocked(api.post).mockResolvedValue({ status: 'passed', branch: 'rsi/proposal-3' })
    const wrapper = mount(EvolutionView)
    await flushPromises()
    await wrapper.find('[data-testid="proposal-3"] [data-testid="proposal-self-improve"]').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith('/quality/proposals/3/self-improve')
    expect(wrapper.find('[data-testid="evolution-notice"]').text()).toContain('rsi/proposal-3')
  })

  it('shows error from failed request', async () => {
    vi.mocked(api.get).mockRejectedValue({ detail: '窗口内没有足够的质量信号' })
    const wrapper = mount(EvolutionView)
    await flushPromises()
    expect(wrapper.find('[data-testid="evolution-error"]').text()).toContain('质量信号')
  })

  it('shows a Chinese label for the proposal source while keeping the raw value', async () => {
    mockGet()
    const wrapper = mount(EvolutionView)
    await flushPromises()
    const heuristic = wrapper.find('[data-testid="proposal-1"] [data-testid="proposal-source"]').text()
    expect(heuristic).toContain('规则启发式')
    expect(heuristic).toContain('heuristic')
    const llm = wrapper.find('[data-testid="proposal-2"] [data-testid="proposal-source"]').text()
    expect(llm).toContain('大模型生成')
    expect(llm).toContain('llm')
    const manual = wrapper.find('[data-testid="proposal-3"] [data-testid="proposal-source"]').text()
    expect(manual).toContain('人工提交')
    expect(manual).toContain('manual')
  })

  it('navigates to the evolution wiki section from the guide button', async () => {
    mockGet()
    pushSpy.mockClear()
    const wrapper = mount(EvolutionView, {
      global: { provide: { [routerKey]: {} } },
    })
    await flushPromises()
    await wrapper.find('[data-testid="evolution-guide"]').trigger('click')
    expect(pushSpy).toHaveBeenCalledTimes(1)
    expect(pushSpy).toHaveBeenCalledWith('/wiki#evolution')
  })
  it('加载失败显示错误与重试，点击刷新后恢复数据并清空错误', async () => {
    // 第一次请求失败，第二次成功（刷新按钮触发 loadProposals）
    let calls = 0
    vi.mocked(api.get).mockImplementation((path: string) => {
      if (path.startsWith('/quality/self-improve/jobs')) return Promise.resolve({ items: JOBS })
      calls += 1
      if (calls === 1) return Promise.reject({ detail: '加载提案失败：后端不可用' })
      return Promise.resolve({ items: PROPOSALS })
    })
    const wrapper = mount(EvolutionView)
    await flushPromises()

    // 失败态：显示错误，且不显示提案列表；不显示空态文案（有 error 时不展示空态）
    const err = wrapper.find('[data-testid="evolution-error"]')
    expect(err.text()).toContain('加载提案失败：后端不可用')
    expect(wrapper.findAll('[data-testid^="proposal-"]').filter((w) => w.attributes('data-testid')?.includes('proposal-1')).length).toBe(0)
    expect(wrapper.find('[data-testid="evolution-empty"]').exists()).toBe(false)

    // 点击刷新重新请求
    await wrapper.find('[data-testid="evolution-refresh"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="evolution-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="proposal-1"]').text()).toContain('减少用户纠偏')
  })

  it('空提案列表显示空态文案，不渲染列表也不显示错误', async () => {
    vi.mocked(api.get).mockImplementation((path: string) => {
      if (path.startsWith('/quality/self-improve/jobs')) return Promise.resolve({ items: [] })
      return Promise.resolve({ items: [] })
    })
    const wrapper = mount(EvolutionView)
    await flushPromises()

    expect(wrapper.find('[data-testid="evolution-error"]').exists()).toBe(false)
    const empty = wrapper.find('[data-testid="evolution-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('还没有提案')
    expect(wrapper.find('.evolution-list').exists()).toBe(false)
  })

  it('操作失败时显示错误，按钮恢复可用且不显示成功提示', async () => {
    mockGet()
    vi.mocked(api.post).mockRejectedValue({ detail: '应用失败：权限不足' })
    const wrapper = mount(EvolutionView)
    await flushPromises()
    const applyBtn = wrapper.find('[data-testid="proposal-1"] [data-testid="proposal-apply"]')
    await applyBtn.trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="evolution-error"]').text()).toContain('应用失败：权限不足')
    expect(wrapper.find('[data-testid="evolution-notice"]').exists()).toBe(false)
    // busy 结束后按钮恢复可点
    expect(applyBtn.attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="evolution-busy"]').exists()).toBe(false)
  })
})
