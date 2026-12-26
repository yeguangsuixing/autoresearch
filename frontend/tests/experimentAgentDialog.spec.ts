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
  steerExperimentAgentMessage: vi.fn(),
  stopExperimentAgent: vi.fn(),
}))

import { api, cancelExperimentAgentMessage, steerExperimentAgentMessage } from '../src/api/client'
import ExperimentAgentDialog from '../src/components/ExperimentAgentDialog.vue'
import ReportDrawer from '../src/components/ReportDrawer.vue'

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

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n)
}

/** 按前端规则解析：无时区后缀按 UTC，输出本地时区时间 */
function localClock(iso: string, withDate = false): string {
  // 后端 DTO 已统一输出东八区时间（无时区后缀），这里按字面量展示，不做时区换算
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?/.exec(iso)
  if (!m) return ''
  const clock = `${m[4]}:${m[5]}:${m[6] ?? '00'}`
  // 消息时间带日期：short 形态是「月-日 时:分:秒」
  return withDate ? `${m[1]}-${m[2]}-${m[3]} ${clock}` : `${m[2]}-${m[3]} ${clock}`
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

async function mountDialogReady(trace: ExperimentAgentTrace, props: Record<string, any> = {}) {
  const wrapper = mountDialog(trace, props)
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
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
  vi.useRealTimers()
})

describe('ExperimentAgentDialog 时间线', () => {
  it('按 call_id 合并 tool_call/tool_result 卡片，显示命令/路径摘要，成功折叠、失败展开', async () => {
    const events: ExperimentAgentEvent[] = [
      { seq: 1, type: 'user', content: '检查一下工作目录', status: 'sent' },
      { seq: 2, type: 'assistant', content: '**好的**，先列出文件。' },
      { seq: 3, type: 'tool_call', call_id: 'c1', name: 'run_bash', args: { command: 'ls -la /workspace' } },
      { seq: 4, type: 'tool_call', call_id: 'c2', name: 'read_file', args: { path: 'train.py' } },
      { seq: 5, type: 'tool_call', call_id: 'c3', name: 'search_files', args: { query: 'learning_rate', path: 'configs' } },
      { seq: 6, type: 'tool_result', call_id: 'c1', name: 'run_bash', ok: true, output: 'a.txt\nb.txt' },
      { seq: 7, type: 'tool_result', call_id: 'c2', name: 'read_file', ok: false, output: 'No such file: train.py' },
    ]
    const wrapper = await mountDialogReady(makeTrace({ events }))

    const tools = wrapper.findAll('[data-testid="exp-agent-tool"]')
    expect(tools.length).toBe(3)

    // run_bash：中文名 + command 摘要；成功时输出默认折叠
    expect(tools[0].text()).toContain('执行命令')
    expect(tools[0].text()).toContain('ls -la /workspace')
    expect(tools[0].text()).toContain('成功')
    const okOutput = tools[0].find('[data-testid="exp-agent-tool-output"]')
    expect(okOutput.exists()).toBe(true)
    expect(okOutput.attributes('open')).toBeUndefined()
    expect(okOutput.find('pre').text()).toContain('a.txt')

    // read_file：path 摘要；失败时输出默认展开
    expect(tools[1].text()).toContain('读取文件')
    expect(tools[1].text()).toContain('train.py')
    expect(tools[1].text()).toContain('失败')
    const failOutput = tools[1].find('[data-testid="exp-agent-tool-output"]')
    expect(failOutput.attributes('open')).toBeDefined()
    expect(failOutput.find('pre').text()).toContain('No such file: train.py')

    // search_files：query 摘要；结果未到达时显示执行中且无输出区
    expect(tools[2].text()).toContain('搜索文件')
    expect(tools[2].text()).toContain('learning_rate')
    expect(tools[2].text()).toContain('执行中…')
    expect(tools[2].find('[data-testid="exp-agent-tool-output"]').exists()).toBe(false)

    // 用户与助手气泡
    const userEvent = wrapper.find('[data-testid="exp-agent-event"][data-type="user"]')
    expect(userEvent.text()).toContain('我')
    expect(userEvent.text()).toContain('检查一下工作目录')
    const assistantEvent = wrapper.find('[data-testid="exp-agent-event"][data-type="assistant"]')
    expect(assistantEvent.text()).toContain('◉ 执行者 Agent')
    expect(assistantEvent.find('.bubble strong').text()).toBe('好的')
    expect(assistantEvent.text()).toContain('先列出文件')
  })

  it('queued 用户消息显示排队标签，sent 不显示', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        events: [
          { seq: 1, type: 'user', content: '先暂停训练，检查日志', status: 'queued' },
          { seq: 2, type: 'user', content: '继续训练', status: 'sent' },
        ],
      }),
    )
    const queued = wrapper.findAll('[data-testid="exp-agent-queued"]')
    expect(queued.length).toBe(1)
    expect(queued[0].text()).toBe('已插队 · 即将发送')
    const userEvents = wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')
    expect(userEvents.length).toBe(2)
    // 排队中的用户消息统一排在末尾
    expect(userEvents[0].find('[data-testid="exp-agent-queued"]').exists()).toBe(false)
    expect(userEvents[1].text()).toContain('先暂停训练，检查日志')
    expect(userEvents[1].find('[data-testid="exp-agent-queued"]').exists()).toBe(true)
  })

  it('渲染 compaction / error / status 事件', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        events: [
          {
            seq: 1,
            type: 'compaction',
            content: '较早的 6 条消息已压缩为摘要',
            meta: { before_tokens: 24000, after_tokens: 8000, kept: 4, folded: 6 },
          },
          { seq: 2, type: 'error', content: '模型请求超时' },
          { seq: 3, type: 'status', content: '执行者 Agent 已结束：训练完成' },
        ],
      }),
    )
    const compaction = wrapper.find('[data-testid="exp-agent-compaction"]')
    expect(compaction.exists()).toBe(true)
    expect(compaction.text()).toContain('上下文已自动压缩：较早的 6 条消息已压缩为摘要')
    expect(compaction.text()).toContain('24000 → 8000 tokens')
    expect(compaction.text()).toContain('保留 4 条')
    expect(compaction.text()).toContain('折叠 6 条')

    const err = wrapper.find('[data-testid="exp-agent-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toBe('模型请求超时')

    const statusEvent = wrapper.find('[data-testid="exp-agent-status-event"]')
    expect(statusEvent.text()).toBe('执行者 Agent 已结束：训练完成')

    expect(wrapper.findAll('[data-testid="exp-agent-event"]').length).toBe(3)
  })

  it('空回复重试 status 事件按时间顺序渲染，并显示东八区完整日期时间', async () => {
    const events: ExperimentAgentEvent[] = [
      {
        seq: 1,
        type: 'status',
        content: '模型首次返回空内容',
        ts: '2026-12-24T00:10:00+08:00',
        meta: { kind: 'empty_retry', outcome: 'empty', attempt: 0, limit: 2, terminal: '' },
      },
      {
        seq: 2,
        type: 'status',
        content: '空内容重试第 1/2 次：开始',
        ts: '2026-12-24T00:10:01+08:00',
        meta: { kind: 'empty_retry', outcome: 'start', attempt: 1, limit: 2, terminal: '' },
      },
      {
        seq: 3,
        type: 'status',
        content: '空内容重试第 1/2 次：成功',
        ts: '2026-12-24T00:10:03+08:00',
        meta: { kind: 'empty_retry', outcome: 'success', attempt: 1, limit: 2, terminal: '' },
      },
      {
        seq: 4,
        type: 'status',
        content: '执行者 Agent 已结束：训练完成',
        ts: '2026-12-24T00:10:04+08:00',
      },
    ]
    const wrapper = await mountDialogReady(makeTrace({ events }))

    const statusEvents = wrapper.findAll('[data-testid="exp-agent-event"][data-type="status"]')
    expect(statusEvents).toHaveLength(4)
    const lines = statusEvents.map((ev) => ev.find('[data-testid="exp-agent-status-event"]').text())
    expect(lines).toEqual([
      '模型首次返回空内容',
      '空内容重试第 1/2 次：开始',
      '空内容重试第 1/2 次：成功',
      '执行者 Agent 已结束：训练完成',
    ])

    const times = statusEvents.map((ev) => ev.find('[data-testid="exp-agent-event-time"]').text())
    expect(times).toEqual([
      localClock('2026-12-24T00:10:00+08:00', true),
      localClock('2026-12-24T00:10:01+08:00', true),
      localClock('2026-12-24T00:10:03+08:00', true),
      localClock('2026-12-24T00:10:04+08:00', true),
    ])
    expect(times).toEqual([
      '2026-12-24 00:10:00',
      '2026-12-24 00:10:01',
      '2026-12-24 00:10:03',
      '2026-12-24 00:10:04',
    ])
  })

  it('无记录时显示空提示，未配置上下文窗口时显示对应文案', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        status: 'none',
        active: false,
        context: { total: 0, used: 0, percent: 0, compact_ratio: 0.75, compact_trigger: 0, compactions: 0 },
        events: [],
      }),
    )
    expect(wrapper.find('[data-testid="exp-agent-empty"]').text()).toBe('该实验暂无 Agent 执行记录')
    expect(wrapper.find('[data-testid="exp-agent-context"]').text()).toBe('未配置上下文窗口')
    expect(wrapper.find('[data-testid="exp-agent-status"]').text()).toBe('无记录')
  })
})

