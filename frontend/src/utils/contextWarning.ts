/**
 * 上下文占用预警（前端推断 + 后端显式字段兼容）。
 *
 * 后端 usage 契约：
 * - warning: boolean（percent >= 70）
 * - warning_level: 'ok' | 'warn' | 'critical'（>= compact_ratio*100 或 90 为 critical，>= 70 为 warn）
 * - warning_threshold: number（默认 70）
 * 旧响应缺少上述字段时，按 percent 与 compact_ratio 自行推断，不报错。
 */

export type ContextWarningLevel = 'ok' | 'warn' | 'critical'

export interface ContextWarningInfo {
  level: ContextWarningLevel
  /** 是否达到预警（warn / critical） */
  warning: boolean
  /** 预警百分比阈值（默认 70） */
  threshold: number
  /** 压缩触发百分比（compact_ratio * 100）；未知时为 null */
  compactPercent: number | null
  /** 中文提示文案；level 为 ok 时为空串 */
  text: string
}

const DEFAULT_THRESHOLD = 70
const DEFAULT_CRITICAL = 90

/** 百分比数字的展示格式：整数不带小数，否则保留 1 位小数 */
export function formatPercentValue(n: number): string {
  if (!Number.isFinite(n)) return ''
  const rounded = Math.round(n * 10) / 10
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1)
}

function parseCompactPercent(usage: any): number | null {
  const raw = usage?.compact_ratio ?? usage?.calc?.compact_ratio
  const ratio = Number(raw)
  if (!Number.isFinite(ratio) || ratio <= 0) return null
  return ratio > 1 ? ratio : ratio * 100
}

function buildText(level: ContextWarningLevel, percent: number, compactPercent: number | null): string {
  const p = formatPercentValue(percent)
  if (level === 'warn') {
    if (compactPercent != null && percent < compactPercent) {
      const gap = Math.round((compactPercent - percent) * 10) / 10
      return `上下文已用 ${p}%，接近压缩阈值 ${formatPercentValue(compactPercent)}%（还差 ${formatPercentValue(gap)}%）`
    }
    return `上下文已用 ${p}%，请注意上下文占用`
  }
  if (level === 'critical') {
    if (percent > 100) return `上下文已用 ${p}%，已超出上下文窗口，将自动压缩`
    if (compactPercent != null && percent >= compactPercent) {
      return `上下文已用 ${p}%，已达到压缩阈值 ${formatPercentValue(compactPercent)}%，将自动压缩`
    }
    if (compactPercent != null) {
      return `上下文已用 ${p}%，接近压缩阈值 ${formatPercentValue(compactPercent)}%，将自动压缩`
    }
    return `上下文已用 ${p}%，上下文占用较高，将自动压缩`
  }
  return ''
}

export function resolveContextWarning(usage: any): ContextWarningInfo {
  const thresholdRaw = Number(usage?.warning_threshold)
  const threshold = Number.isFinite(thresholdRaw) && thresholdRaw > 0 ? thresholdRaw : DEFAULT_THRESHOLD
  const compactPercent = parseCompactPercent(usage)
  const empty: ContextWarningInfo = { level: 'ok', warning: false, threshold, compactPercent, text: '' }

  if (!usage || typeof usage !== 'object' || !usage.configured) return empty
  // 没有 percent 数据时不推断预警（保持现状）
  if (usage.percent === undefined || usage.percent === null || usage.percent === '') return empty
  const percent = Number(usage.percent)
  if (!Number.isFinite(percent)) return empty

  // critical 触发点：压缩阈值或 90% 中较早到达者
  const criticalAt = compactPercent != null ? Math.min(compactPercent, DEFAULT_CRITICAL) : DEFAULT_CRITICAL

  const explicitRaw = typeof usage.warning_level === 'string' ? usage.warning_level.trim().toLowerCase() : ''
  const explicitLevel: ContextWarningLevel | null =
    explicitRaw === 'ok' || explicitRaw === 'warn' || explicitRaw === 'critical' ? explicitRaw : null

  let level: ContextWarningLevel
  if (explicitLevel) {
    level = explicitLevel
  } else if (usage.warning === false) {
    level = 'ok'
  } else if (percent >= criticalAt) {
    level = 'critical'
  } else if (percent >= threshold || usage.warning === true) {
    level = 'warn'
  } else {
    level = 'ok'
  }

  return {
    level,
    warning: level !== 'ok',
    threshold,
    compactPercent,
    text: buildText(level, percent, compactPercent),
  }
}
