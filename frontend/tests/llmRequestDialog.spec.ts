import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import type { LlmPromptSegment, LlmRequestLog } from '../src/api/types'
import LlmRequestDialog from '../src/components/LlmRequestDialog.vue'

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

function segment(overrides: Partial<LlmPromptSegment> = {}): LlmPromptSegment {
  return {
    key: 'system_prompt',
    label: '系统提示词',
    source: 'system_prompt',
    message_index: null,
    text: '你是目标协调者。',
    empty: false,
    ...overrides,
  }
}

function request(overrides: Partial<LlmRequestLog> = {}): LlmRequestLog {
  return {
    id: 1,
    kind: 'coordinator_turn',
    message_id: 10,
    turn_id: 1,
    round_no: 1,
    attempt_no: 1,
    status: 'success',
    model: 'gpt-test',
    provider: 'openai',
    base_url: 'https://api.example.com/v1',
    request_url: 'https://api.example.com/v1/chat/completions',
    request_headers: { Authorization: 'Bearer ***', 'Content-Type': 'application/json' },
    request_body: { model: 'gpt-test', messages: [{ role: 'user', content: '进展如何' }] },
    prompt_segments: [segment()],
    response_body: { content: '进展顺利', finish_reason: 'stop', model: 'gpt-test' },
    error: '',
    duration_ms: 1234,
    created_at: '2026-12-25 10:00:00',
    ...overrides,
  }
}

function mountDialog(props: Record<string, any> = {}) {
  return mount(LlmRequestDialog, {
    props: {
      modelValue: true,
      title: '消息 LLM 请求',
      loading: false,
      error: '',
      requests: [] as LlmRequestLog[],
      live: false,
      ...props,
    },
    global: { stubs: { 'el-dialog': ElDialogStub, teleport: true } },
  })
}

let clipboardWrite: ReturnType<typeof vi.fn>

function mockClipboard(impl?: (text: string) => Promise<void>) {
  const writeText = vi.fn(impl ?? (() => Promise.resolve()))
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText },
  })
  return writeText
}

beforeEach(() => {
  clipboardWrite = mockClipboard()
})

afterEach(() => {
  vi.restoreAllMocks()
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined })
})