describe('ExperimentAgentDialog 摘要展示去重', () => {
  const summaryMd = '## 结论\n\n已写入 **hello.txt**。'

  it('trace.summary 有值时头部不再渲染原文，保留运行信息按钮与模型/时间', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({ summary: summaryMd, events: [{ seq: 1, type: 'assistant', content: summaryMd }] }),
    )
    expect(wrapper.find('.exp-agent-summary').exists()).toBe(false)
    const meta = wrapper.find('.exp-agent-meta')
    expect(meta.text()).not.toContain('## 结论')
    expect(meta.text()).not.toContain('hello.txt')
    expect(meta.find('[data-testid="exp-agent-info-toggle"]').exists()).toBe(true)
    expect(meta.find('[data-testid="exp-agent-model"]').text()).toContain('gpt-test')
    expect(meta.text()).toContain('开始')
    expect(meta.text()).toContain('结束')
    // 最终回复仍在时间线气泡中以 Markdown 渲染
    const bubbles = wrapper.findAll('.bubble')
    expect(bubbles).toHaveLength(1)
    expect(bubbles[0].find('h2').text()).toBe('结论')
    expect(bubbles[0].find('strong').text()).toBe('hello.txt')
  })

  it('旧数据 status 事件与 summary 完全相同时过滤，只保留 assistant 气泡', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        summary: summaryMd,
        events: [
          { seq: 1, type: 'user', content: '开始实验' },
          { seq: 2, type: 'assistant', content: summaryMd },
          { seq: 3, type: 'status', content: summaryMd, status: 'done' },
        ],
      }),
    )
    expect(wrapper.findAll('[data-testid="exp-agent-status-event"]')).toHaveLength(0)
    expect(wrapper.findAll('[data-testid="exp-agent-event"][data-type="status"]')).toHaveLength(0)
    const events = wrapper.findAll('[data-testid="exp-agent-event"]')
    expect(events).toHaveLength(2)
    expect(events[1].attributes('data-type')).toBe('assistant')
    expect(events[1].find('.bubble strong').text()).toBe('hello.txt')
  })

  it('正常短 status 事件仍居中显示，标题与事件数量正确', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        summary: summaryMd,
        events: [
          { seq: 1, type: 'assistant', content: summaryMd },
          { seq: 2, type: 'status', content: '执行者 Agent 已完成', meta: { kind: 'done' } },
          { seq: 3, type: 'status', content: '模型首次返回空内容' },
        ],
      }),
    )
    const statusLines = wrapper.findAll('[data-testid="exp-agent-status-event"]')
    expect(statusLines.map((n) => n.text())).toEqual(['执行者 Agent 已完成', '模型首次返回空内容'])
    expect(statusLines[0].classes()).toContain('exp-agent-status-line')
    const events = wrapper.findAll('[data-testid="exp-agent-event"]')
    expect(events).toHaveLength(3)
    expect(events.map((e) => e.attributes('data-type'))).toEqual(['assistant', 'status', 'status'])
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('执行者 Agent · EXP-5')
  })
})

