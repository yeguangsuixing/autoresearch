import { fmtDelta, metricText, shortVal } from './format'

/**
 * 新任务类型（唤醒 / ASR / 视觉 / 声学 / 通用）的指标定义与条件格式化工具。
 * 本文件只增不改：legacy 项目（无 metric_defs / conditions）走 ./format 的旧格式化逻辑，保持既有显示不变。
 */

export interface MetricDefLike {
  key: string
  name?: string
  label?: string
  unit?: string
  direction?: 'ge' | 'le' | string
  decimals?: number
  format?: 'percent' | 'integer' | 'ms' | 'number' | string
  test_metric?: string | null
  test_kind?: any
  aggregate?: string
  summable?: boolean
}

export interface MetricFallback {
  domain?: number
  index?: number
}

function isBlank(v: any): boolean {
  return v === null || v === undefined || (typeof v === 'number' && Number.isNaN(v))
}

function decimalsOf(def: any): number {
  const n = Number(def?.decimals)
  return Number.isFinite(n) ? Math.max(0, Math.round(n)) : 2
}

/** 目标方向符号：direction=le 显示 ≤，否则 ≥；无 def 时按 legacy 第 3 个指标（index=2）为 ≤ 回退 */
export function metricOp(def?: any, fallback?: MetricFallback): string {
  if (def && def.direction) return def.direction === 'le' ? '≤' : '≥'
  return (fallback?.index ?? -1) === 2 ? '≤' : '≥'
}

/** 按指标定义格式化数值；无 def（legacy 项目）回退 shortVal(domain, index, value) */
export function formatMetricValue(def: any | undefined, value: number | null | undefined, fallback?: MetricFallback): string {
  if (isBlank(value)) return '—'
  const v = Number(value)
  if (Number.isNaN(v)) return '—'
  if (!def || !def.format) return shortVal(fallback?.domain ?? 0, fallback?.index ?? 0, v)
  const d = decimalsOf(def)
  switch (def.format) {
    case 'percent':
      return `${v.toFixed(d)}%`
    case 'integer':
      return `${Math.round(v)}`
    case 'ms':
      return `${v.toFixed(d)} ms`
    default:
      return v.toFixed(d)
  }
}

/**
 * 目标最佳 / 项目基线等「当前值」展示：null / undefined / NaN → 「未测量」，
 * 其余沿用 formatMetricValue 既有规则（含 legacy shortVal 回退），不改变实验结果历史的「—」。
 */
export function formatMetricText(def: any | undefined, value: number | null | undefined, fallback?: MetricFallback): string {
  if (isBlank(value)) return metricText(value)
  return formatMetricValue(def, value, fallback)
}

/** 带正负号与单位的差值；无 def 时回退 fmtDelta(domain, index, delta) */
export function formatMetricDelta(def: any | undefined, delta: number, fallback?: MetricFallback): string {
  const v = Number(delta) || 0
  if (!def || !def.format) return fmtDelta(fallback?.domain ?? 0, fallback?.index ?? 0, v)
  const d = decimalsOf(def)
  switch (def.format) {
    case 'percent':
      return (v > 0 ? '+' : '') + `${v.toFixed(d)} pp`
    case 'integer': {
      const r = Math.round(v)
      return (r > 0 ? '+' : '') + `${r}`
    }
    case 'ms':
      return (v > 0 ? '+' : '') + `${v.toFixed(d)} ms`
    default:
      return (v > 0 ? '+' : '') + v.toFixed(d)
  }
}

/** 差值好坏样式：direction=le 时下降为好；无 def 时 legacy 第 3 个指标为 le */
export function metricDeltaClass(def: any | undefined, delta: number, fallback?: MetricFallback): string {
  const le = def && def.direction ? def.direction === 'le' : (fallback?.index ?? -1) === 2
  const good = le ? delta <= 0 : delta >= 0
  return good ? 'delta up' : 'delta down'
}

export function metricDefByKey(defs: any[] | undefined | null, key: string | null | undefined): any | undefined {
  if (!Array.isArray(defs) || !key) return undefined
  return defs.find((d) => d && d.key === key)
}

/** 条件中文摘要：优先使用后端 text；否则按 scope/tests/metric_label/value/unit 生成 */
export function conditionSummary(cond: any): string {
  if (!cond) return ''
  if (cond.text) return String(cond.text)
  const tests: string[] = Array.isArray(cond.tests) ? cond.tests.filter(Boolean).map(String) : []
  const label = String(cond.metric_label || cond.metric || '')
  const op = cond.op === 'le' || cond.op === '≤' ? '≤' : cond.op === 'ge' || cond.op === '≥' ? '≥' : cond.op ? String(cond.op) : '≥'
  const unit = cond.unit ? String(cond.unit) : ''
  let num = cond.value === null || cond.value === undefined ? '—' : String(cond.value)
  if (cond.value !== null && cond.value !== undefined) {
    if (unit === '%') num = `${num}%`
    else if (unit === '次') num = `${num} 次`
    else if (unit) num = `${num} ${unit}`
  }
  let name = label
  if (cond.scope === 'avg' && !name.startsWith('平均')) name = `平均${name}`
  else if (cond.scope === 'sum' && !name.startsWith('总')) name = `总${name}`
  const prefix = tests.length ? `${tests.join('、')} ` : ''
  return `${prefix}${name} ${op} ${num}`.trim()
}

