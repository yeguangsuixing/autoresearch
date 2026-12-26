import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'
import type { ExperimentAgentEvent, ExperimentAgentTrace } from '../src/api/types'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  exportExperimentAgent: vi.fn(),
  exportExperimentReport: vi.fn(),
  cancelExperimentAgentMessage: vi.fn(),
  requestExperimentAgentCompact: vi.fn(),
  getExperimentAgentLlmRequests: vi.fn(),
}))

import { api } from '../src/api/client'
import ExperimentAgentDialog from '../src/components/ExperimentAgentDialog.vue'

const ElDialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () =>
      props.modelValue
        ? h('div', { class: 'el-dialog' }, [
            h('h3', { 'data-testid': 'dialog-title' }, props.title || ''),
            slots.default ? slots.default() : null,
          ])
        : null
  },
})

function makeTrace(overrides: Partial<ExperimentAgentTrace> = {}): ExperimentAgentTrace {
  return {
    experiment_id: 123,
    serial: 5,
    status: 'done',
    active: false,
    model: 'gpt-test',
    started_at: '2026-12-23T07:00:00',
    finished_at: '2026-12-23T07:05:00',
    summary: '',
    error: '',
    context: { total: 32000, used: 12000, percent: 37.5, compact_ratio: 0.75, compact_trigger: 22000, compactions: 1 },
    events: [],
    ...overrides,
  }
}

let wrappers: any[] = []

function mountDialog(trace: ExperimentAgentTrace, props: Record<string, any> = {}) {
  vi.mocked(api.get).mockResolvedValue(trace)
  const wrapper = mount(ExperimentAgentDialog, {
    props: { modelValue: true, experimentId: trace.experiment_id, serial: trace.serial, ...props },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
  wrappers.push(wrapper)
  return wrapper
}

async function mountDialogReady(events: ExperimentAgentEvent[], props: Record<string, any> = {}) {
  const wrapper = mountDialog(makeTrace({ events }), props)
  await flushPromises()
  return wrapper
}

function eventItems(wrapper: any) {
  return wrapper.findAll('[data-testid="exp-agent-event"]')
}

function hitItems(wrapper: any) {
  return eventItems(wrapper).filter((e: any) => e.classes().includes('exp-search-hit'))
}

function currentItems(wrapper: any) {
  return eventItems(wrapper).filter((e: any) => e.classes().includes('exp-search-current'))
}

async function typeAndSearch(wrapper: any, query: string) {
  const input = wrapper.find('[data-testid="exp-agent-search-input"]')
  await input.setValue(query)
  await input.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  return input
}

beforeEach(() => {
  vi.clearAllMocks()
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
    configurable: true,
    writable: true,
    value: vi.fn(),
  })
})

afterEach(() => {
  wrappers.forEach((w) => {
    try {
      w.unmount()
    } catch {
      /* already unmounted */
    }
  })
  wrappers = []
})