describe('ExperimentAgentDialog 头部与状态', () => {
  it('标题带 EXP 编号、状态标签、模型名与上下文占用', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({ status: 'running', active: true, events: [] }),
    )
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('执行者 Agent · EXP-5')
    const status = wrapper.find('[data-testid="exp-agent-status"]')
    expect(status.text()).toBe('运行中')
    expect(status.classes()).toContain('run')
    expect(wrapper.find('[data-testid="exp-agent-model"]').text()).toContain('gpt-test')

    const ctx = wrapper.find('[data-testid="exp-agent-context"]')
    expect(ctx.text()).toContain('12000/32000 tokens（37.5%）')
    expect(ctx.text()).toContain('触发阈值 22000')
    expect(ctx.text()).toContain('已压缩 1 次')
  })

  it('上下文行追加「上次思考 N tokens（输出）」，不改变占用百分比', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        events: [],
        context: {
          total: 32000,
          used: 12000,
          percent: 37.5,
          compact_ratio: 0.75,
          compact_trigger: 22000,
          compactions: 1,
          thinking_tokens: 900,
        },
      }),
    )
    const ctx = wrapper.find('[data-testid="exp-agent-context"]')
    expect(ctx.text()).toContain('已用 12000/32000 tokens（37.5%）')
    expect(ctx.text()).toContain('上次思考 900 tokens（输出）')

    const plain = await mountDialogReady(makeTrace({ events: [] }))
    expect(plain.find('[data-testid="exp-agent-context"]').text()).not.toContain('上次思考')
  })

  it('上下文行展示预算计算方式，缺少 calc 时隐藏', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        events: [],
        context: {
          total: 32000,
          used: 12000,
          percent: 37.5,
          compact_ratio: 0.75,
          compact_trigger: 22000,
          compactions: 1,
          budget: 29500,
          calc: {
            window: 32000,
            protocol: 900,
            max_output: 1600,
            thinking: 900,
            output_reserve: 1600,
            input_budget: 29500,
            compact_ratio: 0.75,
          },
        },
      }),
    )
    const calc = wrapper.find('[data-testid="exp-agent-context-calc"]')
    expect(calc.exists()).toBe(true)
    expect(calc.text()).toContain('输出预留 max(1600, 900)')
    expect(calc.text()).toContain('输入预算 29500')

    const plain = await mountDialogReady(makeTrace({ events: [] }))
    expect(plain.find('[data-testid="exp-agent-context-calc"]').exists()).toBe(false)
  })

  it('插队打断：被中止那一轮的 assistant 部分正文标记为已中止，meta.kind=steered 的 status 渲染为插队提示', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        events: [
          { seq: 1, type: 'user', content: '开始训练', status: 'sent' },
          { seq: 2, type: 'assistant', content: '正在启动训练脚本…', partial: true },
          { seq: 3, type: 'status', content: '用户新消息打断当前生成，开始新一轮', meta: { kind: 'steered' } },
          { seq: 4, type: 'user', content: '改为降低学习率', status: 'sent' },
          { seq: 5, type: 'assistant', content: '好的，已改为 lr=1e-4' },
        ],
      }),
    )
    const interrupted = wrapper.find('[data-testid="exp-agent-assistant-interrupted"]')
    expect(interrupted.exists()).toBe(true)
    expect(interrupted.text()).toBe('已中止（插队）')
    const assistantEvents = wrapper.findAll('[data-testid="exp-agent-event"][data-type="assistant"]')
    expect(assistantEvents).toHaveLength(2)
    expect(assistantEvents[0].find('[data-testid="exp-agent-assistant-interrupted"]').exists()).toBe(true)
    expect(assistantEvents[0].text()).toContain('正在启动训练脚本')
    expect(assistantEvents[1].find('[data-testid="exp-agent-assistant-interrupted"]').exists()).toBe(false)
    const steered = wrapper.find('[data-testid="exp-agent-steered"]')
    expect(steered.exists()).toBe(true)
    expect(steered.text()).toBe('已中断当前生成（插队）')
    // 插队 status 不再重复渲染为普通 status 行
    expect(wrapper.find('[data-testid="exp-agent-status-event"]').exists()).toBe(false)
  })

  it('无 serial 时标题为「执行者 Agent」，done / error 状态标签正确', async () => {
    const w1 = await mountDialogReady(makeTrace({ status: 'done', events: [] }), { serial: null })
    expect(w1.find('[data-testid="dialog-title"]').text()).toBe('执行者 Agent')
    expect(w1.find('[data-testid="exp-agent-status"]').text()).toBe('已完成')

    const w2 = await mountDialogReady(makeTrace({ status: 'error', error: '训练进程异常退出', events: [] }))
    expect(w2.find('[data-testid="exp-agent-status"]').text()).toBe('失败')
    expect(w2.find('[data-testid="exp-agent-trace-error"]').text()).toBe('停止原因：训练进程异常退出')
  })

  it('加载失败显示错误行并保留输入区禁用状态', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('网络错误'))
    const wrapper = mount(ExperimentAgentDialog, {
      props: { modelValue: true, experimentId: 123, serial: 5 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await flushPromises()
    expect(wrapper.find('[data-testid="exp-agent-load-error"]').text()).toBe('网络错误')
    expect(wrapper.find('[data-testid="exp-agent-empty"]').exists()).toBe(false)
    expect((wrapper.find('[data-testid="exp-agent-input"]').element as HTMLTextAreaElement).disabled).toBe(true)
    expect(wrapper.find('[data-testid="exp-agent-send-hint"]').text()).toBe('Agent 未在运行，无法发送消息')
  })

  it('切换实验时重置旧数据，迟到的旧请求结果不会覆盖新实验', async () => {
    let resolveOld: (v: ExperimentAgentTrace) => void = () => {}
    let resolveNew: (v: ExperimentAgentTrace) => void = () => {}
    vi.mocked(api.get)
      .mockReturnValueOnce(new Promise<ExperimentAgentTrace>((r) => (resolveOld = r)))
      .mockReturnValueOnce(new Promise<ExperimentAgentTrace>((r) => (resolveNew = r)))
    const wrapper = mount(ExperimentAgentDialog, {
      props: { modelValue: true, experimentId: 1, serial: 1 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await Promise.resolve()
    await wrapper.setProps({ experimentId: 2, serial: 2 })
    resolveNew(makeTrace({ experiment_id: 2, serial: 2, events: [{ seq: 1, type: 'status', content: 'EXP2 状态' }] }))
    await flushPromises()
    expect(wrapper.text()).toContain('EXP2 状态')
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('执行者 Agent · EXP-2')

    resolveOld(makeTrace({ experiment_id: 1, serial: 1, events: [{ seq: 1, type: 'status', content: 'EXP1 状态' }] }))
    await flushPromises()
    expect(wrapper.text()).toContain('EXP2 状态')
    expect(wrapper.text()).not.toContain('EXP1 状态')
  })
})

describe('ExperimentAgentDialog 发送消息', () => {
  it('运行中发送：调用插队接口 steer、清空输入并刷新 trace 显示插队消息', async () => {
    const initial = makeTrace({ status: 'running', active: true, events: [] })
    const updated = makeTrace({
      status: 'running',
      active: true,
      events: [{ seq: 12, type: 'user', content: '请检查训练日志', status: 'queued' }],
    })
    vi.mocked(api.get).mockResolvedValueOnce(initial).mockResolvedValue(updated)
    vi.mocked(steerExperimentAgentMessage).mockResolvedValue({ ok: true, steered: true, seq: 12 })
    const wrapper = mount(ExperimentAgentDialog, {
      props: { modelValue: true, experimentId: 123, serial: 5 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await flushPromises()

    const hint = wrapper.find('[data-testid="exp-agent-send-hint"]')
    expect(hint.text()).toBe('Agent 运行中发送会立即插队：中止当前生成并马上带上你的新消息开始下一轮')
    const input = wrapper.find('[data-testid="exp-agent-input"]')
    expect((input.element as HTMLTextAreaElement).disabled).toBe(false)
    await input.setValue('请检查训练日志')
    expect(wrapper.find('[data-testid="exp-agent-send"]').attributes('disabled')).toBeUndefined()

    await wrapper.find('[data-testid="exp-agent-send"]').trigger('click')
    await flushPromises()

    expect(steerExperimentAgentMessage).toHaveBeenCalledTimes(1)
    expect(steerExperimentAgentMessage).toHaveBeenCalledWith(123, { text: '请检查训练日志' })
    expect(api.post).not.toHaveBeenCalled()
    expect((input.element as HTMLTextAreaElement).value).toBe('')
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(api.get).toHaveBeenLastCalledWith('/experiments/123/agent-trace')
    expect(wrapper.find('[data-testid="exp-agent-queued"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('请检查训练日志')
  })

  it('发送失败（409）显示行内错误并保留输入', async () => {
    const trace = makeTrace({ status: 'running', active: true, events: [] })
    vi.mocked(api.get).mockResolvedValue(trace)
    vi.mocked(steerExperimentAgentMessage).mockRejectedValue(new Error('执行者 Agent 未在运行，无法发送消息'))
    const wrapper = await mountDialogReady(trace)
    const input = wrapper.find('[data-testid="exp-agent-input"]')
    await input.setValue('稍后再试')
    await wrapper.find('[data-testid="exp-agent-send"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="exp-agent-send-error"]').text()).toBe('执行者 Agent 未在运行，无法发送消息')
    expect((input.element as HTMLTextAreaElement).value).toBe('稍后再试')
    expect(api.get).toHaveBeenCalledTimes(1)
  })

  it('发送中防重复提交', async () => {
    const trace = makeTrace({ status: 'running', active: true, events: [] })
    vi.mocked(api.get).mockResolvedValue(trace)
    let resolvePost: (v: any) => void = () => {}
    vi.mocked(steerExperimentAgentMessage).mockReturnValue(new Promise((r) => (resolvePost = r)))
    const wrapper = await mountDialogReady(trace)
    await wrapper.find('[data-testid="exp-agent-input"]').setValue('消息一')
    const btn = wrapper.find('[data-testid="exp-agent-send"]')
    await btn.trigger('click')
    await btn.trigger('click')
    await Promise.resolve()
    expect(steerExperimentAgentMessage).toHaveBeenCalledTimes(1)
    expect(btn.attributes('disabled')).toBeDefined()
    resolvePost({ ok: true, steered: true, seq: 1 })
    await flushPromises()
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="exp-agent-send-error"]').exists()).toBe(false)
  })

  it('非 active 时输入与发送禁用，点击不调用 POST', async () => {
    const trace = makeTrace({ status: 'done', active: false, events: [] })
    const wrapper = await mountDialogReady(trace)
    const input = wrapper.find('[data-testid="exp-agent-input"]')
    expect((input.element as HTMLTextAreaElement).disabled).toBe(true)
    expect(wrapper.find('[data-testid="exp-agent-send"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-testid="exp-agent-send-hint"]').text()).toBe('Agent 未在运行，无法发送消息')
    await wrapper.find('[data-testid="exp-agent-send"]').trigger('click')
    await flushPromises()
    expect(api.post).not.toHaveBeenCalled()
    expect(steerExperimentAgentMessage).not.toHaveBeenCalled()
  })
})

describe('ExperimentAgentDialog 轮询', () => {
  it('运行中每 1000ms 轮询，关闭弹窗与卸载后停止', async () => {
    vi.useFakeTimers()
    const running = makeTrace({ status: 'running', active: true, events: [] })
    vi.mocked(api.get).mockResolvedValue(running)
    const wrapper = mount(ExperimentAgentDialog, {
      props: { modelValue: true, experimentId: 123, serial: 5 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await vi.advanceTimersByTimeAsync(0)
    await Promise.resolve()
    expect(api.get).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(1000)
    await Promise.resolve()
    expect(api.get).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(1000)
    await Promise.resolve()
    expect(api.get).toHaveBeenCalledTimes(3)

    // 关闭弹窗后不再轮询
    await wrapper.setProps({ modelValue: false })
    await vi.advanceTimersByTimeAsync(3000)
    expect(api.get).toHaveBeenCalledTimes(3)

    // 重新打开立即请求并恢复轮询
    await wrapper.setProps({ modelValue: true })
    await vi.advanceTimersByTimeAsync(0)
    await Promise.resolve()
    expect(api.get).toHaveBeenCalledTimes(4)
    await vi.advanceTimersByTimeAsync(1000)
    await Promise.resolve()
    expect(api.get).toHaveBeenCalledTimes(5)

    // 组件卸载后停止
    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(3000)
    expect(api.get).toHaveBeenCalledTimes(5)
  })

  it('非运行状态不轮询', async () => {
    vi.useFakeTimers()
    const done = makeTrace({ status: 'done', active: false, events: [] })
    vi.mocked(api.get).mockResolvedValue(done)
    const wrapper = mount(ExperimentAgentDialog, {
      props: { modelValue: true, experimentId: 123, serial: 5 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await vi.advanceTimersByTimeAsync(0)
    await Promise.resolve()
    expect(api.get).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(5000)
    expect(api.get).toHaveBeenCalledTimes(1)
  })
})

describe('ExperimentAgentDialog 事件时间与工具耗时', () => {
  it('各类事件显示本地时区 yyyy-MM-dd HH:mm:ss，缺失 ts 回退执行开始时间，非法 ts 不显示时间', async () => {
    const events: ExperimentAgentEvent[] = [
      { seq: 1, type: 'user', content: '你好', status: 'sent', ts: '2026-12-23T07:00:01' },
      { seq: 2, type: 'assistant', content: '收到', ts: '2026-12-23T07:00:02' },
      { seq: 3, type: 'tool_call', call_id: 'c1', name: 'run_bash', args: { command: 'ls' }, ts: '2026-12-23T07:00:03' },
      { seq: 4, type: 'tool_result', call_id: 'c1', name: 'run_bash', ok: true, output: 'ok', ts: '2026-12-23T07:00:05' },
      { seq: 5, type: 'compaction', content: '较早过程已压缩', ts: '2026-12-23 07:00:06' },
      { seq: 6, type: 'status', content: 'Agent 已结束', ts: '2026-12-23T07:00:07' },
      { seq: 7, type: 'error', content: '执行失败', ts: 'not-a-time' },
    ]
    const wrapper = await mountDialogReady(makeTrace({ events }))

    const timeOf = (type: string) =>
      wrapper.find(`[data-testid="exp-agent-event"][data-type="${type}"] [data-testid="exp-agent-event-time"]`)

    expect(timeOf('user').text()).toBe(localClock('2026-12-23T07:00:01', true))
    expect(timeOf('assistant').text()).toBe(localClock('2026-12-23T07:00:02', true))
    expect(timeOf('tool').text()).toBe(localClock('2026-12-23T07:00:03', true))
    expect(timeOf('compaction').text()).toBe(localClock('2026-12-23 07:00:06', true))
    expect(timeOf('status').text()).toBe(localClock('2026-12-23T07:00:07', true))

    // 非法时间不渲染时间元素，事件本身仍正常显示
    const errorEvent = wrapper.find('[data-testid="exp-agent-event"][data-type="error"]')
    expect(errorEvent.find('[data-testid="exp-agent-event-time"]').exists()).toBe(false)
    expect(errorEvent.find('[data-testid="exp-agent-error"]').text()).toBe('执行失败')
    expect(wrapper.text()).not.toContain('Invalid Date')
  })

  it('工具耗时优先 meta.duration_ms，否则用 tool_call/tool_result 时间差，取不到不显示', async () => {
    const events: ExperimentAgentEvent[] = [
      { seq: 1, type: 'tool_call', call_id: 'c1', name: 'run_bash', args: { command: 'sleep 1' }, ts: '2026-12-23T07:00:00.000' },
      { seq: 2, type: 'tool_result', call_id: 'c1', name: 'run_bash', ok: true, output: 'done', ts: '2026-12-23T07:00:01.500' },
      { seq: 3, type: 'tool_call', call_id: 'c2', name: 'read_file', args: { path: 'a.py' }, ts: '2026-12-23T07:01:00' },
      {
        seq: 4,
        type: 'tool_result',
        call_id: 'c2',
        name: 'read_file',
        ok: true,
        output: 'x',
        ts: '2026-12-23T07:01:03',
        meta: { duration_ms: 420 },
      },
      { seq: 5, type: 'tool_call', call_id: 'c3', name: 'list_files', args: { path: '.' } },
      { seq: 6, type: 'tool_result', call_id: 'c3', name: 'list_files', ok: true, output: 'a' },
    ]
    const wrapper = await mountDialogReady(makeTrace({ events }))
    const tools = wrapper.findAll('[data-testid="exp-agent-tool"]')
    expect(tools.length).toBe(3)

    expect(tools[0].find('[data-testid="exp-agent-tool-duration"]').text()).toBe('耗时 1.5 秒')
    expect(tools[1].find('[data-testid="exp-agent-tool-duration"]').text()).toBe('耗时 420 ms')
    expect(tools[2].find('[data-testid="exp-agent-tool-duration"]').exists()).toBe(false)
  })
})

describe('ExperimentAgentDialog 运行信息', () => {
  function richTrace(overrides: Partial<ExperimentAgentTrace> = {}): ExperimentAgentTrace {
    return makeTrace({
      system_prompt: '你是执行者 Agent。\n请谨慎执行命令。',
      user_prompt: '请帮我训练模型',
      tools: [
        { name: 'run_bash', description: '执行 shell 命令', parameters: { type: 'object', properties: { command: { type: 'string' } } } },
        { name: 'read_file', description: '读取文件' },
      ],
      params: { temperature: 0.2, max_output_tokens: 4096, max_tool_rounds: 8, context_tokens: 128000, compact_ratio: 0.75 },
      runtime: { mode: 'remote', env: 'gpu-01', workspace: '/workspace/proj', rounds: 3, tool_calls: 7, duration_ms: 65000 },
      events: [],
      ...overrides,
    })
  }

  it('默认收起，展开后渲染运行环境、参数、轮次、system prompt 与工具清单', async () => {
    const trace = richTrace()
    const wrapper = await mountDialogReady(trace)
    expect(wrapper.find('[data-testid="exp-agent-info"]').exists()).toBe(false)
    const toggle = wrapper.find('[data-testid="exp-agent-info-toggle"]')
    expect(toggle.text()).toContain('运行信息')
    expect(toggle.attributes('aria-expanded')).toBe('false')

    await toggle.trigger('click')
    const panel = wrapper.find('[data-testid="exp-agent-info"]')
    expect(panel.exists()).toBe(true)
    expect(toggle.attributes('aria-expanded')).toBe('true')

    const runtime = panel.find('[data-testid="exp-agent-info-runtime"]')
    expect(runtime.text()).toContain('远端')
    expect(runtime.text()).toContain('gpu-01')
    expect(runtime.text()).toContain('/workspace/proj')
    expect(runtime.text()).toContain('总耗时')
    expect(runtime.text()).toContain('1 分 5 秒')
    expect(runtime.text()).toContain(localClock('2026-12-23T07:00:00', true))

    const params = panel.find('[data-testid="exp-agent-info-params"]').text()
    expect(params).toContain('temperature')
    expect(params).toContain('0.2')
    expect(params).toContain('max_output_tokens')
    expect(params).toContain('4096')
    expect(params).toContain('max_tool_rounds')
    expect(params).toContain('context_tokens')
    expect(params).toContain('128000')
    expect(params).toContain('compact_ratio')

    const rounds = panel.find('[data-testid="exp-agent-info-rounds"]').text()
    expect(rounds).toContain('rounds')
    expect(rounds).toContain('3')
    expect(rounds).toContain('tool_calls')
    expect(rounds).toContain('7')

    const prompt = panel.find('[data-testid="exp-agent-system-prompt"]')
    expect(prompt.text()).toContain('你是执行者 Agent')
    expect(panel.find('[data-testid="exp-agent-user-prompt"]').text()).toBe('请帮我训练模型')

    // 工具清单默认只显示数量与名字预览，点按钮才展开
    const toolsSection = panel.find('[data-testid="exp-agent-info-tools"]')
    expect(toolsSection.text()).toContain('可用工具（2）')
    expect(panel.findAll('[data-testid="exp-agent-tool-item"]')).toHaveLength(0)
    expect(panel.find('[data-testid="exp-agent-tools-preview"]').text()).toContain('run_bash')
    expect(panel.find('[data-testid="exp-agent-tools-preview"]').text()).toContain('read_file')

    await panel.find('[data-testid="exp-agent-tools-toggle"]').trigger('click')
    expect(panel.find('[data-testid="exp-agent-tools-toggle"]').text()).toContain('收起工具清单')

    const tools = panel.findAll('[data-testid="exp-agent-tool-item"]')
    expect(tools.length).toBe(2)
    expect(tools[0].text()).toContain('run_bash')
    expect(tools[0].find('.tool-title').text()).toBe('执行命令')
    expect(tools[0].text()).toContain('执行 shell 命令')
    const paramsDetails = tools[0].find('[data-testid="exp-agent-tool-params"]')
    expect(paramsDetails.exists()).toBe(true)
    expect(paramsDetails.attributes('open')).toBeUndefined()
    expect(paramsDetails.find('pre').text()).toContain('"command"')
    expect(tools[1].find('[data-testid="exp-agent-tool-params"]').exists()).toBe(false)
  })

  it('会话未记录工具清单时回退展示当前可用工具，并标注来源', async () => {
    const trace = makeTrace({
      tools_source: 'current',
      tools: [
        { name: 'list_files', description: '列出目录中的文件与子目录（只读）。', parameters: { type: 'object', properties: { path: { type: 'string' } } } },
        { name: 'run_bash', description: '执行 shell 命令', parameters: {} },
      ],
    })
    const wrapper = await mountDialogReady(trace)
    await wrapper.find('[data-testid="exp-agent-info-toggle"]').trigger('click')

    const section = wrapper.find('[data-testid="exp-agent-info-tools"]')
    expect(section.exists()).toBe(true)
    expect(section.text()).toContain('可用工具（2）')
    expect(wrapper.find('[data-testid="exp-agent-tools-source"]').text()).toContain('当前执行者 Agent 可调用的工具')

    await wrapper.find('[data-testid="exp-agent-tools-toggle"]').trigger('click')
    const items = wrapper.findAll('[data-testid="exp-agent-tool-item"]')
    expect(items.length).toBe(2)
    expect(items[0].find('.tool-title').text()).toBe('列出文件')
    expect(items[1].find('.tool-title').text()).toBe('执行命令')
  })

  it('运行信息按工具聚合调用次数，可展开查看具体工具', async () => {
    const events: ExperimentAgentEvent[] = [
      { seq: 1, type: 'tool_call', call_id: 'c1', name: 'read_file', args: { path: 'a.py' } },
      { seq: 2, type: 'tool_result', call_id: 'c1', name: 'read_file', ok: true, output: 'ok' },
      { seq: 3, type: 'tool_call', call_id: 'c2', name: 'read_file', args: { path: 'b.py' } },
      { seq: 4, type: 'tool_result', call_id: 'c2', name: 'read_file', ok: false, output: 'missing' },
      { seq: 5, type: 'tool_call', call_id: 'c3', name: 'run_bash', args: { command: 'ls' } },
      { seq: 6, type: 'tool_result', call_id: 'c3', name: 'run_bash', ok: true, output: 'a.py' },
    ]
    const trace = makeTrace({ events, runtime: { tool_calls: 3, rounds: 2 } as any })
    const wrapper = await mountDialogReady(trace)
    await wrapper.find('[data-testid="exp-agent-info-toggle"]').trigger('click')
    const panel = wrapper.find('[data-testid="exp-agent-info"]')

    const section = panel.find('[data-testid="exp-agent-info-tool-usage"]')
    expect(section.exists()).toBe(true)
    expect(section.text()).toContain('工具调用（3）')
    expect(panel.find('[data-testid="exp-agent-tool-usage-item"]').exists()).toBe(false)
    const preview = panel.find('[data-testid="exp-agent-tool-usage-preview"]').text()
    expect(preview).toContain('read_file × 2')
    expect(preview).toContain('run_bash × 1')

    await panel.find('[data-testid="exp-agent-tool-usage-toggle"]').trigger('click')
    const items = panel.findAll('[data-testid="exp-agent-tool-usage-item"]')
    expect(items).toHaveLength(2)
    expect(items[0].text()).toContain('read_file')
    expect(items[0].text()).toContain('× 2')
    expect(items[0].text()).toContain('1 次失败')
    expect(items[1].text()).toContain('run_bash')
  })

  it('system prompt 复制按钮写入剪贴板并给出反馈', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    try {
      const trace = richTrace()
      const wrapper = await mountDialogReady(trace)
      await wrapper.find('[data-testid="exp-agent-info-toggle"]').trigger('click')
      const copyBtn = wrapper.find('[data-testid="exp-agent-copy-prompt"]')
      expect(copyBtn.text()).toBe('复制')
      await copyBtn.trigger('click')
      await flushPromises()
      expect(writeText).toHaveBeenCalledWith(trace.system_prompt)
      expect(copyBtn.text()).toBe('已复制')
    } finally {
      Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true })
    }
  })

  it('新增字段全部缺失时展开不报错，不渲染 undefined/null，隐藏空块', async () => {
    const wrapper = await mountDialogReady(makeTrace({ events: [{ seq: 1, type: 'status', content: 'Agent 已结束' }] }))
    await wrapper.find('[data-testid="exp-agent-info-toggle"]').trigger('click')
    const panel = wrapper.find('[data-testid="exp-agent-info"]')
    expect(panel.exists()).toBe(true)

    // 仅有模型/开始/结束/总耗时（由时间差推导），其余块隐藏
    expect(panel.find('[data-testid="exp-agent-info-system-prompt"]').exists()).toBe(false)
    expect(panel.find('[data-testid="exp-agent-info-user-prompt"]').exists()).toBe(false)
    expect(panel.find('[data-testid="exp-agent-info-tools"]').exists()).toBe(false)
    expect(panel.find('[data-testid="exp-agent-info-params"]').exists()).toBe(false)
    expect(panel.find('[data-testid="exp-agent-info-rounds"]').exists()).toBe(false)
    expect(panel.text()).not.toContain('undefined')
    expect(panel.text()).not.toContain('null')
    expect(wrapper.find('[data-testid="exp-agent-status-event"]').text()).toBe('Agent 已结束')
  })

  it('完全无运行信息时显示兜底文案；runtime/params 为 null 不报错', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        model: '',
        started_at: null,
        finished_at: null,
        runtime: null,
        params: null,
        tools: [],
        events: [],
      }),
    )
    await wrapper.find('[data-testid="exp-agent-info-toggle"]').trigger('click')
    const panel = wrapper.find('[data-testid="exp-agent-info"]')
    expect(panel.find('[data-testid="exp-agent-info-empty"]').text()).toBe('该实验暂无可展示的运行信息')
    expect(panel.text()).not.toContain('undefined')
    expect(panel.text()).not.toContain('null')
  })

  it('头部开始/结束时间显示为本地时区 yyyy-MM-dd HH:mm:ss', async () => {
    const wrapper = await mountDialogReady(makeTrace())
    const meta = wrapper.find('.exp-agent-meta').text()
    expect(meta).toContain(`开始 ${localClock('2026-12-23T07:00:00', true)}`)
    expect(meta).toContain(`结束 ${localClock('2026-12-23T07:05:00', true)}`)
  })
})

describe('ReportDrawer 入口', () => {
  it('报告头部按钮打开执行者 Agent 过程对话框并传入当前实验', async () => {
    const report: any = {
      mode: 'sim',
      experiment: { id: 123, kind_name: '训练', warm: false },
      goal_id: 1,
      project_id: 1,
      project_name: '测试项目',
      goal_name: '测试目标',
      metric_names: [],
      target: [],
      guide: '',
      header: {
        id: 123,
        serial: 5,
        title: '实验报告',
        status: '已完成',
        live: false,
        benchmark: null,
        time: '2026-12-23 07:00',
        duration: '1 分钟',
        parent_label: '基线',
        agent_slot: 1,
        metrics: null,
        prev: [],
      },
      sections: [],
    }
    const trace = makeTrace({ events: [{ seq: 1, type: 'status', content: 'Agent 已结束' }] })
    vi.mocked(api.get).mockImplementation((path: string) => {
      if (path === '/experiments/123/report') return Promise.resolve(report)
      if (path === '/experiments/123/agent-trace') return Promise.resolve(trace)
      return Promise.resolve({})
    })
    const wrapper = mount(ReportDrawer, {
      props: { modelValue: true, experimentId: 123 },
      global: { stubs: { teleport: true, 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await flushPromises()

    const btn = wrapper.find('[data-testid="open-exp-agent"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toBe('Agent 过程')
    expect(wrapper.find('[data-testid="exp-agent-dialog"]').exists()).toBe(false)

    await btn.trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/experiments/123/agent-trace')
    expect(wrapper.find('[data-testid="exp-agent-dialog"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('执行者 Agent · EXP-5')
    expect(wrapper.text()).toContain('Agent 已结束')
  })

  it('思考过程：reasoning 事件作为独立条目渲染，空内容跳过且其他事件不回归', async () => {
    const trace = makeTrace({
      events: [
        { seq: 1, type: 'user', content: '分析实验', status: 'sent' },
        { seq: 2, type: 'reasoning', content: '第一步：查看指标。\n第二步：对比基线。' },
        { seq: 3, type: 'reasoning', content: '   ' },
        { seq: 4, type: 'assistant', content: '分析完成' },
        { seq: 5, type: 'tool_call', call_id: 'c1', name: 'run_bash', args: { command: 'ls' } },
        { seq: 6, type: 'tool_result', call_id: 'c1', name: 'run_bash', ok: true, output: 'a.py' },
      ],
    })
    const wrapper = await mountDialogReady(trace)
    const events = wrapper.findAll('[data-testid="exp-agent-event"]')
    const reasoningEvents = events.filter((e) => e.attributes('data-type') === 'reasoning')
    expect(reasoningEvents).toHaveLength(1)
    expect(reasoningEvents[0].find('[data-testid="reasoning-block"]').exists()).toBe(true)
    expect(reasoningEvents[0].find('[data-testid="reasoning-text"]').text()).toBe('第一步：查看指标。\n第二步：对比基线。')
    expect(events.filter((e) => e.attributes('data-type') === 'assistant')).toHaveLength(1)
    expect(wrapper.findAll('[data-testid="exp-agent-tool"]')).toHaveLength(1)
    expect(wrapper.find('[data-testid="exp-agent-tool"]').text()).toContain('a.py')
  })

  it('思考过程：无 reasoning 事件的旧 trace 不渲染空思考块', async () => {
    const trace = makeTrace({ events: [{ seq: 1, type: 'assistant', content: '旧记录' }] })
    const wrapper = await mountDialogReady(trace)
    expect(wrapper.find('[data-testid="reasoning-block"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="exp-agent-event"]')).toHaveLength(1)
  })
})

describe('ExperimentAgentDialog 完整时间与原始顺序', () => {
  it('reasoning/assistant/tool 按 trace 原始顺序渲染，各条目显示完整日期时间，缺失 ts 回退执行开始时间', async () => {
    const events: ExperimentAgentEvent[] = [
      { seq: 1, type: 'reasoning', content: '思考一', ts: '2026-12-24T00:10:00+08:00' },
      { seq: 2, type: 'assistant', content: '正文一', ts: '2026-12-24T00:10:01+08:00' },
      { seq: 3, type: 'tool_call', call_id: 'c1', name: 'run_bash', args: { command: 'ls' }, ts: '2026-12-24T00:10:02+08:00' },
      { seq: 4, type: 'tool_result', call_id: 'c1', name: 'run_bash', ok: true, output: 'ok', ts: '2026-12-24T00:10:03+08:00' },
      { seq: 5, type: 'reasoning', content: '思考二（无 ts）' },
      { seq: 6, type: 'assistant', content: '正文二', ts: '2026-12-24T00:10:05+08:00' },
    ]
    const wrapper = await mountDialogReady(makeTrace({ events }))
    const kinds = wrapper.findAll('[data-testid="exp-agent-event"]').map((e) => e.attributes('data-type'))
    expect(kinds).toEqual(['reasoning', 'assistant', 'tool', 'reasoning', 'assistant'])

    const reasoningEvents = wrapper.findAll('[data-testid="exp-agent-event"][data-type="reasoning"]')
    expect(reasoningEvents[0].find('[data-testid="reasoning-time"]').text()).toBe(localClock('2026-12-24T00:10:00+08:00', true))
    expect(reasoningEvents[0].find('[data-testid="exp-agent-event-time"]').text()).toBe(localClock('2026-12-24T00:10:00+08:00', true))
    // 缺失 ts 回退到 trace.started_at
    expect(reasoningEvents[1].find('[data-testid="reasoning-time"]').text()).toBe(localClock('2026-12-23T07:00:00', true))
    expect(reasoningEvents[1].find('[data-testid="exp-agent-event-time"]').text()).toBe(localClock('2026-12-23T07:00:00', true))

    const assistants = wrapper.findAll('[data-testid="exp-agent-event"][data-type="assistant"]')
    expect(assistants[0].find('[data-testid="exp-agent-event-time"]').text()).toBe(localClock('2026-12-24T00:10:01+08:00', true))
    expect(assistants[1].find('[data-testid="exp-agent-event-time"]').text()).toBe(localClock('2026-12-24T00:10:05+08:00', true))
    const tool = wrapper.find('[data-testid="exp-agent-event"][data-type="tool"]')
    expect(tool.find('[data-testid="exp-agent-event-time"]').text()).toBe(localClock('2026-12-24T00:10:02+08:00', true))
    // 时间均包含年份，不是 MM-DD 短格式
    for (const el of wrapper.findAll('[data-testid="exp-agent-event-time"]')) {
      expect(el.text()).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/)
    }
  })
})

describe('ExperimentAgentDialog 任务书快照', () => {
  const longGuide = 'A'.repeat(300)
  const ctx = {
    项目: '视觉项目',
    目标: '提升 mAP',
    方向: '增强数据增广',
    实验: 3,
    优化策略: '优先小改动',
    人工指导: longGuide,
  }
  const ctxText = JSON.stringify(ctx, null, 2)
  const snapshotSections = [
    {
      key: 'system',
      label: 'System Prompt',
      note: '个人 Agent 设置中的全局系统规则',
      text: '你是研究助手。',
    },
    {
      key: 'role',
      label: '角色模板',
      note: '「协调者 → 执行者 Agent」场景模板，可在 Agent 设置中修改',
      text: '你是协调者指定的实验执行者。',
    },
    {
      key: 'context',
      label: '上下文（仅作数据）',
      note: '派发时冻结的目标、项目与实验上下文',
      text: ctxText,
      context: ctx,
    },
  ]

  it('按三段展示并标注含义，上下文逐项给出中文说明与原文折叠', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        prompt_snapshot: '原始任务书',
        prompt_sections: snapshotSections,
        system_prompt: 'SYS-RUNTIME',
        user_prompt: 'USER-FIRST-ROUND',
      }),
    )
    await wrapper.find('[data-testid="exp-agent-info-toggle"]').trigger('click')
    const panel = wrapper.find('[data-testid="exp-agent-info"]')
    const snapshot = panel.find('[data-testid="exp-agent-info-prompt-snapshot"]')
    expect(snapshot.exists()).toBe(true)
    expect(snapshot.text()).toContain('派发时固化；以下按任务书结构分段标注')

    const systemSec = snapshot.find('[data-testid="exp-agent-prompt-sec-system"]')
    const roleSec = snapshot.find('[data-testid="exp-agent-prompt-sec-role"]')
    const ctxSec = snapshot.find('[data-testid="exp-agent-prompt-sec-context"]')
    expect(systemSec.exists()).toBe(true)
    expect(roleSec.exists()).toBe(true)
    expect(ctxSec.exists()).toBe(true)
    expect(systemSec.text()).toContain('System Prompt')
    expect(systemSec.text()).toContain('个人 Agent 设置中的全局系统规则')
    expect(roleSec.text()).toContain('角色模板')
    expect(roleSec.text()).toContain('「协调者 → 执行者 Agent」场景模板，可在 Agent 设置中修改')
    expect(ctxSec.text()).toContain('上下文（仅作数据）')
    expect(ctxSec.text()).toContain('派发时冻结的目标、项目与实验上下文')
    expect(systemSec.find('[data-testid="exp-agent-prompt-system"]').text()).toBe('你是研究助手。')

    // 上下文关键字段：中文 key + 说明 + 长文本截断
    const fields = ctxSec.find('[data-testid="exp-agent-prompt-context-fields"]')
    expect(fields.exists()).toBe(true)
    expect(fields.text()).toContain('研究项目名称')
    expect(fields.text()).toContain('本次研究目标名称')
    expect(fields.text()).toContain('本次实验尝试的改动方向')
    expect(fields.text()).toContain('协调者给出的优化策略提示')
    expect(fields.text()).toContain('研究者补充的人工指导')
    expect(fields.text()).toContain('A'.repeat(240) + '…')
    expect(fields.find('details').exists()).toBe(true)
    // 原始 JSON 折叠保留
    expect(ctxSec.find('[data-testid="exp-agent-prompt-context-json"]').exists()).toBe(true)

    // 任务书快照排在 System Prompt 之前，并说明 System/User 的定位
    const html = panel.html()
    expect(html.indexOf('exp-agent-info-prompt-snapshot')).toBeLessThan(html.indexOf('exp-agent-info-system-prompt'))
    expect(panel.text()).toContain('本次实验实际使用的 system 规则')
    expect(panel.text()).toContain('首轮 user 消息（上下文 + 任务尾部），不等于完整任务书')
    expect(panel.find('[data-testid="exp-agent-system-prompt"]').text()).toBe('SYS-RUNTIME')
    expect(panel.find('[data-testid="exp-agent-user-prompt"]').text()).toBe('USER-FIRST-ROUND')
  })

  it('旧后端仅返回 prompt_snapshot 时回退为一段任务书原文', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({ prompt_snapshot: '旧任务书原文\n上下文（仅作数据）\n{}', prompt_sections: [] }),
    )
    await wrapper.find('[data-testid="exp-agent-info-toggle"]').trigger('click')
    const snapshot = wrapper.find('[data-testid="exp-agent-info-prompt-snapshot"]')
    expect(snapshot.exists()).toBe(true)
    const raw = snapshot.find('[data-testid="exp-agent-prompt-sec-raw"]')
    expect(raw.exists()).toBe(true)
    expect(raw.text()).toContain('任务书原文')
    expect(raw.find('[data-testid="exp-agent-prompt-raw"]').text()).toContain('旧任务书原文')
  })

  it('快照为空时隐藏区块，无其他运行信息时仍显示兜底文案', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        model: '',
        started_at: null,
        finished_at: null,
        runtime: null,
        params: null,
        tools: [],
        events: [],
        prompt_snapshot: '',
        prompt_sections: [],
      }),
    )
    await wrapper.find('[data-testid="exp-agent-info-toggle"]').trigger('click')
    const panel = wrapper.find('[data-testid="exp-agent-info"]')
    expect(panel.find('[data-testid="exp-agent-info-prompt-snapshot"]').exists()).toBe(false)
    expect(panel.find('[data-testid="exp-agent-info-empty"]').exists()).toBe(true)
  })
})

