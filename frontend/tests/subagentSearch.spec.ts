import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import type { Subagent, SubagentEvent, SubagentEventsResult } from '../src/api/types'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
  exportSubagent: vi.fn(),
  getSubagentLlmRequests: vi.fn(),
  ApiError: class ApiError extends Error {
    status: number
    detail: any
    constructor(status: number, detail: any) {
      super(typeof detail === 'string' ? detail : JSON.stringify(detail))
      this.status = status
      this.detail = detail
    }
  },
}))

vi.mock('element-plus/es/components/message/index', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

import { api } from '../src/api/client'
import SubagentDialog from '../src/components/SubagentDialog.vue'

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

function makeSubagent(overrides: Partial<Subagent> = {}): Subagent {
  return {
    id: 9,
    goal_id: 4,
    title: '调研数据清洗',
    objective: '检查数据集中异常样本并给出处理建议',
    mode: 'background',
    status: 'done',
    summary: '发现 3 个异常样本',
    error: '',
    created_at: '2026-12-24 10:00:00',
    started_at: '2026-12-24 10:00:01',
    finished_at: '2026-12-24 10:05:00',
    updated_at: '2026-12-24 10:05:00',
    events_count: 1,
    last_event_at: null,
    ...overrides,
  }
}

function ev(seq: number, type: string, data: any): SubagentEvent {
  return { seq, type, data, created_at: '2026-12-24 10:00:01' }
}

function eventsRes(items: SubagentEvent[], status = 'done', summary = ''): SubagentEventsResult {
  return { items, status, summary }
}

/**
 * 覆盖子 Agent 时间线所有类型；合并后时间线下标：
 * 0 用户 / 1 思考 / 2 子 Agent 文本 / 3 工具 run_bash / 4 失败工具 read_file / 5 状态 / 6 错误
 */
function searchEvents(): SubagentEvent[] {
  return [
    ev(1, 'user', { text: '请检查训练日志并分析异常' }),
    ev(2, 'reasoning', { text: '先查看 training.log 中的报错信息' }),
    ev(3, 'text', { text: '训练日志显示学习率过高，需要调整' }),
    ev(4, 'tool_call', { id: 'c1', name: 'run_bash', arguments: JSON.stringify({ command: 'grep -n ERROR training.log' }) }),
    ev(5, 'tool_result', { id: 'c1', name: 'run_bash', ok: true, output: 'ERROR: loss exploded at step 120' }),
    ev(6, 'tool_call', { id: 'c2', name: 'read_file', args: { path: 'configs/model.yaml' } }),
    ev(7, 'tool_result', { id: 'c2', name: 'read_file', ok: false, output: 'No such file: configs/model.yaml' }),
    ev(8, 'status', { text: '子 Agent 已结束：训练完成' }),
    ev(9, 'error', { message: '模型请求超时' }),
  ]
}

let wrappers: any[] = []
let scrollSpy: ReturnType<typeof vi.fn>
let scrollCalls: { target: Element; options: any }[] = []

function mockDetail(
  gid = 4,
  sid = 9,
  detail: Subagent = makeSubagent({ id: sid, goal_id: gid }),
  items: SubagentEvent[] = searchEvents(),
  status = detail.status,
) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === `/goals/${gid}/subagents/${sid}`) return Promise.resolve(detail as any)
    if (url === `/goals/${gid}/subagents/${sid}/events?after_seq=0`) {
      return Promise.resolve(eventsRes(items, status) as any)
    }
    return Promise.reject(new Error('unexpected ' + url))
  })
}

