import { describe, expect, it } from 'vitest'
import {
  conditionActualFromMetrics,
  conditionChipClass,
  conditionIcon,
  conditionName,
  conditionRequirement,
  conditionStateClass,
  conditionStateText,
  conditionSummary,
  evaluateCondition,
  formatConditionActualValue,
  formatMetricDelta,
  formatMetricText,
  formatMetricValue,
  metricDefByKey,
  metricDeltaClass,
  metricOp,
} from '../src/utils/metricFormat'

const wakeRateDef = {
  key: 'wake_rate', name: 'wake_rate', label: '唤醒率', unit: '%',
  direction: 'ge', decimals: 2, format: 'percent', test_metric: 'wake_rate',
  test_kind: 'wake', aggregate: 'single', summable: false,
}
const falseWakeDef = {
  key: 'false_wake_count', name: 'false_wake_count', label: '误唤醒次数', unit: '次',
  direction: 'le', decimals: 0, format: 'integer', test_metric: 'false_wake_count',
  test_kind: 'false_wake', aggregate: 'sum', summable: true,
}
const werDef = {
  key: 'wer', name: 'wer', label: 'WER', unit: '%',
  direction: 'le', decimals: 2, format: 'percent', test_metric: 'wer',
}
const latencyDef = {
  key: 'latency', name: 'latency', label: '延迟', unit: 'ms',
  direction: 'le', decimals: 2, format: 'ms',
}
const plainDef = {
  key: 'score', name: 'score', label: '综合分', unit: '',
  direction: 'ge', decimals: 3, format: 'number',
}

describe('formatMetricValue', () => {
  it('formats percent / integer / ms / number with def decimals', () => {
    expect(formatMetricValue(wakeRateDef, 96.2)).toBe('96.20%')
    expect(formatMetricValue(wakeRateDef, 0)).toBe('0.00%')
    expect(formatMetricValue(falseWakeDef, 3)).toBe('3')
    expect(formatMetricValue(falseWakeDef, 2.6)).toBe('3')
    expect(formatMetricValue(latencyDef, 14)).toBe('14.00 ms')
    expect(formatMetricValue(plainDef, 0.91234)).toBe('0.912')
    expect(formatMetricValue(werDef, 4.5)).toBe('4.50%')
  })

  it('returns em dash for null / undefined / NaN', () => {
    expect(formatMetricValue(wakeRateDef, null)).toBe('—')
    expect(formatMetricValue(wakeRateDef, undefined)).toBe('—')
    expect(formatMetricValue(undefined, null)).toBe('—')
    expect(formatMetricValue(wakeRateDef, Number.NaN)).toBe('—')
  })

  it('falls back to legacy shortVal when def is absent', () => {
    expect(formatMetricValue(undefined, 97.123, { domain: 0, index: 0 })).toBe('97.12%')
    expect(formatMetricValue(undefined, 11.5, { domain: 0, index: 2 })).toBe('11.50 ms')
    expect(formatMetricValue(undefined, 3.348, { domain: 1, index: 0 })).toBe('3.348')
    expect(formatMetricValue(undefined, 0.9123, { domain: 2, index: 0 })).toBe('0.912')
    expect(formatMetricValue(undefined, 18.5, { domain: 2, index: 2 })).toBe('18.50 ms')
    expect(formatMetricValue(undefined, null, { domain: 0, index: 0 })).toBe('—')
  })
})

describe('formatMetricText', () => {
  it('shows 未测量 for null/undefined/NaN and keeps normal formatting', () => {
    expect(formatMetricText(wakeRateDef, null)).toBe('未测量')
    expect(formatMetricText(wakeRateDef, undefined)).toBe('未测量')
    expect(formatMetricText(wakeRateDef, Number.NaN)).toBe('未测量')
    expect(formatMetricText(undefined, null, { domain: 0, index: 0 })).toBe('未测量')
    expect(formatMetricText(wakeRateDef, 0)).toBe('0.00%')
    expect(formatMetricText(falseWakeDef, 0)).toBe('0')
    expect(formatMetricText(undefined, 97.123, { domain: 0, index: 0 })).toBe('97.12%')
  })
})

describe('formatMetricDelta / metricDeltaClass', () => {
  it('formats deltas with sign and unit by def', () => {
    expect(formatMetricDelta(wakeRateDef, 1.234)).toBe('+1.23 pp')
    expect(formatMetricDelta(wakeRateDef, -0.5)).toBe('-0.50 pp')
    expect(formatMetricDelta(falseWakeDef, 2.4)).toBe('+2')
    expect(formatMetricDelta(falseWakeDef, -2.6)).toBe('-3')
    expect(formatMetricDelta(latencyDef, 1.5)).toBe('+1.50 ms')
    expect(formatMetricDelta(plainDef, -0.0123)).toBe('-0.012')
  })

  it('falls back to legacy fmtDelta', () => {
    expect(formatMetricDelta(undefined, 0.123, { domain: 0, index: 0 })).toBe('+0.12 pp')
    expect(formatMetricDelta(undefined, -0.04, { domain: 1, index: 2 })).toBe('-0.040')
    expect(formatMetricDelta(undefined, -1.5, { domain: 2, index: 2 })).toBe('-1.50 ms')
  })

  it('marks direction-aware deltas', () => {
    expect(metricDeltaClass(wakeRateDef, 0.5)).toBe('delta up')
    expect(metricDeltaClass(wakeRateDef, -0.5)).toBe('delta down')
    expect(metricDeltaClass(werDef, -0.5)).toBe('delta up')
    expect(metricDeltaClass(werDef, 0.5)).toBe('delta down')
    // legacy: 第 3 个指标低者更优
    expect(metricDeltaClass(undefined, 0.2, { domain: 0, index: 2 })).toBe('delta down')
    expect(metricDeltaClass(undefined, 0.2, { domain: 0, index: 0 })).toBe('delta up')
  })
})