describe('ExperimentAgentDialog 上下文分段统计', () => {
  it('按类型展示分段条与占比图例，并单独显示剩余额度', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({
        events: [],
        context: {
          total: 32000,
          used: 12000,
          percent: 37.5,
          compact_ratio: 0.75,
          compact_trigger: 22000,
          compactions: 1,
          parts: [
            { key: 'system', label: 'System Prompt', tokens: 2000, percent: 6.3 },
            { key: 'tools', label: '工具定义', tokens: 3000, percent: 9.4 },
            { key: 'context', label: '任务上下文', tokens: 4000, percent: 12.5 },
            { key: 'summary', label: '压缩摘要', tokens: 0, percent: 0 },
            { key: 'messages', label: '对话消息', tokens: 3000, percent: 9.4 },
          ],
        },
      }),
    )
    const legend = wrapper.find('[data-testid="exp-agent-context-legend"]')
    expect(legend.exists()).toBe(true)
    expect(legend.text()).toContain('System Prompt 6.3%')
    expect(legend.text()).toContain('工具定义 9.4%')
    expect(legend.text()).toContain('任务上下文 12.5%')
    expect(legend.text()).toContain('压缩摘要 0%')
    expect(legend.text()).toContain('对话消息 9.4%')
    expect(legend.text()).toContain('剩余 62.5%')

    const sys = wrapper.find('[data-testid="exp-agent-context-seg-system"]')
    expect(sys.exists()).toBe(true)
    expect(sys.attributes('style')).toContain('width: 6.25%')
    expect(sys.attributes('title')).toBe('System Prompt: 2000 tokens (6.3%)')
    expect(wrapper.find('[data-testid="exp-agent-context-seg-tools"]').attributes('style')).toContain('width: 9.375%')
    const free = wrapper.find('[data-testid="exp-agent-context-seg-free"]')
    expect(free.exists()).toBe(true)
    expect(free.attributes('style')).toContain('width: 62.5%')
  })

  it('旧响应缺少 parts 时不展示分段图例，仍保留原占用条', async () => {
    const wrapper = await mountDialogReady(makeTrace({ events: [] }))
    expect(wrapper.find('[data-testid="exp-agent-context-legend"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="exp-agent-context-seg-system"]').exists()).toBe(false)
    expect(wrapper.find('.exp-agent-context-bar').exists()).toBe(true)
  })
})