describe('ExperimentAgentDialog 压缩摘要', () => {
  const SUMMARY = '较早对话要点：\n1. 训练学习率过高\n2. 已改为 1e-4 并重启'

  it('meta.summary 非空时渲染折叠的摘要块，内容为摘要文本', async () => {
    const wrapper = await mountDialogReady([
      { seq: 1, type: 'compaction', content: '较早的 6 条消息已压缩为摘要', meta: { summary: SUMMARY } },
    ])
    const card = wrapper.find('[data-testid="exp-agent-compaction"]')
    expect(card.exists()).toBe(true)
    const details = wrapper.find('[data-testid="exp-agent-compaction-summary-details"]')
    expect(details.exists()).toBe(true)
    expect(details.element.tagName).toBe('DETAILS')
    // 默认折叠
    expect(details.attributes('open')).toBeUndefined()
    expect((details.element as HTMLDetailsElement).open).toBe(false)
    expect(details.find('summary').text()).toBe('查看压缩摘要')
    const pre = wrapper.find('[data-testid="exp-agent-compaction-summary"]')
    expect(pre.exists()).toBe(true)
    expect(pre.element.tagName).toBe('PRE')
    expect(pre.element.textContent).toBe(SUMMARY)
  })

  it('展开 details 后摘要文本可见且 open 属性生效', async () => {
    const wrapper = await mountDialogReady([
      { seq: 1, type: 'compaction', content: '压缩完成', meta: { summary: SUMMARY } },
    ])
    const details = wrapper.find('[data-testid="exp-agent-compaction-summary-details"]')
    expect(details.attributes('open')).toBeUndefined()

    ;(details.element as HTMLDetailsElement).open = true
    await nextTick()
    expect(details.attributes('open')).toBeDefined()
    expect(details.find('[data-testid="exp-agent-compaction-summary"]').text()).toContain('训练学习率过高')
  })

  it('摘要中的换行与空白原样保留在 pre 中', async () => {
    const summary = '第一行\n  缩进两格\n\n最后一行  '
    const wrapper = await mountDialogReady([
      { seq: 1, type: 'compaction', content: '压缩完成', meta: { summary } },
    ])
    const pre = wrapper.find('[data-testid="exp-agent-compaction-summary"]')
    expect(pre.element.textContent).toBe(summary)
    expect(pre.element.textContent).toContain('\n  缩进两格\n\n')
  })

  it('缺少 meta.summary 或为空字符串时不渲染摘要块，但压缩卡片仍显示', async () => {
    const missing = await mountDialogReady([
      { seq: 1, type: 'compaction', content: '较早的 6 条消息已压缩为摘要' },
    ])
    expect(missing.find('[data-testid="exp-agent-compaction"]').exists()).toBe(true)
    expect(missing.find('[data-testid="exp-agent-compaction-summary-details"]').exists()).toBe(false)
    expect(missing.find('[data-testid="exp-agent-compaction-summary"]').exists()).toBe(false)

    const empty = await mountDialogReady([
      { seq: 1, type: 'compaction', content: '较早的 6 条消息已压缩为摘要', meta: { summary: '' } },
    ])
    expect(empty.find('[data-testid="exp-agent-compaction"]').exists()).toBe(true)
    expect(empty.find('[data-testid="exp-agent-compaction-summary-details"]').exists()).toBe(false)

    const blank = await mountDialogReady([
      { seq: 1, type: 'compaction', content: '较早的 6 条消息已压缩为摘要', meta: { summary: '   \n  ' } },
    ])
    expect(blank.find('[data-testid="exp-agent-compaction"]').exists()).toBe(true)
    expect(blank.find('[data-testid="exp-agent-compaction-summary-details"]').exists()).toBe(false)
  })

  it('仅有其他 meta 字段（before_tokens/kept）时仍渲染 compactionDetail 且无摘要块', async () => {
    const wrapper = await mountDialogReady([
      {
        seq: 1,
        type: 'compaction',
        content: '较早的 6 条消息已压缩为摘要',
        meta: { before_tokens: 24000, after_tokens: 8000, kept: 4, folded: 6 },
      },
    ])
    const card = wrapper.find('[data-testid="exp-agent-compaction"]')
    expect(card.text()).toContain('24000 → 8000 tokens')
    expect(card.text()).toContain('保留 4 条')
    expect(card.text()).toContain('折叠 6 条')
    expect(wrapper.find('[data-testid="exp-agent-compaction-summary-details"]').exists()).toBe(false)
  })

  it('搜索仅出现在压缩摘要中的短语可命中压缩条目，清除后重置', async () => {
    const wrapper = await mountDialogReady([
      { seq: 1, type: 'user', content: '请检查训练日志', status: 'sent' },
      { seq: 2, type: 'compaction', content: '较早的 6 条消息已压缩为摘要', meta: { summary: SUMMARY } },
      { seq: 3, type: 'status', content: '执行者 Agent 已结束：训练完成' },
    ])
    // 该短语只存在于摘要中，不存在于 content
    await typeAndSearch(wrapper, '学习率过高')
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 1 / 1 条')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-exp-index'))).toEqual(['1'])
    expect(currentItems(wrapper).map((e: any) => e.attributes('data-exp-index'))).toEqual(['1'])
    const result = wrapper.find('[data-testid="exp-agent-search-result-0"]')
    expect(result.text()).toContain('压缩')
    expect(result.find('mark.chat-search-mark').text()).toBe('学习率过高')

    await wrapper.find('[data-testid="exp-agent-search-clear"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-search-results"]').exists()).toBe(false)
    expect(hitItems(wrapper)).toHaveLength(0)
    expect(currentItems(wrapper)).toHaveLength(0)
  })

  it('压缩事件原有 content 渲染保持不变（含缺省文案与摘要块并存）', async () => {
    const withContent = await mountDialogReady([
      { seq: 1, type: 'compaction', content: '较早的 6 条消息已压缩为摘要', meta: { summary: SUMMARY } },
    ])
    const card = withContent.find('[data-testid="exp-agent-compaction"]')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('上下文已自动压缩：较早的 6 条消息已压缩为摘要')
    expect(card.find('[data-testid="exp-agent-compaction-summary-details"]').exists()).toBe(true)

    const withoutContent = await mountDialogReady([
      { seq: 1, type: 'compaction', meta: { summary: SUMMARY } },
    ])
    const fallback = withoutContent.find('[data-testid="exp-agent-compaction"]')
    expect(fallback.text()).toContain('上下文已自动压缩：较早过程已压缩为摘要')
    expect(fallback.find('[data-testid="exp-agent-compaction-summary-details"]').exists()).toBe(true)
  })
})