function mountDialog(props: Record<string, any> = {}) {
  const wrapper = mount(SubagentDialog, {
    props: { modelValue: true, goalId: 4, subagentId: 9, ...props },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
  wrappers.push(wrapper)
  return wrapper
}

async function mountDialogReady(props: Record<string, any> = {}, items: SubagentEvent[] = searchEvents()) {
  const gid = props.goalId ?? 4
  const sid = props.subagentId ?? 9
  mockDetail(gid, sid, makeSubagent({ id: sid, goal_id: gid }), items)
  const wrapper = mountDialog(props)
  await flushPromises()
  return wrapper
}

function eventItems(wrapper: any) {
  return wrapper.findAll('[data-testid="subagent-event"]')
}

function hitItems(wrapper: any) {
  return eventItems(wrapper).filter((e: any) => e.classes().includes('subagent-search-hit'))
}

function currentItems(wrapper: any) {
  return eventItems(wrapper).filter((e: any) => e.classes().includes('subagent-search-current'))
}

function lastScroll() {
  return scrollCalls[scrollCalls.length - 1]
}

async function typeAndSearch(wrapper: any, query: string) {
  const input = wrapper.find('[data-testid="subagent-search-input"]')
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

describe('SubagentDialog 时间线搜索', () => {
  it('无事件时不显示搜索栏；有事件时显示输入框、占位符与无障碍标签', async () => {
    const empty = await mountDialogReady({}, [])
    expect(empty.find('[data-testid="subagent-search"]').exists()).toBe(false)
    expect(empty.find('[data-testid="subagent-search-input"]').exists()).toBe(false)

    const wrapper = await mountDialogReady()
    const input = wrapper.find('[data-testid="subagent-search-input"]')
    expect(input.exists()).toBe(true)
    expect(input.attributes('placeholder')).toBe('搜索子 Agent 执行记录')
    expect(input.attributes('aria-label')).toBe('搜索子 Agent 执行记录')
    expect(wrapper.find('[data-testid="subagent-search-count"]').exists()).toBe(false)
  })

  it('搜索用户内容：显示计数、命中与当前类落在正确条目，并滚动到当前匹配', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '训练')

    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 1 / 3 条')
    expect(hitItems(wrapper).map((h: any) => h.attributes('data-subagent-index'))).toEqual(['0', '2', '5'])
    const current = currentItems(wrapper)
    expect(current).toHaveLength(1)
    expect(current[0].attributes('data-subagent-index')).toBe('0')
    // 未命中的条目（思考 / 工具 / 错误）不带高亮类
    expect(eventItems(wrapper)[1].classes()).not.toContain('subagent-search-hit')
    expect(eventItems(wrapper)[3].classes()).not.toContain('subagent-search-hit')
    expect(eventItems(wrapper)[6].classes()).not.toContain('subagent-search-current')
    // 每个时间线根元素都带下标
    expect(eventItems(wrapper).map((e: any) => e.attributes('data-subagent-index'))).toEqual(['0', '1', '2', '3', '4', '5', '6'])
  })

  it('滚动回调定位到 data-subagent-index 对应条目并传入居中平滑参数', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '训练')
    await flushPromises()

    expect(scrollSpy).toHaveBeenCalled()
    const { target, options } = lastScroll()
    expect(options).toEqual({ block: 'center', behavior: 'smooth' })
    expect(target.getAttribute('data-subagent-index')).toBe('0')

    await wrapper.find('[data-testid="subagent-search-next"]').trigger('click')
    await flushPromises()
    expect(lastScroll().target.getAttribute('data-subagent-index')).toBe('2')
  })

  it('搜索子 Agent 文本内容，结果显示「子 Agent」类别与高亮 <mark>', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '学习率过高')

    expect(hitItems(wrapper).map((h: any) => h.attributes('data-subagent-index'))).toEqual(['2'])
    const result = wrapper.find('[data-testid="subagent-search-result-0"]')
    expect(result.text()).toContain('子 Agent')
    expect(result.text()).toContain('第 3 条')
    expect(result.find('mark.chat-search-mark').text()).toBe('学习率过高')
  })

  it('搜索结果下拉显示类别标签与高亮片段，每项对应一条命中', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '训练')

    const results = wrapper.find('[data-testid="subagent-search-results"]')
    expect(results.exists()).toBe(true)
    const items = wrapper.findAll('[data-testid^="subagent-search-result-"]')
    expect(items).toHaveLength(3)
    const texts = items.map((item: any) => item.text())
    expect(texts[0]).toContain('我')
    expect(texts[1]).toContain('子 Agent')
    expect(texts[2]).toContain('状态')
    const marks = results.findAll('mark.chat-search-mark')
    expect(marks.length).toBeGreaterThanOrEqual(3)
    expect(marks[0].text()).toBe('训练')
  })

  it('可搜索思考、错误与状态事件内容并显示对应类别', async () => {
    const wrapper = await mountDialogReady()

    await typeAndSearch(wrapper, 'training.log 中的报错')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-subagent-index'))).toEqual(['1'])
    expect(wrapper.find('[data-testid="subagent-search-result-0"]').text()).toContain('思考')

    await typeAndSearch(wrapper, '模型请求超时')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-subagent-index'))).toEqual(['6'])
    expect(wrapper.find('[data-testid="subagent-search-result-0"]').text()).toContain('错误')

    await typeAndSearch(wrapper, '训练完成')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-subagent-index'))).toEqual(['5'])
    expect(wrapper.find('[data-testid="subagent-search-result-0"]').text()).toContain('状态')
  })

  it('命中工具名、参数与输出；失败工具输出与失败文案也可搜索', async () => {
    const wrapper = await mountDialogReady()

    await typeAndSearch(wrapper, 'run_bash')
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 1 / 1 条')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-subagent-index'))).toEqual(['3'])
    expect(wrapper.find('[data-testid="subagent-search-result-0"]').text()).toContain('工具·run_bash')

    await typeAndSearch(wrapper, 'grep -n ERROR')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-subagent-index'))).toEqual(['3'])

    await typeAndSearch(wrapper, 'loss exploded')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-subagent-index'))).toEqual(['3'])

    await typeAndSearch(wrapper, 'No such file')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-subagent-index'))).toEqual(['4'])
    expect(wrapper.find('[data-testid="subagent-search-result-0"]').text()).toContain('工具·read_file')

    await typeAndSearch(wrapper, 'read_file')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-subagent-index'))).toEqual(['4'])

    await typeAndSearch(wrapper, '执行失败')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-subagent-index'))).toEqual(['4'])
    const result = wrapper.find('[data-testid="subagent-search-result-0"]')
    expect(result.text()).toContain('工具·read_file')
    expect(result.find('mark.chat-search-mark').text()).toBe('执行失败')
  })

  it('搜索大小写不敏感', async () => {
    const wrapper = await mountDialogReady()

    await typeAndSearch(wrapper, 'TRAINING.LOG')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-subagent-index'))).toEqual(['1', '3'])

    await typeAndSearch(wrapper, 'ERROR: LOSS EXPLODED')
    expect(hitItems(wrapper).map((e: any) => e.attributes('data-subagent-index'))).toEqual(['3'])
  })

  it('无匹配时显示「无匹配」，上下条禁用且不渲染结果列表与高亮', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '绝对不存在的关键词')

    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('无匹配')
    expect(hitItems(wrapper)).toHaveLength(0)
    expect(currentItems(wrapper)).toHaveLength(0)
    expect(wrapper.find('[data-testid="subagent-search-results"]').exists()).toBe(false)
    expect((wrapper.find('[data-testid="subagent-search-prev"]').element as HTMLButtonElement).disabled).toBe(true)
    expect((wrapper.find('[data-testid="subagent-search-next"]').element as HTMLButtonElement).disabled).toBe(true)
  })

  it('下一项 / 上一项循环切换并更新计数与当前高亮', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '训练')
    expect(currentItems(wrapper)[0].attributes('data-subagent-index')).toBe('0')

    await wrapper.find('[data-testid="subagent-search-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 2 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-subagent-index')).toBe('2')

    await wrapper.find('[data-testid="subagent-search-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 3 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-subagent-index')).toBe('5')

    // 末尾继续下一条循环回第一条
    await wrapper.find('[data-testid="subagent-search-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 1 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-subagent-index')).toBe('0')

    // 第一条上一条循环到最后一条
    await wrapper.find('[data-testid="subagent-search-prev"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 3 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-subagent-index')).toBe('5')
  })

  it('输入框中按 Enter 作为下一条', async () => {
    const wrapper = await mountDialogReady()
    const input = await typeAndSearch(wrapper, '训练')
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 1 / 3 条')

    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 2 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-subagent-index')).toBe('2')

    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 3 / 3 条')

    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 1 / 3 条')
  })

  it('清除按钮重置输入、隐藏计数/结果并移除高亮类', async () => {
    const wrapper = await mountDialogReady()
    const input = await typeAndSearch(wrapper, '训练')
    expect(wrapper.find('[data-testid="subagent-search-clear"]').exists()).toBe(true)

    await wrapper.find('[data-testid="subagent-search-clear"]').trigger('click')
    await flushPromises()

    expect((input.element as HTMLInputElement).value).toBe('')
    expect(wrapper.find('[data-testid="subagent-search-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="subagent-search-results"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="subagent-search-prev"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="subagent-search-next"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="subagent-search-clear"]').exists()).toBe(false)
    expect(hitItems(wrapper)).toHaveLength(0)
    expect(currentItems(wrapper)).toHaveLength(0)
    // 时间线仍正常显示
    expect(eventItems(wrapper)).toHaveLength(7)
  })

  it('点击搜索结果跳转到对应匹配，当前高亮与 active 项同步', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '训练')
    expect(wrapper.find('[data-testid="subagent-search-result-0"]').element.parentElement?.classList.contains('active')).toBe(true)

    await wrapper.find('[data-testid="subagent-search-result-1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 2 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-subagent-index')).toBe('2')
    expect(wrapper.find('[data-testid="subagent-search-result-1"]').element.parentElement?.classList.contains('active')).toBe(true)
    expect(wrapper.find('[data-testid="subagent-search-result-0"]').element.parentElement?.classList.contains('active')).toBe(false)

    await wrapper.find('[data-testid="subagent-search-result-2"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 3 / 3 条')
    expect(currentItems(wrapper)[0].attributes('data-subagent-index')).toBe('5')
    expect(lastScroll().target.getAttribute('data-subagent-index')).toBe('5')
  })

  it('输入去抖 200ms 自动搜索', async () => {
    const wrapper = await mountDialogReady()
    const input = wrapper.find('[data-testid="subagent-search-input"]')
    await input.setValue('训练')
    expect(wrapper.find('[data-testid="subagent-search-count"]').exists()).toBe(false)
    await new Promise((r) => setTimeout(r, 260))
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 1 / 3 条')
    expect(hitItems(wrapper)).toHaveLength(3)
  })

  it('时间线更新后重新计算匹配并保持当前高亮在有效范围', async () => {
    vi.useFakeTimers()
    try {
      const initial = searchEvents()
      vi.mocked(api.get).mockImplementation((url: string) => {
        if (url === '/goals/4/subagents/9') return Promise.resolve(makeSubagent({ status: 'running' }) as any)
        if (url === '/goals/4/subagents/9/events?after_seq=0') {
          return Promise.resolve(eventsRes(initial, 'running') as any)
        }
        if (url === '/goals/4/subagents/9/events?after_seq=9') {
          return Promise.resolve(eventsRes([ev(10, 'text', { text: '新增事件：训练中断' })], 'done') as any)
        }
        return Promise.reject(new Error('unexpected ' + url))
      })
      const wrapper = mountDialog()
      await flushPromises()
      await typeAndSearch(wrapper, '训练')
      expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 1 / 3 条')

      await vi.advanceTimersByTimeAsync(2100)
      await flushPromises()

      expect(eventItems(wrapper)).toHaveLength(8)
      expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 1 / 4 条')
      expect(hitItems(wrapper).map((h: any) => h.attributes('data-subagent-index'))).toEqual(['0', '2', '5', '7'])
      expect(currentItems(wrapper)[0].attributes('data-subagent-index')).toBe('0')
    } finally {
      vi.useRealTimers()
    }
  })

  it('关闭并重新打开弹窗后搜索被重置', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '训练')
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 1 / 3 条')

    await wrapper.setProps({ modelValue: false })
    await flushPromises()
    mockDetail()
    await wrapper.setProps({ modelValue: true })
    await flushPromises()

    const input = wrapper.find('[data-testid="subagent-search-input"]')
    expect(input.exists()).toBe(true)
    expect((input.element as HTMLInputElement).value).toBe('')
    expect(wrapper.find('[data-testid="subagent-search-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="subagent-search-results"]').exists()).toBe(false)
    expect(hitItems(wrapper)).toHaveLength(0)
    expect(currentItems(wrapper)).toHaveLength(0)
  })

  it('切换到另一个子 Agent 后搜索被重置，不把旧查询带到新子 Agent', async () => {
    const wrapper = await mountDialogReady()
    await typeAndSearch(wrapper, '训练')
    expect(wrapper.find('[data-testid="subagent-search-count"]').text()).toBe('第 1 / 3 条')

    mockDetail(4, 10, makeSubagent({ id: 10, goal_id: 4, title: '另一个子 Agent' }), [
      ev(1, 'user', { text: '训练新的模型' }),
      ev(2, 'text', { text: '好的，开始训练' }),
    ])
    await wrapper.setProps({ subagentId: 10 })
    await flushPromises()

    expect(wrapper.find('[data-testid="subagent-title"]').text()).toBe('另一个子 Agent')
    const input = wrapper.find('[data-testid="subagent-search-input"]')
    expect((input.element as HTMLInputElement).value).toBe('')
    expect(wrapper.find('[data-testid="subagent-search-count"]').exists()).toBe(false)
    expect(hitItems(wrapper)).toHaveLength(0)
  })

  it('空事件与缺失字段不会导致搜索抛错', async () => {
    const wrapper = await mountDialogReady({}, [
      ev(1, 'status', {}),
      ev(2, 'tool_call', { id: 'x1' }),
      ev(3, 'tool_result', { id: 'x1', ok: false }),
    ])
    expect(eventItems(wrapper)).toHaveLength(2)
    await typeAndSearch(wrapper, '执行失败')
    expect(hitItems(wrapper).map((h: any) => h.attributes('data-subagent-index'))).toEqual(['1'])
    // 无名称工具回退为「未命名工具」类标签不崩溃（实际名称由解析器回退为「工具调用」）
    expect(wrapper.find('[data-testid="subagent-search-result-0"]').text()).toContain('工具·')
  })
})
