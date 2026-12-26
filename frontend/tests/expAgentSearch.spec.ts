import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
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

/** 覆盖所有时间线类型的事件；合并后时间线下标：0 用户 / 1 思考 / 2 助手 / 3 工具 / 4 失败工具 / 5 压缩 / 6 错误 / 7 状态 */
function searchEvents(): ExperimentAgentEvent[] {
  return [
    { seq: 1, type: 'user', content: '请检查训练日志并分析异常', status: 'sent' },
    { seq: 2, type: 'reasoning', content: '先查看 training.log 中的报错信息' },
    { seq: 3, type: 'assistant', content: '训练日志显示学习率过高，需要调整' },
    { seq: 4, type: 'tool_call', call_id: 'c1', name: 'run_bash', args: { command: 'grep -n ERROR training.log' } },
    { seq: 5, type: 'tool_result', call_id: 'c1', name: 'run_bash', ok: true, output: 'ERROR: loss exploded at step 120' },
    { seq: 6, type: 'tool_call', call_id: 'c2', name: 'read_file', args: { path: 'configs/model.yaml' } },
    { seq: 7, type: 'tool_result', call_id: 'c2', name: 'read_file', ok: false, output: 'No such file: configs/model.yaml' },
    { seq: 8, type: 'compaction', content: '较早的 8 条消息已压缩为摘要' },
    { seq: 9, type: 'error', content: '模型请求超时' },
    { seq: 10, type: 'status', content: '执行者 Agent 已结束：训练完成' },
  ]
}

function traceWithEvents(overrides: Partial<ExperimentAgentTrace> = {}): ExperimentAgentTrace {
  return makeTrace({ events: searchEvents(), ...overrides })
}

let wrappers: any[] = []
let scrollSpy: ReturnType<typeof vi.fn>
let scrollCalls: { target: Element; options: any }[] = []

