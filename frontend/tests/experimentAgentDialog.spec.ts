import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import type { ExperimentAgentEvent, ExperimentAgentTrace } from '../src/api/types'

vi.mock('../src/api/client', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), del: vi.fn() },
}))

import { api } from '../src/api/client'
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
    expect(assistantEvent.text()).toContain('◉ 实验 Agent')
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
    expect(queued[0].text()).toBe('排队中 · 下一次模型请求前发送')
    const userEvents = wrapper.findAll('[data-testid="exp-agent-event"][data-type="user"]')
    expect(userEvents.length).toBe(2)
    expect(userEvents[0].text()).toContain('先暂停训练，检查日志')
    expect(userEvents[0].find('[data-testid="exp-agent-queued"]').exists()).toBe(true)
    expect(userEvents[1].find('[data-testid="exp-agent-queued"]').exists()).toBe(false)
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
          { seq: 3, type: 'status', content: '实验 Agent 已结束：训练完成' },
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
    expect(statusEvent.text()).toBe('实验 Agent 已结束：训练完成')

    expect(wrapper.findAll('[data-testid="exp-agent-event"]').length).toBe(3)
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

describe('ExperimentAgentDialog 头部与状态', () => {
  it('标题带 EXP 编号、状态标签、模型名与上下文占用', async () => {
    const wrapper = await mountDialogReady(
      makeTrace({ status: 'running', active: true, events: [] }),
    )
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('实验 Agent · EXP-5')
    const status = wrapper.find('[data-testid="exp-agent-status"]')
    expect(status.text()).toBe('运行中')
    expect(status.classes()).toContain('run')
    expect(wrapper.find('[data-testid="exp-agent-model"]').text()).toContain('gpt-test')

    const ctx = wrapper.find('[data-testid="exp-agent-context"]')
    expect(ctx.text()).toContain('12000/32000 tokens（37.5%）')
    expect(ctx.text()).toContain('触发阈值 22000')
    expect(ctx.text()).toContain('已压缩 1 次')
  })

  it('无 serial 时标题为「实验 Agent」，done / error 状态标签正确', async () => {
    const w1 = await mountDialogReady(makeTrace({ status: 'done', events: [] }), { serial: null })
    expect(w1.find('[data-testid="dialog-title"]').text()).toBe('实验 Agent')
    expect(w1.find('[data-testid="exp-agent-status"]').text()).toBe('已完成')

    const w2 = await mountDialogReady(makeTrace({ status: 'error', error: '训练进程异常退出', events: [] }))
    expect(w2.find('[data-testid="exp-agent-status"]').text()).toBe('失败')
    expect(w2.find('[data-testid="exp-agent-trace-error"]').text()).toBe('训练进程异常退出')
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
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('实验 Agent · EXP-2')

    resolveOld(makeTrace({ experiment_id: 1, serial: 1, events: [{ seq: 1, type: 'status', content: 'EXP1 状态' }] }))
    await flushPromises()
    expect(wrapper.text()).toContain('EXP2 状态')
    expect(wrapper.text()).not.toContain('EXP1 状态')
  })
})

describe('ExperimentAgentDialog 发送消息', () => {
  it('运行中发送：POST 消息、清空输入并刷新 trace 显示排队消息', async () => {
    const initial = makeTrace({ status: 'running', active: true, events: [] })
    const updated = makeTrace({
      status: 'running',
      active: true,
      events: [{ seq: 12, type: 'user', content: '请检查训练日志', status: 'queued' }],
    })
    vi.mocked(api.get).mockResolvedValueOnce(initial).mockResolvedValue(updated)
    vi.mocked(api.post).mockResolvedValue({ ok: true, queued: true, seq: 12 })
    const wrapper = mount(ExperimentAgentDialog, {
      props: { modelValue: true, experimentId: 123, serial: 5 },
      global: { stubs: { 'el-dialog': ElDialogStub } },
    })
    wrappers.push(wrapper)
    await flushPromises()

    const hint = wrapper.find('[data-testid="exp-agent-send-hint"]')
    expect(hint.text()).toBe('Agent 运行中可发送消息，消息会在下一次模型请求前带上')
    const input = wrapper.find('[data-testid="exp-agent-input"]')
    expect((input.element as HTMLTextAreaElement).disabled).toBe(false)
    await input.setValue('请检查训练日志')
    expect(wrapper.find('[data-testid="exp-agent-send"]').attributes('disabled')).toBeUndefined()

    await wrapper.find('[data-testid="exp-agent-send"]').trigger('click')
    await flushPromises()

    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith('/experiments/123/agent-messages', { text: '请检查训练日志' })
    expect((input.element as HTMLTextAreaElement).value).toBe('')
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(api.get).toHaveBeenLastCalledWith('/experiments/123/agent-trace')
    expect(wrapper.find('[data-testid="exp-agent-queued"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('请检查训练日志')
  })

  it('发送失败（409）显示行内错误并保留输入', async () => {
    const trace = makeTrace({ status: 'running', active: true, events: [] })
    vi.mocked(api.get).mockResolvedValue(trace)
    vi.mocked(api.post).mockRejectedValue(new Error('实验 Agent 未在运行，无法发送消息'))
    const wrapper = await mountDialogReady(trace)
    const input = wrapper.find('[data-testid="exp-agent-input"]')
    await input.setValue('稍后再试')
    await wrapper.find('[data-testid="exp-agent-send"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="exp-agent-send-error"]').text()).toBe('实验 Agent 未在运行，无法发送消息')
    expect((input.element as HTMLTextAreaElement).value).toBe('稍后再试')
    expect(api.get).toHaveBeenCalledTimes(1)
  })

  it('发送中防重复提交', async () => {
    const trace = makeTrace({ status: 'running', active: true, events: [] })
    vi.mocked(api.get).mockResolvedValue(trace)
    let resolvePost: (v: any) => void = () => {}
    vi.mocked(api.post).mockReturnValue(new Promise((r) => (resolvePost = r)))
    const wrapper = await mountDialogReady(trace)
    await wrapper.find('[data-testid="exp-agent-input"]').setValue('消息一')
    const btn = wrapper.find('[data-testid="exp-agent-send"]')
    await btn.trigger('click')
    await btn.trigger('click')
    await Promise.resolve()
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(btn.attributes('disabled')).toBeDefined()
    resolvePost({ ok: true, queued: true, seq: 1 })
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

describe('ReportDrawer 入口', () => {
  it('报告头部按钮打开实验 Agent 过程对话框并传入当前实验', async () => {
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
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('实验 Agent · EXP-5')
    expect(wrapper.text()).toContain('Agent 已结束')
  })
})
