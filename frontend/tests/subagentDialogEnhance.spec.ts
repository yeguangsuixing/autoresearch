import { flushPromises, mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import type { Subagent, SubagentEvent, SubagentEventsResult } from '../src/api/types'

vi.mock('../src/api/client', async () => (await import('./helpers/mockApiClient')).apiClientMock())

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

function makeSubagent(overrides: Partial<Subagent> & Record<string, any> = {}): Subagent {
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
  } as Subagent
}

function ev(seq: number, type: string, data: any, created_at?: string): SubagentEvent {
  return { seq, type, data, created_at: created_at ?? `2026-12-24 10:00:0${Math.min(seq, 9)}` }
}

function eventsRes(items: SubagentEvent[], status: string, summary = ''): SubagentEventsResult {
  return { items, status, summary }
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

function mockDetail(detail: any, events: any) {
  vi.mocked(api.get).mockImplementation((url: string) => {
    if (url === '/goals/4/subagents/9') return Promise.resolve(detail)
    if (url === '/goals/4/subagents/9/events?after_seq=0') return Promise.resolve(events)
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
})

describe('SubagentDialog 增强：可用工具 / 上下文结构 / 垂直滚动', () => {
  it('展示可用工具清单（toolLabel 中文名 + 描述）与上下文结构（占用摘要 / 分部 tokens / 百分比 / 消息数）', async () => {
    mockDetail(
      makeSubagent({
        writable: true,
        tools: [
          { name: 'read_file', description: '读取训练环境中的文件内容' },
          { name: 'run_bash', description: '在训练环境中执行命令' },
        ],
        context: {
          tokens: 45000,
          limit: 128000,
          percent: 35.2,
          messages: 12,
          parts: [
            { label: '系统提示词', tokens: 5000 },
            { label: '工具定义', tokens: 10000 },
            { label: '上下文', tokens: 5000 },
            { label: '对话历史', tokens: 25000 },
          ],
        },
      }),
      eventsRes([ev(1, 'user', { text: '请调研数据集' })], 'done', '完成'),
    )
    const wrapper = mountDialog()
    await flushPromises()

    const tools = wrapper.find('[data-testid="subagent-tools"]')
    expect(tools.exists()).toBe(true)
    const items = tools.findAll('[data-testid="subagent-tools-item"]')
    expect(items).toHaveLength(2)
    expect(items[0].text()).toContain('读取文件')
    expect(items[0].text()).toContain('读取训练环境中的文件内容')
    expect(items[1].text()).toContain('执行命令')
    expect(items[1].text()).toContain('在训练环境中执行命令')
    expect(tools.find('[data-testid="subagent-tools-writable-note"]').exists()).toBe(true)

    const ctx = wrapper.find('[data-testid="subagent-context-structure"]')
    expect(ctx.exists()).toBe(true)
    expect(ctx.find('[data-testid="subagent-context-summary"]').text()).toBe('上下文占用 45000 / 128000 tokens（35%）')
    const parts = ctx.findAll('[data-testid="subagent-context-part"]')
    expect(parts).toHaveLength(4)
    expect(parts[0].text()).toContain('系统提示词')
    expect(parts[0].text()).toContain('5000 tokens')
    expect(parts[3].text()).toContain('对话历史')
    expect(parts[3].text()).toContain('25000 tokens')
    expect(parts[3].find('.subagent-context-fill').attributes('style')).toContain('width: 19.5%')
    expect(ctx.find('[data-testid="subagent-context-meta"]').text()).toContain('消息数 12')
  })

  it('旧后端缺省 tools / context 时隐藏工具（非可写）与上下文结构区块', async () => {
    mockDetail(makeSubagent(), eventsRes([ev(1, 'user', { text: '请调研数据集' })], 'done'))
    const wrapper = mountDialog()
    await flushPromises()

    expect(wrapper.find('[data-testid="subagent-tools"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="subagent-context-structure"]').exists()).toBe(false)
  })

  it('tools 为空数组时显示「暂无工具信息」；可写但缺省 tools 时展示写权限说明', async () => {
    mockDetail(makeSubagent({ tools: [], writable: false }), eventsRes([ev(1, 'user', { text: 'go' })], 'done'))
    const wrapper = mountDialog()
    await flushPromises()
    const tools = wrapper.find('[data-testid="subagent-tools"]')
    expect(tools.exists()).toBe(true)
    expect(tools.find('[data-testid="subagent-tools-empty"]').text()).toBe('暂无工具信息')
    expect(tools.find('[data-testid="subagent-tools-writable-note"]').exists()).toBe(false)
    wrapper.unmount()

    mockDetail(makeSubagent({ writable: true }), eventsRes([ev(1, 'user', { text: 'go' })], 'done'))
    const w2 = mountDialog({ subagentId: 9 })
    await flushPromises()
    const t2 = w2.find('[data-testid="subagent-tools"]')
    expect(t2.exists()).toBe(true)
    expect(t2.find('[data-testid="subagent-tools-empty"]').text()).toBe('暂无工具信息')
    expect(t2.find('[data-testid="subagent-tools-writable-note"]').exists()).toBe(true)
  })

  it('上下文结构可来自事件响应（初始 context 事件）；缺 tokens / limit 时仍可渲染', async () => {
    mockDetail(
      makeSubagent(),
      {
        items: [
          ev(1, 'context', {
            parts: [
              { label: '系统提示词', tokens: 1000 },
              { label: '对话历史', tokens: 3000 },
            ],
            limit: 8000,
          }),
          ev(2, 'user', { text: '请调研数据集' }),
        ],
        status: 'done',
        summary: '',
      } as any,
    )
    const wrapper = mountDialog()
    await flushPromises()
    const ctx = wrapper.find('[data-testid="subagent-context-structure"]')
    expect(ctx.exists()).toBe(true)
    expect(ctx.find('[data-testid="subagent-context-summary"]').text()).toBe('上下文占用 4000 / 8000 tokens（50%）')
    expect(ctx.findAll('[data-testid="subagent-context-part"]')).toHaveLength(2)
  })

  it('对话框正文具备垂直滚动：dialog / body / timeline 的样式类与滚动结构正确', async () => {
    mockDetail(
      makeSubagent({
        tools: Array.from({ length: 12 }, (_, i) => ({ name: `tool_${i}`, description: `工具说明 ${i}` })),
        context: {
          tokens: 90000,
          limit: 128000,
          percent: 70.3,
          messages: 120,
          parts: [
            { label: '系统提示词', tokens: 5000 },
            { label: '对话历史', tokens: 85000 },
          ],
        },
      }),
      eventsRes(
        Array.from({ length: 20 }, (_, i) => ev(i + 1, 'text', { text: `第 ${i + 1} 条输出` })),
        'done',
      ),
    )
    const wrapper = mountDialog()
    await flushPromises()

    const dialog = wrapper.find('[data-testid="subagent-dialog"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.classes()).toContain('subagent-dialog-scroll')
    const body = wrapper.find('.subagent-body')
    expect(body.exists()).toBe(true)
    // 时间线不再内部滚动（滚动交给对话框正文）
    const timeline = wrapper.find('[data-testid="subagent-timeline"]')
    expect(timeline.exists()).toBe(true)
    expect(timeline.classes()).not.toContain('subagent-timeline-scroll')

    // 组件源码中的 scoped 样式包含垂直滚动规则（vitest 不注入 SFC 样式，直接校验源码）
    const sfc = readFileSync(resolve(process.cwd(), 'src/components/SubagentDialog.vue'), 'utf8')
    expect(sfc).toMatch(/\.subagent-dialog\.subagent-dialog-scroll\s*\{[^}]*overflow-y:\s*auto/)
    expect(sfc).toMatch(/\.subagent-body\s*\{[^}]*overflow-y:\s*auto/)
    expect(sfc).toMatch(/\.subagent-timeline\s*\{[^}]*overflow:\s*visible/)
    expect(sfc).toContain('clamp(420px, 78vh, 860px)')
    expect(sfc).toContain('calc(100vh - 160px)')
  })
})