function mountDialog(trace: ExperimentAgentTrace, props: Record<string, any> = {}) {
  vi.mocked(api.get).mockResolvedValue(trace)
  const wrapper = mount(ExperimentAgentDialog, {
    props: { modelValue: true, experimentId: trace.experiment_id, serial: trace.serial, ...props },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
  wrappers.push(wrapper)
  return wrapper
}

async function mountDialogReady(trace: ExperimentAgentTrace = traceWithEvents(), props: Record<string, any> = {}) {
  const wrapper = mountDialog(trace, props)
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

function lastScroll() {
  return scrollCalls[scrollCalls.length - 1]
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
  scrollCalls = []
  scrollSpy = vi.fn(function (this: Element, options?: any) {
    scrollCalls.push({ target: this, options })
  })
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
    configurable: true,
    writable: true,
    value: scrollSpy,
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

describe('ExperimentAgentDialog 时间线搜索', () => {
  it('无时间线时不显示搜索栏，有时间线时显示输入框与占位符', async () => {
    const empty = await mountDialogReady(makeTrace({ events: [] }))
    expect(empty.find('[data-testid="exp-agent-search"]').exists()).toBe(false)
    expect(empty.find('[data-testid="exp-agent-search-input"]').exists()).toBe(false)

    const wrapper = await mountDialogReady()
    const input = wrapper.find('[data-testid="exp-agent-search-input"]')
    expect(input.exists()).toBe(true)
    expect(input.attributes('placeholder')).toBe('搜索执行记录')
    expect(input.attributes('aria-label')).toBe('搜索执行记录')
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').exists()).toBe(false)
  })

  it('输入查询回车：显示计数、标记命中与当前条目，并滚动到当前匹配', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '训练')

    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 1 / 3 条')
    const hits = hitItems(wrapper)
    expect(hits.map((h: any) => h.attributes('data-exp-index'))).toEqual(['0', '2', '7'])
    const current = currentItems(wrapper)
    expect(current).toHaveLength(1)
    expect(current[0].attributes('data-exp-index')).toBe('0')
    // 未命中的条目（思考 / 工具）不带高亮类
    expect(eventItems(wrapper)[1].classes()).not.toContain('exp-search-hit')
    expect(eventItems(wrapper)[3].classes()).not.toContain('exp-search-hit')
    expect(eventItems(wrapper)[3].classes()).not.toContain('exp-search-current')
  })

  it('滚动回调定位到 data-exp-index 对应条目并传入居中平滑参数', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '训练')
    await flushPromises()

    expect(scrollSpy).toHaveBeenCalled()
    const { target, options } = lastScroll()
    expect(options).toEqual({ block: 'center', behavior: 'smooth' })
    expect(target.getAttribute('data-exp-index')).toBe('0')

    // 跳到下一项后滚动目标随之变化
    await wrapper.find('[data-testid="exp-agent-search-next"]').trigger('click')
    await flushPromises()
    expect(lastScroll().target.getAttribute('data-exp-index')).toBe('2')
  })

  it('搜索结果下拉显示类别标签与高亮片段，每项对应一条命中', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '训练')

    const results = wrapper.find('[data-testid="exp-agent-search-results"]')
    expect(results.exists()).toBe(true)
    const items = wrapper.findAll('[data-testid^="exp-agent-search-result-"]')
    expect(items).toHaveLength(3)
    const texts = items.map((item: any) => item.text())
    expect(texts[0]).toContain('我')
    expect(texts[1]).toContain('执行者 Agent')
    expect(texts[2]).toContain('状态')
    const marks = results.findAll('mark.chat-search-mark')
    expect(marks.length).toBeGreaterThanOrEqual(3)
    expect(marks[0].text()).toBe('训练')
  })

  it('命中工具名、参数与输出；失败工具输出也可搜索', async () => {
    const wrapper = await mountDialogReady()
    // 成功工具的输出默认折叠
    expect(eventItems(wrapper)[3].find('details.exp-agent-tool-details').attributes('open')).toBeUndefined()

    // 工具名（匹配跳转时展开对应工具的 details）
    await typeAndSearch(wrapper, 'run_bash')
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 1 / 1 条')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-exp-index'))).toEqual(['3'])

    // 工具参数
    await typeAndSearch(wrapper, 'grep -n ERROR')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-exp-index'))).toEqual(['3'])

    // 成功工具输出
    await typeAndSearch(wrapper, 'loss exploded')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-exp-index'))).toEqual(['3'])
    expect(eventItems(wrapper)[3].find('details.exp-agent-tool-details').attributes('open')).toBeDefined()

    // 失败工具输出
    await typeAndSearch(wrapper, 'No such file')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-exp-index'))).toEqual(['4'])

    // 其他工具名
    await typeAndSearch(wrapper, 'read_file')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-exp-index'))).toEqual(['4'])
  })

  it('失败工具可用失败状态文案命中，结果列表显示工具类别与片段', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '执行失败')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-exp-index'))).toEqual(['4'])
    const result = wrapper.find('[data-testid="exp-agent-search-result-0"]')
    expect(result.text()).toContain('工具·read_file')
    expect(result.find('mark.chat-search-mark').text()).toBe('执行失败')
    const details = eventItems(wrapper)[4].find('details.exp-agent-tool-details')
    expect(details.exists()).toBe(true)
    expect(details.attributes('open')).toBeDefined()
  })

  it('可搜索思考、压缩、错误与状态事件内容', async () => {
    const wrapper = await mountDialogReady()

    await typeAndSearch(wrapper, 'training.log 中的报错')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-exp-index'))).toEqual(['1'])
    expect(wrapper.find('[data-testid="exp-agent-search-result-0"]').text()).toContain('思考')

    await typeAndSearch(wrapper, '较早的 8 条消息')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-exp-index'))).toEqual(['5'])
    expect(wrapper.find('[data-testid="exp-agent-search-result-0"]').text()).toContain('压缩')

    await typeAndSearch(wrapper, '模型请求超时')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-exp-index'))).toEqual(['6'])
    expect(wrapper.find('[data-testid="exp-agent-search-result-0"]').text()).toContain('错误')

    await typeAndSearch(wrapper, '训练完成')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-exp-index'))).toEqual(['7'])
    expect(wrapper.find('[data-testid="exp-agent-search-result-0"]').text()).toContain('状态')
  })

  it('下一项 / 上一项循环切换并更新计数与当前高亮', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '训练')
    expect(currentItems(wrapper)[0].attributes('data-exp-index')).toBe('0')

    await wrapper.find('[data-testid="exp-agent-search-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 2 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-exp-index')).toBe('2')

    await wrapper.find('[data-testid="exp-agent-search-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 3 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-exp-index')).toBe('7')

    // 末尾继续下一条循环回第一条
    await wrapper.find('[data-testid="exp-agent-search-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 1 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-exp-index')).toBe('0')

    // 第一条上一条循环到最后一条
    await wrapper.find('[data-testid="exp-agent-search-prev"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 3 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-exp-index')).toBe('7')
  })

  it('输入框中按 Enter 作为下一条', async () => {
    const wrapper = await mountDialogReady()
    const input = await typeAndSearch(wrapper, '训练')
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 1 / 3 条')

    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 2 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-exp-index')).toBe('2')

    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 3 / 3 条')

    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 1 / 3 条')
  })

  it('无匹配时显示「无匹配」，上下条禁用且不渲染结果列表与高亮', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '绝对不存在的关键词')

    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('无匹配')
    expect(hitItems(wrapper)).toHaveLength(0)
    expect(currentItems(wrapper)).toHaveLength(0)
    expect(wrapper.find('[data-testid="exp-agent-search-results"]').exists()).toBe(false)
    expect((wrapper.find('[data-testid="exp-agent-search-prev"]').element as HTMLButtonElement).disabled).toBe(true)
    expect((wrapper.find('[data-testid="exp-agent-search-next"]').element as HTMLButtonElement).disabled).toBe(true)
  })

  it('清除按钮重置输入、隐藏计数/结果并移除高亮类', async () => {
    const wrapper = await mountDialogReady()
    const input = await typeAndSearch(wrapper, '训练')
    expect(wrapper.find('[data-testid="exp-agent-search-clear"]').exists()).toBe(true)

    await wrapper.find('[data-testid="exp-agent-search-clear"]').trigger('click')
    await flushPromises()

    expect((input.element as HTMLInputElement).value).toBe('')
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-search-results"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-search-prev"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-search-next"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-search-clear"]').exists()).toBe(false)
    expect(hitItems(wrapper)).toHaveLength(0)
    expect(currentItems(wrapper)).toHaveLength(0)
    // 时间线仍正常显示
    expect(eventItems(wrapper)).toHaveLength(8)
  })

  it('点击搜索结果跳转到对应匹配，当前高亮与 active 项同步', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '训练')
    expect(wrapper.find('[data-testid="exp-agent-search-result-0"]').element.parentElement?.classList.contains('active')).toBe(true)

    await wrapper.find('[data-testid="exp-agent-search-result-1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 2 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-exp-index')).toBe('2')
    expect(wrapper.find('[data-testid="exp-agent-search-result-1"]').element.parentElement?.classList.contains('active')).toBe(true)
    expect(wrapper.find('[data-testid="exp-agent-search-result-0"]').element.parentElement?.classList.contains('active')).toBe(false)

    await wrapper.find('[data-testid="exp-agent-search-result-2"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 3 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-exp-index')).toBe('7')
  })

  it('输入去抖 200ms 自动搜索', async () => {
    const wrapper = await mountDialogReady()
    const input = wrapper.find('[data-testid="exp-agent-search-input"]')
    await input.setValue('训练')
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').exists()).toBe(false)
    await new Promise((r) => setTimeout(r, 260))
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 1 / 3 条')
    expect(hitItems(wrapper)).toHaveLength(3)
  })

  it('关闭并重新打开弹窗后搜索被重置', async () => {
    const trace = traceWithEvents()
    const wrapper = await mountDialogReady(trace)
    await typeAndSearch(wrapper, '训练')
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 1 / 3 条')

    await wrapper.setProps({ modelValue: false })
    await flushPromises()
    await wrapper.setProps({ modelValue: true })
    await flushPromises()

    const input = wrapper.find('[data-testid="exp-agent-search-input"]')
    expect(input.exists()).toBe(true)
    expect((input.element as HTMLInputElement).value).toBe('')
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-search-results"]').exists()).toBe(false)
    expect(hitItems(wrapper)).toHaveLength(0)
    expect(currentItems(wrapper)).toHaveLength(0)
  })

  it('切换实验后搜索被重置，不把旧查询带到新实验', async () => {
    const wrapper = await mountDialogReady(traceWithEvents())
    await typeAndSearch(wrapper, '训练')
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').text()).toBe('第 1 / 3 条')

    vi.mocked(api.get).mockResolvedValue(
      makeTrace({
        experiment_id: 456,
        serial: 6,
        events: [
          { seq: 1, type: 'user', content: '训练新的模型', status: 'sent' },
          { seq: 2, type: 'assistant', content: '好的，开始训练' },
        ],
      }),
    )
    await wrapper.setProps({ experimentId: 456, serial: 6 })
    await flushPromises()

    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('执行者 Agent · EXP-6')
    const input = wrapper.find('[data-testid="exp-agent-search-input"]')
    expect((input.element as HTMLInputElement).value).toBe('')
    expect(wrapper.find('[data-testid="exp-agent-search-count"]').exists()).toBe(false)
    expect(hitItems(wrapper)).toHaveLength(0)
  })
})