describe('ExperimentAgentDialog 协调者消息', () => {
  it('协调者消息展示与撤回：区分发送者、无编辑按钮，排队时可撤回', async () => {
    const events: ExperimentAgentEvent[] = [
      { seq: 1, type: 'user', content: '用户原始要求', status: 'sent' },
      {
        seq: 2, type: 'user', content: '请改用余弦学习率', status: 'queued',
        sender: 'coordinator',
      },
    ]
    vi.mocked(cancelExperimentAgentMessage).mockResolvedValue({ ok: true, seq: 2, status: 'cancelled' } as any)
    const wrapper = await mountDialogReady(makeTrace({ status: 'done', active: false, events }))

    const userEvents = wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')
    expect(userEvents.length).toBe(2)
    // 协调者消息排在末尾（queued）
    const coordEvent = wrapper.find('[data-testid="exp-agent-event"][data-type="user"][data-sender="coordinator"]')
    expect(coordEvent.exists()).toBe(true)
    expect(coordEvent.text()).toContain('◈ 协调者')
    expect(coordEvent.text()).not.toContain('我')
    expect(coordEvent.find('.msg-coordinator').exists()).toBe(true)
    expect(coordEvent.find('[data-testid="exp-agent-coordinator-queued"]').text()).toBe('协调者消息 · 待送达')
    expect(coordEvent.find('[data-testid="exp-agent-edit"]').exists()).toBe(false)

    const cancelBtn = coordEvent.find('[data-testid="exp-agent-cancel-queued"]')
    expect(cancelBtn.exists()).toBe(true)
    await cancelBtn.trigger('click')
    await flushPromises()
    expect(cancelExperimentAgentMessage).toHaveBeenCalledWith(123, 2)
    const cancelled = wrapper.find('[data-testid="exp-agent-event"][data-type="user"][data-sender="coordinator"]')
    expect(cancelled.text()).toContain('协调者消息已撤回')
    expect(cancelled.find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(false)
  })

  it('协调者消息不是用户消息，不显示编辑入口', async () => {
    const wrapper = await mountDialogReady(makeTrace({
      status: 'done', active: false,
      events: [{ seq: 1, type: 'user', content: '协调者已发送纠偏', status: 'sent', sender: 'coordinator' }],
    }))
    const coordEvent = wrapper.find('[data-testid="exp-agent-event"][data-type="user"]')
    expect(coordEvent.text()).toContain('◈ 协调者')
    expect(coordEvent.find('[data-testid="exp-agent-edit"]').exists()).toBe(false)
    expect(coordEvent.find('[data-testid="exp-agent-queued"]').exists()).toBe(false)
  })
})


describe('ExperimentAgentDialog 协调者消息状态', () => {
  it('协调者消息状态：已送达、已确认、已过期，仅 queued 可撤回', async () => {
    const events: ExperimentAgentEvent[] = [
      { seq: 1, type: 'user', content: '协调者已送达消息', status: 'delivered', sender: 'coordinator' },
      { seq: 2, type: 'user', content: '协调者已确认消息', status: 'acknowledged', sender: 'coordinator' },
      { seq: 3, type: 'user', content: '协调者已过期消息', status: 'expired', sender: 'coordinator' },
      { seq: 4, type: 'user', content: '协调者排队消息', status: 'queued', sender: 'coordinator' },
    ]
    const wrapper = await mountDialogReady(makeTrace({ status: 'running', active: true, events }))
    const coordEvents = wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"][data-sender="coordinator"]')
    expect(coordEvents.length).toBe(4)
    const byText = (text: string) => coordEvents.find((e) => e.text().includes(text))!
    expect(byText('协调者已送达消息').find('[data-testid="exp-agent-coordinator-delivered"]').text()).toBe('协调者消息 · 已送达')
    expect(byText('协调者已确认消息').find('[data-testid="exp-agent-coordinator-acknowledged"]').text()).toBe('协调者消息 · 已确认')
    expect(byText('协调者已过期消息').find('[data-testid="exp-agent-coordinator-expired"]').text()).toBe('协调者消息 · 已过期')
    const queued = byText('协调者排队消息')
    expect(queued.find('[data-testid="exp-agent-coordinator-queued"]').text()).toBe('协调者消息 · 待送达')
    expect(queued.find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(true)
    expect(byText('协调者已送达消息').find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(false)
    expect(byText('协调者已确认消息').find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(false)
    expect(byText('协调者已过期消息').find('[data-testid="exp-agent-cancel-queued"]').exists()).toBe(false)
  })
})
