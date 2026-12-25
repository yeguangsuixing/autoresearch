import type { ChatSummaryInfo, GoalCondition, MetricDef, TestItem, TestKind, TestKindOption } from '../api/types'

/**
 * 统一时间展示：后端 DTO 输出东八区时间（形如 2026-12-23 17:20:26，可能用 T 分隔或带毫秒）。
 * 保证输出带日期，避免只看到时分秒；无法识别时原样返回。
 * short=true 输出「12-23 17:20:26」（消息列表场景），否则「2026-12-23 17:20:26」。
 */
export function fmtDateTime(value?: string | null, opts: { short?: boolean } = {}): string {
  const text = String(value ?? '').trim()
  if (!text) return ''
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?/.exec(text)
  if (!m) return text
  const clock = `${m[4]}:${m[5]}:${m[6] ?? '00'}`
  return opts.short ? `${m[2]}-${m[3]} ${clock}` : `${m[1]}-${m[2]}-${m[3]} ${clock}`
}

export function ratioOf(rows: any[], row: any): string {
  const weight = (r: any) => Number(Array.isArray(r) ? r[3] || 0 : r.weight || 0)
  const total = rows.reduce((s, r) => s + weight(r), 0)
  if (total <= 0) return '0.0%'
  return `${((100 * weight(row)) / total).toFixed(1)}%`
}

export function shortVal(domain: number, index: number, value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  if (domain === 1) return Number(value).toFixed(3)
  if (domain === 2) return index === 2 ? `${Number(value).toFixed(2)} ms` : Number(value).toFixed(3)
  return index < 2 ? `${Number(value).toFixed(2)}%` : `${Number(value).toFixed(2)} ms`
}

/**
 * 统一指标展示：null / undefined / NaN → 「未测量」，否则按 decimals / unit 格式化。
 * 用于新建项目基线、新建目标最佳值等「尚未测量」场景；实验结果历史仍用 shortVal / fmtMetric 的「—」。
 */
export function metricText(value: number | null | undefined, decimals = 2, unit = ''): string {
  if (value === null || value === undefined) return '未测量'
  const n = Number(value)
  if (!Number.isFinite(n)) return '未测量'
  const d = Number.isFinite(decimals) ? Math.max(0, Math.floor(decimals)) : 2
  const text = d === 0 ? String(Math.round(n)) : n.toFixed(d)
  const u = String(unit ?? '')
  if (!u) return text
  if (u === '%' || u === '次') return `${text}${u}`
  return `${text} ${u}`
}

/** 一组指标是否全部未测量（null / undefined / NaN）；空数组也视为未测量 */
export function allMetricsBlank(values: Array<number | null | undefined> | null | undefined): boolean {
  if (!Array.isArray(values) || !values.length) return true
  return values.every((v) => v === null || v === undefined || !Number.isFinite(Number(v)))
}

export function stateClass(state: string): string {
  if (state === '研究中' || state === '恢复中') return 'state-run'
  if (state === '已达成') return 'state-done'
  if (state === '已终止' || state === '已修订' || state === '终止中') return 'state-stop'
  if (state === '干预中' || state === '已暂停' || state === '暂停中') return 'state-warn'
  return 'state-idle'
}

export function statusClass(status: string): string {
  if (status === '刷新最佳') return 'tag best'
  if (status === '失败' || status === '中断') return 'tag fail'
  if (status === '运行中') return 'tag run'
  if (status === '已终止' || status === '已修订') return 'tag fail'
  return 'tag gray'
}

export function deltaClass(domain: number, index: number, delta: number): string {
  const good = index === 2 ? delta <= 0 : delta >= 0
  return good ? 'delta up' : 'delta down'
}

export function fmtDelta(domain: number, index: number, delta: number): string {
  let n: string
  if (domain === 1) n = delta.toFixed(3)
  else if (domain === 2) n = index === 2 ? `${delta.toFixed(2)} ms` : delta.toFixed(3)
  else n = index < 2 ? `${delta.toFixed(2)} pp` : `${delta.toFixed(2)} ms`
  return (delta > 0 ? '+' : '') + n
}

/** 真实训练（SSH 远端）状态的简短中文标签；无状态或未知状态时返回原值 / 空串 */
export function remoteStatusLabel(status?: string | null, exitCode?: number | null): string {
  if (!status) return ''
  if (status === 'submitted') return '远端已提交'
  if (status === 'running') return '远端运行中'
  if (status === 'vanished') return '远端状态丢失'
  if (status === 'error') return '远端执行失败'
  if (status === 'cancelled') return '远端已取消'
  if (status === 'exited') {
    if (exitCode === 0) return '远端已完成'
    if (exitCode !== null && exitCode !== undefined) return `远端退出码 ${exitCode}`
    return '远端已退出'
  }
  return status
}

/** 对话滚动摘要的元信息行：模型 / 更新时间 / 覆盖消息 / 摘要 token 数（缺省项省略） */
export function summaryMetaText(
  info?: Pick<ChatSummaryInfo, 'model' | 'updated_at' | 'covered_id' | 'summary_tokens'> | null,
): string {
  if (!info) return ''
  const parts: string[] = []
  const model = String(info.model ?? '').trim()
  if (model) parts.push(`模型 ${model}`)
  const updated = String(info.updated_at ?? '').trim()
  if (updated) parts.push(`更新于 ${updated}`)
  if (info.covered_id !== null && info.covered_id !== undefined) parts.push(`覆盖消息 #${info.covered_id}`)
  parts.push(`约 ${Number(info.summary_tokens) || 0} tokens`)
  return parts.join(' · ')
}

