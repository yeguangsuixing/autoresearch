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
})