/** 条件展示名：测试集 + （平均/总）+ 指标名 */
export function conditionName(row: any, defs?: any[] | null): string {
  if (!row) return ''
  const def = metricDefByKey(defs, row.metric)
  const label = row.metric_label || def?.label || def?.name || row.metric || ''
  const tests: string[] = Array.isArray(row.tests) ? row.tests.filter(Boolean).map(String) : []
  const scope = row.scope === 'avg' ? '平均' : row.scope === 'sum' ? '总' : ''
  const name = scope && !String(label).startsWith(scope) ? `${scope}${label}` : String(label)
  return `${tests.join('、')}${tests.length ? ' ' : ''}${name}`.trim()
}

/** 条件要求文本：优先使用 text；否则 op + 格式化后的阈值 */
export function conditionRequirement(row: any, defs?: any[] | null): string {
  if (!row) return ''
  if (row.text) return String(row.text)
  const def = metricDefByKey(defs, row.metric)
  const op = row.op === 'le' ? '≤' : row.op === 'ge' ? '≥' : metricOp(def)
  const unit = row.unit ? String(row.unit) : ''
  let val = '—'
  if (row.value !== null && row.value !== undefined) {
    if (def) val = formatMetricValue(def, row.value)
    else if (unit === '%') val = `${row.value}%`
    else if (unit) val = `${row.value} ${unit}`
    else val = String(row.value)
  }
  return `${op} ${val}`
}

/** 条件实测值格式化：有对应指标定义时按 format/decimals 格式化，否则按 unit 简单拼接 */
export function formatConditionActualValue(row: any, defs?: any[] | null): string {
  if (!row || row.actual === null || row.actual === undefined) return '—'
  const def = metricDefByKey(defs, row.metric)
  if (def) return formatMetricValue(def, row.actual)
  const v = Number(row.actual)
  const s = Number.isFinite(v) ? String(Math.round(v * 1000) / 1000) : String(row.actual)
  const unit = row.unit ? String(row.unit) : ''
  if (unit === '%') return `${s}%`
  return unit ? `${s} ${unit}` : s
}

/** 条件是否缺失数据 */
export function conditionIsMissing(row: any): boolean {
  if (!row) return true
  if (row.missing) return true
  return row.actual === null || row.actual === undefined || Number.isNaN(Number(row.actual))
}

/** 条件状态图标：✓ 满足 / ✗ 未满足 / — 无数据 */
export function conditionIcon(row: any): string {
  if (conditionIsMissing(row)) return '—'
  return row.satisfied ? '✓' : '✗'
}

/** 条件状态文字：满足 / 未满足 / 无数据 */
export function conditionStateText(row: any): string {
  if (conditionIsMissing(row)) return '无数据'
  return row.satisfied ? '满足' : '未满足'
}

/** 条件状态样式类：cond-ok / cond-fail / cond-missing */
export function conditionStateClass(row: any): string {
  if (conditionIsMissing(row)) return 'cond-missing'
  return row.satisfied ? 'cond-ok' : 'cond-fail'
}

/** 由按测试集指标（{测试集: {指标键: 数值}}）推导条件的实测值：single 取单集，avg 取平均，sum 求和 */
export function conditionActualFromMetrics(
  cond: any,
  testMetrics: Record<string, Record<string, number>> | undefined | null,
): number | null {
  if (!cond || !testMetrics) return null
  const metric = cond.metric
  const tests: string[] = Array.isArray(cond.tests) ? cond.tests.filter(Boolean).map(String) : []
  const vals: number[] = []
  if (tests.length) {
    for (const t of tests) {
      const row = testMetrics[t]
      const v = row ? row[metric] : undefined
      if (v !== null && v !== undefined && Number.isFinite(Number(v))) vals.push(Number(v))
    }
  } else {
    for (const row of Object.values(testMetrics)) {
      const v = row ? (row as any)[metric] : undefined
      if (v !== null && v !== undefined && Number.isFinite(Number(v))) vals.push(Number(v))
    }
  }
  if (!vals.length) return null
  if (cond.scope === 'avg') return vals.reduce((a, b) => a + b, 0) / vals.length
  if (cond.scope === 'sum') return vals.reduce((a, b) => a + b, 0)
  return vals[0]
}

/** 判断实测值是否满足条件 */
export function evaluateCondition(cond: any, actual: number | null | undefined): boolean {
  if (actual === null || actual === undefined || Number.isNaN(Number(actual))) return false
  const target = Number(cond?.value)
  if (!Number.isFinite(target)) return false
  const v = Number(actual)
  return cond?.op === 'le' ? v <= target : v >= target
}

/** 条件 chip 状态样式类（供目标条件条 / 图谱条件概览使用） */
export function conditionChipClass(row: any): string {
  return `cond-chip-${conditionStateClass(row).replace('cond-', '')}`
}