describe('metricOp', () => {
  it('uses direction and legacy index fallback', () => {
    expect(metricOp(wakeRateDef)).toBe('≥')
    expect(metricOp(werDef)).toBe('≤')
    expect(metricOp(falseWakeDef)).toBe('≤')
    expect(metricOp(undefined)).toBe('≥')
    expect(metricOp(undefined, { index: 2 })).toBe('≤')
    expect(metricOp(undefined, { index: 0 })).toBe('≥')
  })
})

describe('conditionSummary', () => {
  it('prefers backend text', () => {
    expect(conditionSummary({ text: '唤醒测试集A 唤醒率 ≥ 95%', metric: 'wake_rate' })).toBe('唤醒测试集A 唤醒率 ≥ 95%')
  })

  it('builds single / avg / sum summaries', () => {
    expect(
      conditionSummary({ metric: 'wake_rate', metric_label: '唤醒率', scope: 'single', tests: ['唤醒测试集A'], op: 'ge', value: 95, unit: '%' }),
    ).toBe('唤醒测试集A 唤醒率 ≥ 95%')
    expect(
      conditionSummary({ metric: 'wake_rate', metric_label: '唤醒率', scope: 'avg', tests: ['测试集A', '测试集B'], op: 'ge', value: 93, unit: '%' }),
    ).toBe('测试集A、测试集B 平均唤醒率 ≥ 93%')
    const sum = conditionSummary({ metric: 'false_wake_count', metric_label: '误唤醒次数', scope: 'sum', tests: ['测试集A', '测试集B'], op: 'le', value: 8, unit: '次' })
    expect(sum).toContain('测试集A、测试集B 总误唤醒次数 ≤ 8')
  })
})

describe('condition helpers', () => {
  const cond = { id: 'c1', metric: 'wake_rate', metric_label: '唤醒率', scope: 'single', tests: ['唤醒测试集A'], op: 'ge', value: 95, unit: '%' }

  it('finds metric defs by key', () => {
    expect(metricDefByKey([wakeRateDef, werDef], 'wer')).toBe(werDef)
    expect(metricDefByKey(undefined, 'wer')).toBeUndefined()
    expect(metricDefByKey([wakeRateDef], 'missing')).toBeUndefined()
  })

  it('formats condition actual / requirement / name', () => {
    const defs = [wakeRateDef, falseWakeDef]
    expect(formatConditionActualValue({ ...cond, actual: 96.2 }, defs)).toBe('96.20%')
    expect(formatConditionActualValue({ ...cond, actual: null }, defs)).toBe('—')
    expect(formatConditionActualValue({ metric: 'wake_rate', actual: 96.2, unit: '%' }, [])).toBe('96.2%')
    expect(conditionRequirement({ ...cond, text: '唤醒测试集A 唤醒率 ≥ 95%' }, defs)).toBe('唤醒测试集A 唤醒率 ≥ 95%')
    expect(conditionRequirement(cond, defs)).toBe('≥ 95.00%')
    expect(conditionName(cond, defs)).toBe('唤醒测试集A 唤醒率')
    expect(
      conditionName({ metric: 'wake_rate', scope: 'avg', tests: ['A', 'B'] }, defs),
    ).toBe('A、B 平均唤醒率')
  })

  it('maps condition state to icon / text / class', () => {
    const ok = { actual: 96.2, satisfied: true, missing: false }
    const fail = { actual: 90, satisfied: false, missing: false }
    const missing = { actual: null, satisfied: false, missing: true }
    expect(conditionIcon(ok)).toBe('✓')
    expect(conditionIcon(fail)).toBe('✗')
    expect(conditionIcon(missing)).toBe('—')
    expect(conditionStateText(ok)).toBe('满足')
    expect(conditionStateText(fail)).toBe('未满足')
    expect(conditionStateText(missing)).toBe('无数据')
    expect(conditionStateClass(ok)).toBe('cond-ok')
    expect(conditionStateClass(fail)).toBe('cond-fail')
    expect(conditionStateClass(missing)).toBe('cond-missing')
    expect(conditionChipClass(ok)).toBe('cond-chip-ok')
    expect(conditionChipClass(fail)).toBe('cond-chip-fail')
    expect(conditionChipClass(missing)).toBe('cond-chip-missing')
  })

  it('derives actual values from best_test_metrics', () => {
    const tm = {
      唤醒测试集A: { wake_rate: 96.2 },
      唤醒测试集B: { wake_rate: 94.0 },
      误唤醒测试集B: { false_wake_count: 3 },
    }
    expect(conditionActualFromMetrics({ ...cond, tests: ['唤醒测试集A'] }, tm)).toBe(96.2)
    expect(conditionActualFromMetrics({ ...cond, scope: 'avg', tests: ['唤醒测试集A', '唤醒测试集B'] }, tm)).toBeCloseTo(95.1)
    expect(conditionActualFromMetrics({ metric: 'false_wake_count', scope: 'sum', tests: ['误唤醒测试集B'] }, tm)).toBe(3)
    expect(conditionActualFromMetrics({ ...cond, tests: ['不存在'] }, tm)).toBeNull()
    expect(conditionActualFromMetrics(cond, null)).toBeNull()
  })

  it('evaluates conditions by op', () => {
    expect(evaluateCondition(cond, 95)).toBe(true)
    expect(evaluateCondition(cond, 94.99)).toBe(false)
    expect(evaluateCondition({ op: 'le', value: 8 }, 8)).toBe(true)
    expect(evaluateCondition({ op: 'le', value: 8 }, 9)).toBe(false)
    expect(evaluateCondition(cond, null)).toBe(false)
  })
})
