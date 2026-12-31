import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import type { Subagent, SubagentEvent, SubagentEventsResult } from '../src/api/types'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

import { api } from '../src/api/client'
import SubagentDialog from '../src/components/SubagentDialog.vue'

import { ElDialogStub } from './helpers/elDialogStub'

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
    events_count: 0,
    last_event_at: null,
    ...overrides,
  }
}

function ev(seq: number, type: string, data: any, created_at?: string): SubagentEvent {
  return { seq, type, data, created_at: created_at ?? `2026-12-24 10:00:0${Math.min(seq, 9)}` }
}

function eventsRes(items: SubagentEvent[], status: string, summary = ''): SubagentEventsResult {
  return { items, status, summary }
}

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

let wrappers: any[] = []

function mountDialog(props: Record<string, any> = {}) {
  const wrapper = mount(SubagentDialog, {
    props: { modelValue: true, goalId: 4, subagentId: 9, ...props },
    global: { stubs: { 'el-dialog': ElDialogStub } },
  })
  wrappers.push(wrapper)
  return wrapper
}

/** 便捷 mock：详情 + after_seq=0 事件响应 */
function mockDetail(detail: Subagent, events: SubagentEventsResult) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4/subagents/9') return Promise.resolve(detail as any)
    if (url === '/goals/4/subagents/9/events?after_seq=0') return Promise.resolve(events as any)
    return Promise.reject(new Error('unexpected ' + url))
  })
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

