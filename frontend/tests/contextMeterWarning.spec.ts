import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ContextMeter from '../src/components/ContextMeter.vue'

function usage(overrides: Record<string, any> = {}) {
  return {
    configured: true,
    total: 1000,
    used: 720,
    percent: 72,
    free: 280,
    over: false,
    budget: 800,
    compact_ratio: 0.75,
    compact_trigger: 600,
    parts: [
      { key: 'system', label: 'System Prompt', tokens: 300, percent: 30 },
      { key: 'messages', label: '对话消息', tokens: 420, percent: 42 },
    ],
    ...overrides,
  }
}

function mountMeter(u: any) {
  return mount(ContextMeter, { props: { usage: u } })
}

describe('ContextMeter 上下文预警', () => {
  it('后端显式 warning_level=warn 时展示琥珀色预警提示与对应 testid', () => {
    const w = mountMeter(usage({
      percent: 72,
      warning: true,
      warning_level: 'warn',
      warning_threshold: 70,
    }))
    expect(w.find('[data-testid="context-meter"]').exists()).toBe(true)
    // 原有 testid 保留
    expect(w.find('[data-testid="chat-context-meter"]').exists()).toBe(true)
    const tip = w.find('[data-testid="context-warning"]')
    expect(tip.exists()).toBe(true)
    expect(tip.attributes('data-level')).toBe('warn')
    expect(tip.classes()).toContain('warn')
    expect(tip.text()).toBe('上下文已用 72%，接近压缩阈值 75%（还差 3%）')
    expect(tip.text()).not.toContain('自动压缩')

    const pct = w.find('[data-testid="context-percent"]')
    expect(pct.exists()).toBe(true)
    expect(pct.text()).toBe('72%')
    expect(pct.classes()).toContain('level-warn')
    expect(w.find('[data-testid="chat-context-summary"]').text()).toBe('已用 720 / 1000 tokens（72%）')

    // 保留分片条与刻度
    expect(w.find('[data-testid="chat-context-bar"]').classes()).toContain('level-warn')
    expect(w.find('[data-testid="context-mark-warn"]').exists()).toBe(true)
    expect(w.find('[data-testid="context-mark-compact"]').attributes('style')).toContain('left: 75%')
  })

  it('后端显式 warning_level=critical 时展示红色提示并提示将自动压缩', () => {
    const w = mountMeter(usage({
      used: 820,
      percent: 82,
      warning: true,
      warning_level: 'critical',
      warning_threshold: 70,
    }))
    const tip = w.find('[data-testid="context-warning"]')
    expect(tip.exists()).toBe(true)
    expect(tip.attributes('data-level')).toBe('critical')
    expect(tip.classes()).toContain('critical')
    expect(tip.text()).toBe('上下文已用 82%，已达到压缩阈值 75%，将自动压缩')

    expect(w.find('[data-testid="context-percent"]').classes()).toContain('level-critical')
    expect(w.find('[data-testid="chat-context-bar"]').classes()).toContain('level-critical')
  })

  it('显式 warning_level=ok 或 warning=false 时不显示预警', () => {
    const ok = mountMeter(usage({ percent: 50, warning: false, warning_level: 'ok' }))
    expect(ok.find('[data-testid="context-warning"]').exists()).toBe(false)
    expect(ok.find('[data-testid="context-percent"]').classes()).toContain('level-ok')

    const okLow = mountMeter(usage({ percent: 50 }))
    expect(okLow.find('[data-testid="context-warning"]').exists()).toBe(false)
  })

  it('后端缺失新字段时按 percent 与 compact_ratio 推断：69 不预警，70 为 warn', () => {
    const at69 = mountMeter(usage({ used: 690, percent: 69, compact_ratio: 0.75 }))
    expect(at69.find('[data-testid="context-warning"]').exists()).toBe(false)

    const at70 = mountMeter(usage({ used: 700, percent: 70, compact_ratio: 0.75 }))
    const tip = at70.find('[data-testid="context-warning"]')
    expect(tip.exists()).toBe(true)
    expect(tip.attributes('data-level')).toBe('warn')
    expect(tip.text()).toBe('上下文已用 70%，接近压缩阈值 75%（还差 5%）')
  })

  it('缺失新字段时 75%（达到压缩阈值）与 90% 均推断为 critical', () => {
    const at75 = mountMeter(usage({ used: 750, percent: 75, compact_ratio: 0.75 }))
    expect(at75.find('[data-testid="context-warning"]').attributes('data-level')).toBe('critical')
    expect(at75.find('[data-testid="context-warning"]').text()).toBe(
      '上下文已用 75%，已达到压缩阈值 75%，将自动压缩',
    )

    // 无 compact_ratio 时 90% 作为 critical 兜底
    const at90 = mountMeter(usage({ used: 900, percent: 90, compact_ratio: undefined }))
    const tip = at90.find('[data-testid="context-warning"]')
    expect(tip.attributes('data-level')).toBe('critical')
    expect(tip.text()).toContain('上下文已用 90%')
    expect(tip.text()).toContain('将自动压缩')

    // 无 compact_ratio 时 85% 仍是 warn
    const at85 = mountMeter(usage({ used: 850, percent: 85, compact_ratio: undefined }))
    expect(at85.find('[data-testid="context-warning"]').attributes('data-level')).toBe('warn')
    expect(at85.find('[data-testid="context-warning"]').text()).toBe('上下文已用 85%，请注意上下文占用')
  })

  it('compact_ratio 只存在于 calc 中时也能推断阈值', () => {
    const w = mountMeter(usage({
      used: 800,
      percent: 80,
      compact_ratio: undefined,
      calc: {
        window: 1000,
        protocol: 0,
        max_output: 0,
        thinking: 0,
        output_reserve: 0,
        input_budget: 1000,
        compact_ratio: 0.8,
      },
    }))
    expect(w.find('[data-testid="context-warning"]').attributes('data-level')).toBe('critical')
    expect(w.find('[data-testid="context-warning"]').text()).toContain('压缩阈值 80%')
    expect(w.find('[data-testid="context-mark-compact"]').attributes('style')).toContain('left: 80%')
  })

  it('只有 warning=true 而无 warning_level 时按 warn 展示', () => {
    const w = mountMeter(usage({ used: 700, percent: 70, warning: true, compact_ratio: 0.75 }))
    const tip = w.find('[data-testid="context-warning"]')
    expect(tip.exists()).toBe(true)
    expect(tip.attributes('data-level')).toBe('warn')
  })

  it('无 percent 数据或未配置时不显示预警', () => {
    const noPercent = mountMeter(usage({ percent: undefined, used: 0, total: 0, warning: true }))
    expect(noPercent.find('[data-testid="context-warning"]').exists()).toBe(false)

    const unconfigured = mountMeter(usage({ configured: false, percent: 80, total: 0 }))
    expect(unconfigured.find('[data-testid="context-warning"]').exists()).toBe(false)
    expect(unconfigured.find('[data-testid="chat-context-summary"]').text()).toBe('未配置上下文窗口')

    const empty = mount(ContextMeter, { props: {} })
    expect(empty.find('[data-testid="context-warning"]').exists()).toBe(false)
  })

  it('未达到预警时保持原样式，不显示预警提示，但保留 70% / 压缩触发刻度', () => {
    const w = mountMeter(usage({ used: 500, percent: 50 }))
    expect(w.find('[data-testid="context-warning"]').exists()).toBe(false)
    expect(w.find('[data-testid="context-meter"]').attributes('data-warning-level')).toBe('ok')
    expect(w.find('[data-testid="context-percent"]').classes()).toContain('level-ok')
    expect(w.find('[data-testid="context-mark-warn"]').attributes('style')).toContain('left: 70%')
    expect(w.find('[data-testid="context-mark-compact"]').attributes('style')).toContain('left: 75%')
    expect(w.find('[data-testid="chat-context-calc"]').exists()).toBe(false)
  })
})