describe('ExperimentAgentDialog 上下文预警', () => {
  function ctxWarning(wrapper: any) {
    return wrapper.find('[data-testid="exp-agent-context-warning"]')
  }

  it('percent 达到 70 且低于压缩阈值：显示 warn 预警文案与样式类', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        context: { total: 32000, used: 23040, percent: 72, compact_ratio: 0.75, compact_trigger: 24000, compactions: 0 },
      }),
    )
    const warn = ctxWarning(wrapper)
    expect(warn.exists()).toBe(true)
    expect(warn.attributes('data-level')).toBe('warn')
    expect(warn.classes()).toContain('context-meter-warning')
    expect(warn.classes()).toContain('warn')
    expect(warn.text()).toBe('上下文已用 72%，接近压缩阈值 75%（还差 3%）')
    expect(wrapper.find('[data-testid="exp-agent-context"]').classes()).toContain('context-meter-warn')
    expect(wrapper.find('.exp-agent-context-bar').classes()).toContain('context-meter-warn')
  })

  it('percent 达到压缩阈值显示 critical 预警', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        context: { total: 32000, used: 24000, percent: 75, compact_ratio: 0.75, compact_trigger: 24000, compactions: 0 },
      }),
    )
    const warn = ctxWarning(wrapper)
    expect(warn.exists()).toBe(true)
    expect(warn.attributes('data-level')).toBe('critical')
    expect(warn.classes()).toContain('critical')
    expect(warn.text()).toBe('上下文已用 75%，已达到压缩阈值 75%，将自动压缩')
    expect(wrapper.find('[data-testid="exp-agent-context"]').classes()).toContain('context-meter-critical')
    // 原有超阈值样式仍保留
    expect(wrapper.find('.exp-agent-context-bar > span').classes()).toContain('over')
  })

  it('压缩阈值较宽时 percent >= 90 仍显示 critical', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        context: { total: 32000, used: 29120, percent: 91, compact_ratio: 0.95, compact_trigger: 30400, compactions: 0 },
      }),
    )
    const warn = ctxWarning(wrapper)
    expect(warn.exists()).toBe(true)
    expect(warn.attributes('data-level')).toBe('critical')
    expect(warn.classes()).toContain('critical')
    expect(warn.text()).toBe('上下文已用 91%，接近压缩阈值 95%，将自动压缩')
  })

  it('percent 低于 70 不显示预警，上下文容器无预警类', async () => {
    const wrapper = await mountDialogReady()
    expect(ctxWarning(wrapper).exists()).toBe(false)
    const box = wrapper.find('[data-testid="exp-agent-context"]')
    expect(box.classes()).not.toContain('context-meter-warn')
    expect(box.classes()).not.toContain('context-meter-critical')
  })

  it('total 为 0 时不显示预警（即使 percent 或后端字段声称预警）', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        context: {
          total: 0,
          used: 0,
          percent: 95,
          compact_ratio: 0.75,
          compact_trigger: 0,
          compactions: 0,
          warning: true,
          warning_level: 'critical',
          warning_threshold: 70,
        } as any,
      }),
    )
    expect(ctxWarning(wrapper).exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-context"]').text()).toBe('未配置上下文窗口')
    expect(wrapper.find('[data-testid="exp-agent-context"]').classes()).not.toContain('context-meter-critical')
  })

  it('旧响应缺少 warning 字段时按 percent 推断（72% → warn）', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        context: { total: 32000, used: 23040, percent: 72, compact_ratio: 0.75, compact_trigger: 24000, compactions: 0 },
      }),
    )
    expect(ctxWarning(wrapper).attributes('data-level')).toBe('warn')
  })

  it('后端 warning_level 优先于 percent 推断', async () => {
    const critical = await mountDialogReady(
      makeTrace({
        context: {
          total: 32000,
          used: 12800,
          percent: 40,
          compact_ratio: 0.75,
          compact_trigger: 24000,
          compactions: 0,
          warning: true,
          warning_level: 'critical',
          warning_threshold: 70,
        } as any,
      }),
    )
    const warn = ctxWarning(critical)
    expect(warn.exists()).toBe(true)
    expect(warn.attributes('data-level')).toBe('critical')
    expect(critical.find('[data-testid="exp-agent-context"]').classes()).toContain('context-meter-critical')

    const silenced = await mountDialogReady(
      makeTrace({
        context: {
          total: 32000,
          used: 25600,
          percent: 80,
          compact_ratio: 0.75,
          compact_trigger: 24000,
          compactions: 0,
          warning: false,
          warning_level: 'ok',
          warning_threshold: 70,
        } as any,
      }),
    )
    expect(ctxWarning(silenced).exists()).toBe(false)
  })

  it('后端 warning_threshold 生效：阈值调低后 65% 也提示 warn', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        context: {
          total: 32000,
          used: 20800,
          percent: 65,
          compact_ratio: 0.75,
          compact_trigger: 24000,
          compactions: 0,
          warning: true,
          warning_level: 'warn',
          warning_threshold: 60,
        } as any,
      }),
    )
    const warn = ctxWarning(wrapper)
    expect(warn.exists()).toBe(true)
    expect(warn.attributes('data-level')).toBe('warn')
    expect(warn.classes()).toContain('warn')
  })
})