export function errText(e: any): string {
  if (!e) return '操作失败'
  if (typeof e === 'string') return e
  if (e instanceof Error) return e.message
  return String(e)
}

/* ---------- 指标定义 / 目标条件格式化 ---------- */

/** 指标单位（如 % / 次 / ms），无定义时返回空串 */
export function metricUnit(def?: MetricDef | null): string {
  if (!def) return ''
  return String(def.unit ?? '')
}

/** 指标优化方向：ge（越大越好）/ le（越小越好），缺省为 ge */
export function metricDirection(def?: MetricDef | null): 'ge' | 'le' {
  return def?.direction === 'le' ? 'le' : 'ge'
}

/** 比较符展示：ge → ≥，le → ≤ */
export function opSymbol(op?: string | null): string {
  return op === 'le' ? '≤' : '≥'
}

function trimFixed(n: number, decimals: number): string {
  const d = Number.isFinite(decimals) && decimals >= 0 ? Math.floor(decimals) : 2
  return String(Number(n.toFixed(d)))
}

/**
 * 按指标定义格式化数值。
 * defs 缺失（或该下标无定义）时回退到 shortVal(domain, i, value)，保持旧组件行为不变。
 * withUnit=false 时不追加单位（percent / ms 的 % / ms 属于数值格式本身，仍保留）。
 */
export function fmtMetric(
  defs: MetricDef[] | null | undefined,
  i: number,
  value: number | null | undefined,
  domain = 0,
  withUnit = true,
): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  const def = Array.isArray(defs) ? defs[i] : undefined
  if (!def) return shortVal(domain, i, value)
  const n = Number(value)
  const dec = Number.isFinite(def.decimals) ? Math.max(0, Math.floor(def.decimals)) : 2
  const fmt = String(def.format || '')
  if (fmt === 'percent') return `${n.toFixed(dec)}%`
  if (fmt === 'integer') return `${Math.round(n)}${withUnit && def.unit ? ' ' + def.unit : ''}`
  if (fmt === 'ms') return `${n.toFixed(dec)} ms`
  const base = n.toFixed(dec)
  return withUnit && def.unit ? `${base} ${def.unit}` : base
}

/** 条件文本中的数值格式：percent 带 %，integer 取整，其余按 decimals 且去掉多余尾零 */
export function conditionValueText(value: number | string | null | undefined, def?: MetricDef | null): string {
  if (value === null || value === undefined || value === '') return '—'
  const n = Number(value)
  if (!Number.isFinite(n)) return '—'
  if (!def) return String(n)
  const dec = Number.isFinite(def.decimals) ? Math.max(0, Math.floor(def.decimals)) : 2
  if (def.format === 'integer') return String(Math.round(n))
  if (def.format === 'percent') return `${trimFixed(n, dec)}%`
  if (def.format === 'ms') return `${trimFixed(n, dec)} ms`
  return trimFixed(n, dec)
}

/**
 * 生成目标条件摘要文本，例如：
 * - single：唤醒测试集A 唤醒率 ≥ 95%
 * - avg：A、B 平均唤醒率 ≥ 93%
 * - sum：A、B 总误唤醒次数 ≤ 8
 */
export function conditionText(cond: Partial<GoalCondition>, defs?: MetricDef[] | null): string {
  if (!cond) return ''
  const def = (defs || []).find((d) => d.key === cond.metric)
  const label = String(cond.metric_label || def?.name || cond.metric || '')
  const tests = Array.isArray(cond.tests) ? cond.tests.map((t) => String(t)) : []
  const op = opSymbol(cond.op || def?.direction)
  const unit = String(cond.unit ?? def?.unit ?? '')
  let valText = conditionValueText(cond.value as any, def)
  if (valText !== '—' && unit && unit !== '%' && unit !== '次' && !valText.endsWith(unit)) {
    valText = `${valText} ${unit}`
  } else if (valText !== '—' && unit === '%' && !valText.endsWith('%')) {
    valText = `${valText}%`
  }
  const scope = cond.scope || 'single'
  if (scope === 'avg') {
    return `${tests.join('、') || '测试集'} 平均${label} ${op} ${valText}`
  }
  if (scope === 'sum') {
    return `${tests.join('、') || '测试集'} 总${label} ${op} ${valText}`
  }
  return `${tests[0] || '测试集'} ${label} ${op} ${valText}`
}

/** 判断指标定义中是否存在可用于目标条件的指标（带 test_metric） */
export function hasConditionMetrics(defs?: MetricDef[] | null): boolean {
  return Array.isArray(defs) && defs.some((d) => !!d && !!d.test_metric)
}

/** 读取测试集条目的类型（兼容 3/4 元组） */
export function testKind(t: TestItem | any[] | null | undefined): TestKind {
  if (!Array.isArray(t)) return ''
  const k = String(t[3] ?? '')
  return k === 'wake' || k === 'false_wake' ? k : ''
}

/** 测试集类型中文标签；优先使用后端 test_kind_options */
export function testKindLabel(kind: string | null | undefined, options?: TestKindOption[] | null): string {
  const k = String(kind ?? '')
  const found = Array.isArray(options) ? options.find((o) => String(o.value ?? '') === k) : undefined
  if (found?.label) return found.label
  if (k === 'wake') return '唤醒测试集'
  if (k === 'false_wake') return '误唤醒测试集'
  return '普通测试集'
}
