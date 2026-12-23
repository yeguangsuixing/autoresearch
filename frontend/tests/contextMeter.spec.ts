import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ContextMeter from '../src/components/ContextMeter.vue'

function usage(overrides: Record<string, any> = {}) {
  return {
    configured: true,
    total: 1000,
    used: 500,
    percent: 50,
    free: 500,
    over: false,
    budget: 800,
    compact_ratio: 0.75,
    compact_trigger: 600,
    parts: [
      { key: 'system', label: 'System Prompt', tokens: 200, percent: 20 },
      { key: 'tools', label: '工具定义', tokens: 100, percent: 10 },
      { key: 'context', label: '项目档案上下文', tokens: 100, percent: 10 },
      { key: 'summary', label: '压缩摘要', tokens: 0, percent: 0 },
      { key: 'messages', label: '对话消息', tokens: 100, percent: 10 },
    ],
    ...overrides,
  }
}

describe('ContextMeter', () => {
  it('renders summary, stacked bar segments, colors and legend when configured', () => {
    const w = mount(ContextMeter, { props: { usage: usage() } })
    expect(w.find('[data-testid="chat-context-meter"]').exists()).toBe(true)
    expect(w.find('[data-testid="chat-context-summary"]').text()).toBe('已用 500 / 1000 tokens（50%）')
    expect(w.find('[data-testid="chat-context-bar"]').exists()).toBe(true)

    const expected: Record<string, [string, RegExp]> = {
      system: ['20%', /6c5ce7|rgb\(108,\s*92,\s*231\)/i],
      tools: ['10%', /f59e0b|rgb\(245,\s*158,\s*11\)/i],
      context: ['10%', /10b981|rgb\(16,\s*185,\s*129\)/i],
      summary: ['0%', /e17055|rgb\(225,\s*112,\s*85\)/i],
      messages: ['10%', /0984e3|rgb\(9,\s*132,\s*227\)/i],
    }
    for (const [key, [width, color]] of Object.entries(expected)) {
      const seg = w.find(`[data-testid="chat-context-seg-${key}"]`)
      expect(seg.exists()).toBe(true)
      const style = seg.attributes('style') || ''
      expect(style).toContain(`width: ${width}`)
      expect(style).toMatch(color)
    }
    const free = w.find('[data-testid="chat-context-seg-free"]')
    expect(free.exists()).toBe(true)
    expect(free.attributes('style')).toContain('width: 50%')
    expect(free.attributes('style')).toMatch(/e5e7eb|rgb\(229,\s*231,\s*235\)/i)
    expect(free.attributes('title')).toContain('剩余')

    expect(w.find('[data-testid="chat-context-legend-system"]').text()).toContain('System Prompt 20%')
    expect(w.find('[data-testid="chat-context-legend-tools"]').text()).toContain('工具定义 10%')
    expect(w.find('[data-testid="chat-context-legend-context"]').text()).toContain('项目档案上下文 10%')
    expect(w.find('[data-testid="chat-context-legend-summary"]').text()).toContain('压缩摘要 0%')
    expect(w.find('[data-testid="chat-context-legend-messages"]').text()).toContain('对话消息 10%')
    expect(w.find('[data-testid="chat-context-legend-free"]').text()).toContain('剩余 50%')

    const btn = w.find('[data-testid="chat-compact-btn"]')
    expect(btn.text()).toBe('手动压缩')
    expect(btn.attributes('disabled')).toBeUndefined()
  })

  it('shows unconfigured state and disables compaction', () => {
    const u = usage({ configured: false, total: 0, used: 350, percent: 0, free: 0 })
    u.parts = u.parts.map((p: any) => ({ ...p, percent: 0 }))
    const w = mount(ContextMeter, { props: { usage: u } })
    expect(w.find('[data-testid="chat-context-summary"]').text()).toBe('未配置上下文窗口')
    const btn = w.find('[data-testid="chat-compact-btn"]')
    expect(btn.attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid="chat-context-seg-free"]').attributes('style')).toContain('width: 100%')
    expect(w.find('[data-testid="chat-context-legend-free"]').exists()).toBe(false)
  })

  it('normalizes segment widths when used exceeds total', () => {
    const u = usage({
      total: 100,
      used: 200,
      percent: 200,
      free: 0,
      over: true,
      parts: [
        { key: 'system', label: 'System Prompt', tokens: 150, percent: 150 },
        { key: 'messages', label: '对话消息', tokens: 50, percent: 50 },
      ],
    })
    const w = mount(ContextMeter, { props: { usage: u } })
    expect(w.find('[data-testid="chat-context-summary"]').text()).toBe('已用 200 / 100 tokens（200%）')
    expect(w.find('[data-testid="chat-context-seg-system"]').attributes('style')).toContain('width: 75%')
    expect(w.find('[data-testid="chat-context-seg-messages"]').attributes('style')).toContain('width: 25%')
    expect(w.find('[data-testid="chat-context-seg-free"]').exists()).toBe(false)
  })

  it('emits compact on click and disables while compacting or disabled', async () => {
    const w = mount(ContextMeter, { props: { usage: usage() } })
    await w.find('[data-testid="chat-compact-btn"]').trigger('click')
    expect(w.emitted('compact')).toHaveLength(1)

    await w.setProps({ compacting: true })
    const btn = w.find('[data-testid="chat-compact-btn"]')
    expect(btn.text()).toBe('压缩中…')
    expect(btn.attributes('disabled')).toBeDefined()
    await btn.trigger('click')
    expect(w.emitted('compact')).toHaveLength(1)

    const w2 = mount(ContextMeter, { props: { usage: usage(), disabled: true } })
    expect(w2.find('[data-testid="chat-compact-btn"]').attributes('disabled')).toBeDefined()
  })

  it('does not crash without usage', () => {
    const w = mount(ContextMeter, { props: {} })
    expect(w.find('[data-testid="chat-context-summary"]').text()).toBe('未配置上下文窗口')
    expect(w.find('[data-testid="chat-context-bar"]').exists()).toBe(true)
  })
})