describe('LlmRequestDialog', () => {
  it('modelValue=false 时不渲染弹窗内容', () => {
    const wrapper = mountDialog({ modelValue: false, requests: [request()] })
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="llm-request-card-0"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('渲染标题并展示 loading 状态', () => {
    const wrapper = mountDialog({ title: '本轮 LLM 请求', loading: true })
    expect(wrapper.find('[data-testid="dialog-title"]').text()).toBe('本轮 LLM 请求')
    expect(wrapper.find('[data-testid="llm-request-loading"]').text()).toBe('加载请求记录中…')
    expect(wrapper.find('[data-testid="llm-request-empty"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('有 requests 时不再显示 loading 占位', () => {
    const wrapper = mountDialog({ loading: true, requests: [request()] })
    expect(wrapper.find('[data-testid="llm-request-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="llm-request-card-0"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('展示错误状态', () => {
    const wrapper = mountDialog({ error: '网络异常' })
    const box = wrapper.find('[data-testid="llm-request-error"]')
    expect(box.exists()).toBe(true)
    expect(box.text()).toContain('加载失败')
    expect(box.text()).toContain('网络异常')
    expect(wrapper.find('[data-testid="llm-request-empty"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('无记录且无错误时展示默认空态', () => {
    const wrapper = mountDialog()
    expect(wrapper.find('[data-testid="llm-request-empty"]').text()).toBe('暂无 LLM 请求记录')
    wrapper.unmount()
  })

  it('支持自定义空态文案', () => {
    const wrapper = mountDialog({ emptyText: '暂无自定义请求记录' })
    expect(wrapper.find('[data-testid="llm-request-empty"]').text()).toBe('暂无自定义请求记录')
    wrapper.unmount()
  })

  it('多轮/多次尝试按顺序渲染卡片，仅 attempt_no>1 显示重试 chip', () => {
    const requests = [
      request({ id: 1, round_no: 1, attempt_no: 1, status: 'error', error: '超时' }),
      request({ id: 2, round_no: 1, attempt_no: 2, status: 'success' }),
      request({ id: 3, round_no: 2, attempt_no: 1, status: 'success' }),
    ]
    const wrapper = mountDialog({ requests })
    const cards = wrapper.findAll('[data-testid^="llm-request-card-"]')
    expect(cards).toHaveLength(3)
    expect(cards[0].text()).toContain('第 1 轮 · 第 1 次请求')
    expect(cards[1].text()).toContain('第 1 轮 · 第 2 次请求')
    expect(cards[2].text()).toContain('第 2 轮 · 第 1 次请求')
    expect(wrapper.find('[data-testid="llm-request-card-0"]').find('[data-testid="llm-request-retry-0"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="llm-request-card-1"]').find('[data-testid="llm-request-retry-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-card-2"]').find('[data-testid="llm-request-retry-2"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('状态 chip：成功 / 失败 / 请求中…', () => {
    const requests = [
      request({ id: 1, status: 'success' }),
      request({ id: 2, status: 'error', error: 'boom' }),
      request({ id: 3, status: 'running' }),
    ]
    const wrapper = mountDialog({ requests })
    expect(wrapper.find('[data-testid="llm-request-status-0"]').text()).toBe('成功')
    expect(wrapper.find('[data-testid="llm-request-status-1"]').text()).toBe('失败')
    expect(wrapper.find('[data-testid="llm-request-status-2"]').text()).toBe('请求中…')
    expect(wrapper.find('[data-testid="llm-request-status-0"]').classes()).toContain('llm-status-success')
    expect(wrapper.find('[data-testid="llm-request-status-1"]').classes()).toContain('llm-status-error')
    expect(wrapper.find('[data-testid="llm-request-status-2"]').classes()).toContain('llm-status-running')
    wrapper.unmount()
  })

  it('卡片 meta 展示模型、提供方、耗时与时间', () => {
    const wrapper = mountDialog({ requests: [request()] })
    expect(wrapper.find('[data-testid="llm-request-model-0"]').text()).toBe('gpt-test')
    expect(wrapper.find('[data-testid="llm-request-duration-0"]').text()).toBe('1234 ms')
    const card = wrapper.find('[data-testid="llm-request-card-0"]')
    expect(card.text()).toContain('openai')
    expect(card.text()).toContain('2026-12-25 10:00:00')
    wrapper.unmount()
  })

  it('请求头与请求体以格式化 JSON 展示', () => {
    const wrapper = mountDialog({
      requests: [
        request({
          request_headers: { Authorization: 'Bearer ***' },
          request_body: { model: 'gpt-test', messages: [{ role: 'user', content: 'hi' }] },
        }),
      ],
    })
    const headers = wrapper.find('[data-testid="llm-request-headers-0"]').text()
    expect(headers).toContain('{\n  "Authorization": "Bearer ***"\n}')
    const body = wrapper.find('[data-testid="llm-request-body-0"]').text()
    expect(body).toContain('"model": "gpt-test"')
    expect(body).toContain('\n  "messages": [')
    wrapper.unmount()
  })

  it('Prompt 分段展示 label、来源徽标、note 与正文', () => {
    const requests = [
      request({
        prompt_segments: [
          segment({ key: 'system', label: '系统提示词', source: 'system_prompt', text: '系统内容' }),
          segment({ key: 'ctx', label: '目标上下文', source: 'context', text: '上下文内容', note: '最近 20 条事件' }),
          segment({ key: 'tools', label: '工具定义', source: 'tools', text: '工具内容' }),
          segment({ key: 'hist', label: '历史消息', source: 'history', text: '历史内容' }),
          segment({ key: 'u', label: '当前用户消息', source: 'user', text: '用户内容' }),
          segment({ key: 'c', label: '压缩摘要', source: 'compaction', text: '摘要内容' }),
        ],
      }),
    ]
    const wrapper = mountDialog({ requests })
    const segs = wrapper.findAll('[data-testid^="llm-request-segment-0-"]')
    expect(segs).toHaveLength(6)
    expect(wrapper.find('[data-testid="llm-request-segment-0-0"]').text()).toContain('系统提示词')
    expect(wrapper.find('[data-testid="llm-request-segment-0-0"]').text()).toContain('系统内容')
    expect(wrapper.find('[data-testid="llm-request-segment-0-1"]').text()).toContain('上下文')
    expect(wrapper.find('[data-testid="llm-request-segment-0-1"]').text()).toContain('最近 20 条事件')
    expect(wrapper.find('[data-testid="llm-request-segment-0-2"]').text()).toContain('工具')
    expect(wrapper.find('[data-testid="llm-request-segment-0-3"]').text()).toContain('历史')
    expect(wrapper.find('[data-testid="llm-request-segment-0-4"]').text()).toContain('用户')
    expect(wrapper.find('[data-testid="llm-request-segment-0-5"]').text()).toContain('压缩摘要')
    expect(wrapper.find('[data-testid="llm-request-segments-0"]').text()).toContain('Prompt 分段（6）')
    wrapper.unmount()
  })

  it('空分段仍可见并带「空」徽标与灰色占位文本', () => {
    const requests = [
      request({
        prompt_segments: [
          segment({ key: 'a', label: '系统提示词', source: 'system_prompt', text: '有内容', empty: false }),
          segment({ key: 'b', label: '压缩摘要', source: 'compaction', text: '', empty: true, note: '尚未压缩' }),
        ],
      }),
    ]
    const wrapper = mountDialog({ requests })
    const emptySeg = wrapper.find('[data-testid="llm-request-segment-0-1"]')
    expect(emptySeg.exists()).toBe(true)
    expect(emptySeg.classes()).toContain('is-empty')
    expect(emptySeg.find('[data-testid="llm-request-segment-empty-0-1"]').text()).toBe('空')
    expect(emptySeg.text()).toContain('（空）')
    expect(emptySeg.text()).toContain('尚未压缩')
    expect(wrapper.find('[data-testid="llm-request-segment-0-0"]').find('[data-testid="llm-request-segment-empty-0-0"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('响应内容展示，首张有响应的卡片默认展开响应区', () => {
    const wrapper = mountDialog({ requests: [request()] })
    const response = wrapper.find('[data-testid="llm-request-response-0"]')
    expect(response.exists()).toBe(true)
    expect(response.attributes('open')).toBeDefined()
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('进展顺利')
    wrapper.unmount()
  })

  it('第二张卡片响应区默认折叠', () => {
    const wrapper = mountDialog({ requests: [request({ id: 1 }), request({ id: 2 })] })
    expect(wrapper.find('[data-testid="llm-request-response-0"]').attributes('open')).toBeDefined()
    expect(wrapper.find('[data-testid="llm-request-response-1"]').attributes('open')).toBeUndefined()
    wrapper.unmount()
  })

  it('展示思考过程、工具调用、finish_reason/model 与响应原始 JSON', () => {
    const responseBody = {
      content: '最终回答',
      reasoning_content: '先思考一下',
      tool_calls: [{ id: 'c1', type: 'function', function: { name: 'run_bash', arguments: '{}' } }],
      finish_reason: 'tool_calls',
      model: 'gpt-test',
    }
    const wrapper = mountDialog({ requests: [request({ response_body: responseBody })] })
    const reasoning = wrapper.find('[data-testid="llm-request-response-reasoning-0"]')
    expect(reasoning.exists()).toBe(true)
    expect(reasoning.text()).toContain('先思考一下')
    const toolCalls = wrapper.find('[data-testid="llm-request-response-tool-calls-0"]')
    expect(toolCalls.exists()).toBe(true)
    expect(toolCalls.text()).toContain('run_bash')
    expect(toolCalls.text()).toContain('"arguments": "{}"')
    const response = wrapper.find('[data-testid="llm-request-response-0"]')
    expect(response.text()).toContain('finish_reason：tool_calls')
    expect(response.text()).toContain('model：gpt-test')
    expect(wrapper.find('[data-testid="llm-request-response-raw-0"]').text()).toContain('"reasoning_content": "先思考一下"')
    wrapper.unmount()
  })

  it('兼容 OpenAI choices 结构的响应体', () => {
    const wrapper = mountDialog({
      requests: [
        request({
          response_body: {
            model: 'gpt-test',
            choices: [{ message: { content: '来自 choices', reasoning_content: 'choices 思考' }, finish_reason: 'stop' }],
          },
        }),
      ],
    })
    expect(wrapper.find('[data-testid="llm-request-response-content-0"]').text()).toBe('来自 choices')
    expect(wrapper.find('[data-testid="llm-request-response-reasoning-0"]').text()).toContain('choices 思考')
    wrapper.unmount()
  })

  it('错误请求展示错误文本', () => {
    const wrapper = mountDialog({ requests: [request({ status: 'error', error: 'HTTP 500: upstream error', response_body: null })] })
    const err = wrapper.find('[data-testid="llm-request-error-text-0"]')
    expect(err.exists()).toBe(true)
    expect(err.classes()).toContain('failure-box')
    expect(err.text()).toContain('HTTP 500: upstream error')
    wrapper.unmount()
  })

  it('running 状态展示请求进行中提示与脉冲', () => {
    const wrapper = mountDialog({ requests: [request({ status: 'running', response_body: null })] })
    const running = wrapper.find('[data-testid="llm-request-running-0"]')
    expect(running.exists()).toBe(true)
    expect(running.text()).toContain('请求进行中，完成后自动更新…')
    expect(running.find('.llm-pulse').exists()).toBe(true)
    wrapper.unmount()
  })

  it('live=true 时显示实时更新提示，false 时不显示', () => {
    const liveWrapper = mountDialog({ live: true, requests: [request({ status: 'running' })] })
    expect(liveWrapper.find('[data-testid="llm-request-live-hint"]').text()).toContain('实时更新中，响应完成后会自动补充完整')
    liveWrapper.unmount()
    const staticWrapper = mountDialog({ live: false, requests: [request()] })
    expect(staticWrapper.find('[data-testid="llm-request-live-hint"]').exists()).toBe(false)
    staticWrapper.unmount()
  })

  it('关闭弹窗时 emit update:modelValue', () => {
    const wrapper = mountDialog({ requests: [request()] })
    const dialog = wrapper.findComponent({ name: 'ElDialog' })
    dialog.vm.$emit('update:modelValue', false)
    expect(wrapper.emitted('update:modelValue')).toBeTruthy()
    expect(wrapper.emitted('update:modelValue')![0]).toEqual([false])
    wrapper.unmount()
  })

  it('字段为 null/缺省时不崩溃并安全占位', () => {
    const bare: any = {
      id: 9,
      kind: '',
      message_id: null,
      turn_id: null,
      round_no: 1,
      attempt_no: 1,
      status: undefined,
      model: '',
      provider: '',
      base_url: '',
      request_url: '',
      request_headers: null,
      request_body: null,
      prompt_segments: null,
      response_body: null,
      error: '',
      duration_ms: undefined,
      created_at: '',
    }
    const wrapper = mountDialog({ requests: [bare] })
    expect(wrapper.find('[data-testid="llm-request-card-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-headers-0"]').text()).toBe('{}')
    expect(wrapper.find('[data-testid="llm-request-body-0"]').text()).toBe('null')
    expect(wrapper.find('[data-testid="llm-request-duration-0"]').text()).toBe('—')
    expect(wrapper.find('[data-testid="llm-request-status-0"]').text()).toBe('未知')
    expect(wrapper.find('[data-testid="llm-request-segments-0"]').text()).toContain('无 Prompt 分段记录')
    expect(wrapper.find('[data-testid="llm-request-response-0"]').text()).toContain('暂无响应内容')
    expect(wrapper.find('[data-testid="llm-request-response-0"]').attributes('open')).toBeUndefined()
    wrapper.unmount()
  })

  it('requests 传入 undefined 时按空态处理', () => {
    const wrapper = mountDialog({ requests: undefined as any })
    expect(wrapper.find('[data-testid="llm-request-empty"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('请求体/响应含循环引用等不可序列化值时不会抛错', () => {
    const cyclic: any = { name: 'loop' }
    cyclic.self = cyclic
    const wrapper = mountDialog({
      requests: [request({ request_body: cyclic, response_body: { content: 'ok' } })],
    })
    expect(wrapper.find('[data-testid="llm-request-card-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="llm-request-body-0"]').text()).toContain('loop')
    wrapper.unmount()
  })

  it('点击请求体复制按钮复制格式化请求体并反馈已复制', async () => {
    const body = { model: 'gpt-test', messages: [{ role: 'user', content: '复制请求体' }] }
    const wrapper = mountDialog({ requests: [request({ request_body: body })] })
    const btn = wrapper.find('[data-testid="llm-copy-request-body-0"]')
    expect(btn.exists()).toBe(true)
    expect(btn.text()).toBe('复制')
    await btn.trigger('click')
    await flushPromises()
    expect(clipboardWrite).toHaveBeenCalledTimes(1)
    expect(clipboardWrite).toHaveBeenCalledWith(JSON.stringify(body, null, 2))
    expect(btn.text()).toBe('已复制')
    wrapper.unmount()
  })

  it('点击响应原始 JSON 复制按钮复制格式化响应体并反馈已复制', async () => {
    const responseBody = {
      content: '最终回答',
      reasoning_content: '先思考一下',
      finish_reason: 'stop',
      model: 'gpt-test',
    }
    const wrapper = mountDialog({ requests: [request({ response_body: responseBody })] })
    const btn = wrapper.find('[data-testid="llm-copy-response-raw-0"]')
    expect(btn.exists()).toBe(true)
    await btn.trigger('click')
    await flushPromises()
    expect(clipboardWrite).toHaveBeenLastCalledWith(JSON.stringify(responseBody, null, 2))
    expect(btn.text()).toBe('已复制')
    wrapper.unmount()
  })

  it('卡片一键复制包含请求头、请求体、响应内容与响应原始 JSON', async () => {
    const body = { model: 'gpt-test', messages: [{ role: 'user', content: '你好' }] }
    const responseBody = {
      content: '你好呀',
      reasoning_content: '思考一下',
      finish_reason: 'stop',
      model: 'gpt-test',
    }
    const wrapper = mountDialog({
      requests: [request({ request_body: body, response_body: responseBody })],
    })
    const btn = wrapper.find('[data-testid="llm-copy-card-0"]')
    expect(btn.exists()).toBe(true)
    await btn.trigger('click')
    await flushPromises()
    const calls = clipboardWrite.mock.calls
    const copied = calls[calls.length - 1][0] as string
    expect(copied).toContain('请求头')
    expect(copied).toContain('"Authorization": "Bearer ***"')
    expect(copied).toContain('请求体')
    expect(copied).toContain('"content": "你好"')
    expect(copied).toContain('响应内容')
    expect(copied).toContain('你好呀')
    expect(copied).toContain('思考过程')
    expect(copied).toContain('思考一下')
    expect(copied).toContain('响应原始 JSON')
    expect(copied).toContain('"reasoning_content": "思考一下"')
    expect(btn.text()).toBe('已复制')
    wrapper.unmount()
  })

  it('请求头、响应内容与 Prompt 分段也可单独复制', async () => {
    const wrapper = mountDialog({
      requests: [
        request({
          prompt_segments: [
            segment({ key: 'system', label: '系统提示词', source: 'system_prompt', text: '系统内容' }),
          ],
          response_body: { content: '响应正文', finish_reason: 'stop', model: 'gpt-test' },
        }),
      ],
    })
    await wrapper.find('[data-testid="llm-copy-headers-0"]').trigger('click')
    await flushPromises()
    expect(clipboardWrite).toHaveBeenLastCalledWith(JSON.stringify(request().request_headers, null, 2))
    await wrapper.find('[data-testid="llm-copy-response-content-0"]').trigger('click')
    await flushPromises()
    expect(clipboardWrite).toHaveBeenLastCalledWith('响应正文')
    await wrapper.find('[data-testid="llm-copy-segment-0-0"]').trigger('click')
    await flushPromises()
    expect(clipboardWrite).toHaveBeenLastCalledWith('系统内容')
    wrapper.unmount()
  })

  it('点击复制按钮不会切换 details 的展开状态', async () => {
    const wrapper = mountDialog({ requests: [request()] })
    const rawDetails = wrapper.find('[data-testid="llm-request-response-raw-0"]')
    expect(rawDetails.attributes('open')).toBeUndefined()
    await wrapper.find('[data-testid="llm-copy-response-raw-0"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-request-response-raw-0"]').attributes('open')).toBeUndefined()
    await wrapper.find('[data-testid="llm-expand-response-raw-0"]').trigger('click')
    expect(wrapper.find('[data-testid="llm-request-response-raw-0"]').attributes('open')).toBeUndefined()
    expect(wrapper.find('[data-testid="llm-fullscreen-layer"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('复制失败时按钮反馈复制失败', async () => {
    clipboardWrite = mockClipboard(() => Promise.reject(new Error('denied')))
    const originalExecCommand = (document as any).execCommand
    ;(document as any).execCommand = undefined
    try {
      const wrapper = mountDialog({ requests: [request()] })
      const btn = wrapper.find('[data-testid="llm-copy-request-body-0"]')
      await btn.trigger('click')
      await flushPromises()
      expect(btn.text()).toBe('复制失败')
      wrapper.unmount()
    } finally {
      ;(document as any).execCommand = originalExecCommand
    }
  })

  it('点击卡片全屏按钮出现全屏层并包含该卡片关键内容，点击退出后消失', async () => {
    const wrapper = mountDialog({ requests: [request()] })
    expect(wrapper.find('[data-testid="llm-fullscreen-layer"]').exists()).toBe(false)
    const expandBtn = wrapper.find('[data-testid="llm-expand-card-0"]')
    expect(expandBtn.exists()).toBe(true)
    expect(expandBtn.attributes('title')).toBe('全屏查看')
    await expandBtn.trigger('click')
    const layer = wrapper.find('[data-testid="llm-fullscreen-layer"]')
    expect(layer.exists()).toBe(true)
    expect(layer.attributes('data-variant')).toBe('card')
    expect(layer.text()).toContain('第 1 轮 · 第 1 次请求')
    expect(layer.text()).toContain('进展顺利')
    expect(layer.text()).toContain('"model": "gpt-test"')
    expect(layer.find('[data-testid="llm-request-card-0"]').exists()).toBe(true)
    const closeBtn = wrapper.find('[data-testid="llm-expand-close"]')
    expect(closeBtn.exists()).toBe(true)
    expect(closeBtn.text()).toContain('退出全屏')
    await closeBtn.trigger('click')
    expect(wrapper.find('[data-testid="llm-fullscreen-layer"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('全屏状态下按 Esc 退出全屏且不影响外层弹窗', async () => {
    const wrapper = mountDialog({ requests: [request()] })
    await wrapper.find('[data-testid="llm-expand-card-0"]').trigger('click')
    expect(wrapper.find('[data-testid="llm-fullscreen-layer"]').exists()).toBe(true)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(wrapper.find('[data-testid="llm-fullscreen-layer"]').exists()).toBe(false)
    expect(wrapper.emitted('update:modelValue')).toBeFalsy()
    expect(wrapper.find('[data-testid="llm-request-dialog"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('点击响应原始 JSON 全屏按钮展示格式化原始 JSON，并保留复制与关闭', async () => {
    const responseBody = {
      content: '最终回答',
      reasoning_content: '先思考一下',
      tool_calls: [{ id: 'c1', type: 'function', function: { name: 'run_bash', arguments: '{}' } }],
      finish_reason: 'tool_calls',
      model: 'gpt-test',
    }
    const wrapper = mountDialog({ requests: [request({ response_body: responseBody })] })
    const expandBtn = wrapper.find('[data-testid="llm-expand-response-raw-0"]')
    expect(expandBtn.exists()).toBe(true)
    await expandBtn.trigger('click')
    const layer = wrapper.find('[data-testid="llm-fullscreen-layer"]')
    expect(layer.exists()).toBe(true)
    expect(layer.attributes('data-variant')).toBe('text')
    expect(layer.text()).toContain('响应原始 JSON')
    const pre = wrapper.find('[data-testid="llm-fullscreen-text"]')
    expect(pre.exists()).toBe(true)
    expect(pre.text()).toBe(JSON.stringify(responseBody, null, 2))
    await wrapper.find('[data-testid="llm-fullscreen-copy"]').trigger('click')
    await flushPromises()
    expect(clipboardWrite).toHaveBeenLastCalledWith(JSON.stringify(responseBody, null, 2))
    expect(wrapper.find('[data-testid="llm-fullscreen-copy"]').text()).toBe('已复制')
    await wrapper.find('[data-testid="llm-expand-close"]').trigger('click')
    expect(wrapper.find('[data-testid="llm-fullscreen-layer"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('live 模式下全屏层内容随 requests 同步更新', async () => {
    const wrapper = mountDialog({
      live: true,
      requests: [request({ status: 'running', response_body: { content: '第一段' } })],
    })
    const response = wrapper.find('[data-testid="llm-request-response-0"]')
    expect(response.attributes('open')).toBeDefined()
    await wrapper.find('[data-testid="llm-expand-response-content-0"]').trigger('click')
    expect(wrapper.find('[data-testid="llm-fullscreen-text"]').text()).toBe('第一段')
    // 打开全屏不会改动下层卡片的折叠状态
    expect(wrapper.find('[data-testid="llm-request-response-0"]').attributes('open')).toBeDefined()
    expect(wrapper.find('[data-testid="llm-request-response-raw-0"]').attributes('open')).toBeUndefined()
    await wrapper.setProps({
      requests: [
        request({
          status: 'success',
          response_body: { content: '第一段，补充完成', finish_reason: 'stop', model: 'gpt-test' },
        }),
      ],
    })
    expect(wrapper.find('[data-testid="llm-fullscreen-text"]').text()).toBe('第一段，补充完成')
    wrapper.unmount()
  })

  it('请求体全屏查看展示格式化 JSON 文本', async () => {
    const body = { model: 'gpt-test', messages: [{ role: 'user', content: '看请求体' }] }
    const wrapper = mountDialog({ requests: [request({ request_body: body })] })
    await wrapper.find('[data-testid="llm-expand-request-body-0"]').trigger('click')
    expect(wrapper.find('[data-testid="llm-fullscreen-text"]').text()).toBe(JSON.stringify(body, null, 2))
    await wrapper.find('[data-testid="llm-expand-close"]').trigger('click')
    expect(wrapper.find('[data-testid="llm-fullscreen-layer"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