describe('SubagentDialog 加载 / 失败 / 空态', () => {
  it('首次打开显示加载中，详情与 after_seq=0 事件到达后渲染头部与进度信息', async () => {
    const detailD = deferred<Subagent>()
    const eventsD = deferred<SubagentEventsResult>()
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4/subagents/9') return detailD.promise as any
      if (url === '/goals/4/subagents/9/events?after_seq=0') return eventsD.promise as any
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = mountDialog()
    expect(wrapper.find('[data-testid="subagent-dialog"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="subagent-loading"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="subagent-loading"]').text()).toContain('加载')

    detailD.resolve(makeSubagent({ id: 9, status: 'running', summary: '', finished_at: null }))
    eventsD.resolve(eventsRes([ev(1, 'user', { text: '请调研数据集' })], 'running'))
    await flushPromises()

    expect(wrapper.find('[data-testid="subagent-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="subagent-title"]').text()).toBe('调研数据清洗')
    expect(wrapper.find('[data-testid="subagent-mode"]').text()).toBe('后台')
    expect(wrapper.find('[data-testid="subagent-permission"]').text()).toBe('只读')
    expect(wrapper.find('[data-testid="subagent-permission"]').classes()).toContain('subagent-perm-readonly')
    expect(wrapper.find('[data-testid="subagent-status"]').text()).toBe('运行中')
    expect(wrapper.find('[data-testid="subagent-status"]').classes()).toContain('subagent-status-running')
    expect(wrapper.find('[data-testid="subagent-objective"]').text()).toContain('检查数据集中异常样本并给出处理建议')
    expect(wrapper.find('[data-testid="subagent-progress"]').text()).toContain('已产生 1 条事件')
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toContain('子 Agent')
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toContain('调研数据清洗')
    // 运行中提供停止按钮
    expect(wrapper.find('[data-testid="subagent-stop"]').exists()).toBe(true)
    // 两个初始请求：详情 + after_seq=0 增量事件
    const urls = vi.mocked(api.get).mock.calls.map((c) => c[0])
    expect(urls).toContain('/goals/4/subagents/9')
    expect(urls).toContain('/goals/4/subagents/9/events?after_seq=0')
  })

  it('协调者授权可写时权限标签显示可写并带可写样式', async () => {
    const detail = makeSubagent({ id: 9, status: 'running', summary: '', finished_at: null, writable: true })
    mockDetail(detail, eventsRes([ev(1, 'user', { text: '请调研' })], 'running'))
    const wrapper = mountDialog()
    await flushPromises()
    const tag = wrapper.find('[data-testid="subagent-permission"]')
    expect(tag.text()).toBe('可写')
    expect(tag.classes()).toContain('subagent-perm-writable')
    expect(tag.attributes('title')).toContain('授权写权限')
  })

  it('加载失败显示错误与重新加载按钮，点击后重新请求并成功渲染', async () => {
    let fail = true
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (fail) return Promise.reject(new Error('后端暂不可用'))
      if (url === '/goals/4/subagents/9') return Promise.resolve(makeSubagent() as any)
      if (url === '/goals/4/subagents/9/events?after_seq=0') return Promise.resolve(eventsRes([], 'done') as any)
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = mountDialog()
    await flushPromises()

    const err = wrapper.find('[data-testid="subagent-load-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('后端暂不可用')
    const reload = wrapper.find('[data-testid="subagent-reload"]')
    expect(reload.exists()).toBe(true)

    fail = false
    await reload.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-load-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="subagent-title"]').text()).toBe('调研数据清洗')
    expect(wrapper.find('[data-testid="subagent-status"]').text()).toBe('已完成')
  })

  it('无事件时显示空状态，不渲染时间线', async () => {
    mockDetail(makeSubagent(), eventsRes([], 'done'))
    const wrapper = mountDialog()
    await flushPromises()
    expect(wrapper.find('[data-testid="subagent-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="subagent-timeline"]').exists()).toBe(false)
  })

  it('完成后突出显示 summary，失败时显示 error', async () => {
    mockDetail(
      makeSubagent({ status: 'done', summary: '全部子任务已完成' }),
      eventsRes([ev(1, 'text', { text: '结束' })], 'done', '全部子任务已完成'),
    )
    const wrapper = mountDialog()
    await flushPromises()
    const summary = wrapper.find('[data-testid="subagent-summary"]')
    expect(summary.exists()).toBe(true)
    expect(summary.text()).toContain('全部子任务已完成')
    expect(summary.classes()).toContain('highlight')
    expect(wrapper.find('[data-testid="subagent-stop"]').exists()).toBe(false)
    wrapper.unmount()

    mockDetail(
      makeSubagent({ status: 'failed', summary: '', error: '模型调用超时' }),
      eventsRes([ev(1, 'error', { text: '模型调用超时' })], 'failed'),
    )
    const failed = mountDialog()
    await flushPromises()
    const err = failed.find('[data-testid="subagent-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('模型调用超时')
    expect(failed.find('[data-testid="subagent-status"]').text()).toBe('失败')
    expect(failed.find('[data-testid="subagent-stop"]').exists()).toBe(false)
  })
})

describe('SubagentDialog 状态与模式标签', () => {
  it('五种状态显示对应中文标签与样式类，mode=wait 显示「等待」', async () => {
    const cases: { status: string; label: string; cls: string }[] = [
      { status: 'running', label: '运行中', cls: 'subagent-status-running' },
      { status: 'interrupted', label: '已中断', cls: 'subagent-status-interrupted' },
      { status: 'done', label: '已完成', cls: 'subagent-status-done' },
      { status: 'failed', label: '失败', cls: 'subagent-status-failed' },
      { status: 'stopped', label: '已停止', cls: 'subagent-status-stopped' },
    ]
    for (const c of cases) {
      mockDetail(makeSubagent({ status: c.status, mode: 'wait' }), eventsRes([], c.status))
      const wrapper = mountDialog()
      await flushPromises()
      const tag = wrapper.find('[data-testid="subagent-status"]')
      expect(tag.text()).toBe(c.label)
      expect(tag.classes()).toContain(c.cls)
      expect(wrapper.find('[data-testid="subagent-mode"]').text()).toBe('等待')
      if (c.status === 'running' || c.status === 'interrupted') {
        expect(wrapper.find('[data-testid="subagent-stop"]').exists()).toBe(true)
      } else {
        expect(wrapper.find('[data-testid="subagent-stop"]').exists()).toBe(false)
      }
      wrapper.unmount()
    }
  })
})

describe('SubagentDialog 时间线渲染', () => {
  it('渲染 user/reasoning/text/tool_call/tool_result/status/error，合并工具调用与结果并支持截断展开', async () => {
    const longOutput = 'HEAD_MARKER ' + 'x'.repeat(400) + ' TAIL_MARKER'
    const events: SubagentEvent[] = [
      ev(1, 'user', { text: '请调研数据集' }),
      ev(2, 'reasoning', { content: '先看看数据分布是否正常' }),
      ev(3, 'text', { text: '**结论**：数据整体正常' }),
      ev(4, 'tool_call', { id: 'c1', name: 'run_bash', arguments: { command: 'ls -la /data' } }),
      ev(5, 'tool_result', { id: 'c1', output: longOutput }),
      ev(6, 'tool_call', { call_id: 'c2', name: 'spawn_subagent', arguments: { title: '清洗子任务' } }),
      ev(7, 'status', { text: '进入分析阶段' }),
      ev(8, 'error', { error: '工具执行失败' }),
    ]
    mockDetail(
      makeSubagent({ status: 'failed', error: '整体失败原因' }),
      eventsRes(events, 'failed', ''),
    )
    const wrapper = mountDialog()
    await flushPromises()

    const timeline = wrapper.find('[data-testid="subagent-timeline"]')
    expect(timeline.exists()).toBe(true)
    expect(wrapper.find('[data-testid="subagent-empty"]').exists()).toBe(false)

    const rows = wrapper.findAll('[data-testid="subagent-event"]')
    // tool_result(c1) 已合并进 tool_call(c1)：8 条事件 → 7 个时间线条目
    expect(rows.map((r) => r.attributes('data-type'))).toEqual([
      'user',
      'reasoning',
      'text',
      'tool',
      'tool',
      'status',
      'error',
    ])

    expect(rows[0].text()).toContain('我')
    expect(rows[0].text()).toContain('请调研数据集')

    const reasoning = rows[1].find('[data-testid="subagent-reasoning"]')
    expect(reasoning.exists()).toBe(true)
    expect(reasoning.find('[data-testid="reasoning-block"]').exists()).toBe(true)
    expect(reasoning.text()).toContain('先看看数据分布是否正常')

    const textRow = rows[2].find('[data-testid="subagent-text"]')
    expect(textRow.exists()).toBe(true)
    expect(textRow.find('strong').text()).toBe('结论')
    expect(textRow.text()).toContain('数据整体正常')

    const tools = wrapper.findAll('[data-testid="subagent-tool"]')
    expect(tools.length).toBe(2)
    // 工具 1：run_bash 名称中文化 + 参数摘要 + 已合并结果
    expect(tools[0].find('[data-testid="subagent-tool-name"]').text()).toBe('执行命令')
    expect(tools[0].find('[data-testid="subagent-tool-args"]').text()).toContain('ls -la /data')
    expect(tools[0].text()).toContain('成功')
    const pre = tools[0].find('[data-testid="subagent-tool-output"]')
    expect(pre.text()).toContain('HEAD_MARKER')
    expect(pre.text()).not.toContain('TAIL_MARKER')
    expect(pre.text().length).toBeLessThan(longOutput.length)
    const expand = tools[0].find('[data-testid="subagent-tool-expand"]')
    expect(expand.exists()).toBe(true)
    expect(expand.text()).toBe('展开全部')
    await expand.trigger('click')
    expect(tools[0].find('[data-testid="subagent-tool-output"]').text()).toContain('TAIL_MARKER')
    expect(tools[0].find('[data-testid="subagent-tool-expand"]').text()).toBe('收起')
    await tools[0].find('[data-testid="subagent-tool-expand"]').trigger('click')
    expect(tools[0].find('[data-testid="subagent-tool-output"]').text()).not.toContain('TAIL_MARKER')

    // 工具 2：只有调用没有结果 → 执行中
    expect(tools[1].find('[data-testid="subagent-tool-name"]').text()).toBe('派发子 Agent')
    expect(tools[1].find('[data-testid="subagent-tool-args"]').text()).toContain('清洗子任务')
    expect(tools[1].text()).toContain('执行中…')
    expect(tools[1].find('[data-testid="subagent-tool-output"]').exists()).toBe(false)

    expect(rows[5].text()).toContain('进入分析阶段')
    expect(rows[6].find('[data-testid="subagent-error-event"]').text()).toContain('工具执行失败')
    expect(wrapper.find('[data-testid="subagent-error"]').text()).toContain('整体失败原因')
    expect(wrapper.find('[data-testid="subagent-progress"]').exists()).toBe(false)
  })
})

describe('SubagentDialog 轮询', () => {
  it('运行中每 2 秒按 after_seq 增量拉取，到达终态后停止轮询', async () => {
    vi.useFakeTimers()
    const urls: string[] = []
    vi.mocked(api.get).mockImplementation((url: string) => {
      urls.push(url)
      if (url === '/goals/4/subagents/9') {
        return Promise.resolve(makeSubagent({ status: 'running', summary: '', finished_at: null }) as any)
      }
      if (url === '/goals/4/subagents/9/events?after_seq=0') {
        return Promise.resolve(
          eventsRes(
            [ev(1, 'user', { text: '请调研数据集' }), ev(2, 'text', { text: '开始处理' })],
            'running',
          ) as any,
        )
      }
      if (url === '/goals/4/subagents/9/events?after_seq=2') {
        return Promise.resolve(
          eventsRes(
            [ev(3, 'tool_call', { id: 't1', name: 'run_bash', arguments: { command: 'ls' } }), ev(4, 'text', { text: '全部完成' })],
            'done',
            '子任务已完成',
          ) as any,
        )
      }
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = mountDialog()
    await vi.advanceTimersByTimeAsync(0)
    expect(urls).toEqual([
      '/goals/4/subagents/9',
      '/goals/4/subagents/9/events?after_seq=0',
    ])
    expect(wrapper.findAll('[data-testid="subagent-event"]').length).toBe(2)

    // 未到 2 秒不轮询
    await vi.advanceTimersByTimeAsync(1999)
    expect(urls.length).toBe(2)

    await vi.advanceTimersByTimeAsync(1)
    expect(urls.length).toBe(3)
    expect(urls[2]).toBe('/goals/4/subagents/9/events?after_seq=2')
    expect(wrapper.findAll('[data-testid="subagent-event"]').length).toBe(4)
    expect(wrapper.find('[data-testid="subagent-timeline"]').text()).toContain('全部完成')
    expect(wrapper.find('[data-testid="subagent-status"]').text()).toBe('已完成')
    expect(wrapper.find('[data-testid="subagent-summary"]').text()).toContain('子任务已完成')
    expect(wrapper.find('[data-testid="subagent-stop"]').exists()).toBe(false)

    // 终态后继续推进时间也不再请求
    await vi.advanceTimersByTimeAsync(10000)
    expect(urls.length).toBe(3)
  })

  it('已中断状态同样轮询，直到变为终态（已停止）', async () => {
    vi.useFakeTimers()
    const urls: string[] = []
    vi.mocked(api.get).mockImplementation((url: string) => {
      urls.push(url)
      if (url === '/goals/4/subagents/9') {
        return Promise.resolve(makeSubagent({ status: 'interrupted', summary: '', finished_at: null }) as any)
      }
      if (url === '/goals/4/subagents/9/events?after_seq=0') {
        return Promise.resolve(eventsRes([ev(1, 'text', { text: '中断前输出' })], 'interrupted') as any)
      }
      if (url === '/goals/4/subagents/9/events?after_seq=1') {
        return Promise.resolve(eventsRes([ev(2, 'status', { text: '已确认停止' })], 'stopped') as any)
      }
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = mountDialog()
    await vi.advanceTimersByTimeAsync(0)
    expect(wrapper.find('[data-testid="subagent-status"]').text()).toBe('已中断')
    expect(wrapper.find('[data-testid="subagent-stop"]').exists()).toBe(true)

    await vi.advanceTimersByTimeAsync(2000)
    expect(urls).toContain('/goals/4/subagents/9/events?after_seq=1')
    expect(wrapper.find('[data-testid="subagent-status"]').text()).toBe('已停止')
    expect(wrapper.findAll('[data-testid="subagent-event"]').length).toBe(2)

    await vi.advanceTimersByTimeAsync(8000)
    expect(urls.filter((u) => u.includes('/events')).length).toBe(2)
  })

  it('关闭弹窗与组件卸载后清理定时器，不再轮询', async () => {
    vi.useFakeTimers()
    let eventCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4/subagents/9') {
        return Promise.resolve(makeSubagent({ status: 'running', finished_at: null }) as any)
      }
      if (url.includes('/events')) {
        eventCalls += 1
        return Promise.resolve(eventsRes([], 'running') as any)
      }
      return Promise.reject(new Error('unexpected ' + url))
    })
    const wrapper = mountDialog()
    await vi.advanceTimersByTimeAsync(0)
    expect(eventCalls).toBe(1)
    await vi.advanceTimersByTimeAsync(2000)
    expect(eventCalls).toBe(2)

    // 关闭弹窗后停止轮询
    await wrapper.setProps({ modelValue: false })
    await vi.advanceTimersByTimeAsync(10000)
    expect(eventCalls).toBe(2)

    // 重新打开后立即拉取并恢复轮询
    await wrapper.setProps({ modelValue: true })
    await vi.advanceTimersByTimeAsync(0)
    expect(eventCalls).toBe(3)
    await vi.advanceTimersByTimeAsync(2000)
    expect(eventCalls).toBe(4)

    // 组件卸载后清理定时器
    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(10000)
    expect(eventCalls).toBe(4)
  })
})

describe('SubagentDialog 停止', () => {
  it('点击停止调用 stop API，请求中禁用按钮，成功后更新为已停止并停止轮询', async () => {
    vi.useFakeTimers()
    const postD = deferred<Subagent>()
    let eventCalls = 0
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4/subagents/9') {
        return Promise.resolve(makeSubagent({ status: 'running', summary: '', finished_at: null }) as any)
      }
      if (url.includes('/events')) {
        eventCalls += 1
        return Promise.resolve(eventsRes([], 'running') as any)
      }
      return Promise.reject(new Error('unexpected ' + url))
    })
    vi.mocked(api.post).mockReturnValue(postD.promise as any)

    const wrapper = mountDialog()
    await vi.advanceTimersByTimeAsync(0)
    const stopBtn = wrapper.find('[data-testid="subagent-stop"]')
    expect(stopBtn.exists()).toBe(true)
    await stopBtn.trigger('click')
    expect(api.post).toHaveBeenCalledWith('/goals/4/subagents/9/stop', {})
    expect(stopBtn.attributes('disabled')).toBeDefined()
    expect(stopBtn.text()).toBe('停止中…')

    postD.resolve(makeSubagent({ status: 'stopped', finished_at: '2026-12-24 10:10:00' }))
    await vi.advanceTimersByTimeAsync(0)
    expect(wrapper.find('[data-testid="subagent-status"]').text()).toBe('已停止')
    expect(wrapper.find('[data-testid="subagent-stop"]').exists()).toBe(false)

    await vi.advanceTimersByTimeAsync(10000)
    expect(eventCalls).toBe(1)
  })

  it('停止失败时保留原状态并显示错误信息，按钮恢复可用', async () => {
    vi.useFakeTimers()
    vi.mocked(api.get).mockImplementation((url: string) => {
      if (url === '/goals/4/subagents/9') {
        return Promise.resolve(makeSubagent({ status: 'running', finished_at: null }) as any)
      }
      if (url.includes('/events')) return Promise.resolve(eventsRes([], 'running') as any)
      return Promise.reject(new Error('unexpected ' + url))
    })
    vi.mocked(api.post).mockRejectedValue(new Error('无权限停止该子 Agent'))

    const wrapper = mountDialog()
    await vi.advanceTimersByTimeAsync(0)
    await wrapper.find('[data-testid="subagent-stop"]').trigger('click')
    await vi.advanceTimersByTimeAsync(0)

    const err = wrapper.find('[data-testid="subagent-stop-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('无权限停止该子 Agent')
    expect(wrapper.find('[data-testid="subagent-status"]').text()).toBe('运行中')
    const stopBtn = wrapper.find('[data-testid="subagent-stop"]')
    expect(stopBtn.attributes('disabled')).toBeUndefined()
    expect(stopBtn.text()).toBe('停止')
  })

  it('未打开或缺少 id 时不发请求', async () => {
    const wrapper = mountDialog({ modelValue: false })
    await flushPromises()
    expect(api.get).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="subagent-dialog"]').exists()).toBe(false)
  })
})

describe('SubagentDialog Esc 关闭', () => {
  it('el-dialog 收到 Escape 后触发 update:modelValue(false)', async () => {
    mockDetail(makeSubagent(), eventsRes([], 'done'))
    const wrapper = mountDialog()
    await flushPromises()
    const dialog = wrapper.find('.el-dialog')
    expect(dialog.exists()).toBe(true)
    await dialog.trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([false])
  })
})
