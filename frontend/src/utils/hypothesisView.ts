import type {
  GoalHypothesis,
  HypothesisCounts,
  HypothesisEvidenceRecommendation,
  HypothesisStatus,
  HypothesisVerdict,
} from '../api/types'

// 研究假设账本的纯展示/判定辅助：从 ResearchView.vue 抽出，便于复用与单测。

export interface HypothesisStatusMeta {
  label: string
  cls: string
}

export const HYPOTHESIS_STATUS_META: Record<HypothesisStatus, HypothesisStatusMeta> = {
  open: { label: '待验证', cls: 'hypo-badge-muted' },
  testing: { label: '验证中', cls: 'hypo-badge-blue' },
  supported: { label: '已证实', cls: 'hypo-badge-ok' },
  refuted: { label: '已证伪', cls: 'hypo-badge-fail' },
  inconclusive: { label: '暂不确定', cls: 'hypo-badge-warn' },
  dropped: { label: '已放弃', cls: 'hypo-badge-dropped' },
}

export const CONCLUDE_STATUS_OPTIONS: { value: HypothesisStatus; label: string }[] = [
  { value: 'supported', label: '已证实' },
  { value: 'refuted', label: '已证伪' },
  { value: 'inconclusive', label: '暂不确定' },
  { value: 'dropped', label: '已放弃' },
]

export const HYPOTHESIS_CONCLUSION_MAX = 500

export const HYPOTHESIS_COLLAPSED_CONCLUDED = 3

export function emptyHypothesisCounts(): HypothesisCounts {
  return { total: 0, open: 0, testing: 0, supported: 0, refuted: 0, inconclusive: 0, dropped: 0 }
}

export function computeHypothesisCounts(list: GoalHypothesis[]): HypothesisCounts {
  const c = emptyHypothesisCounts()
  for (const h of list || []) {
    if (!h) continue
    c.total += 1
    const s = h.status
    if (s === 'open' || s === 'testing' || s === 'supported' || s === 'refuted' || s === 'inconclusive' || s === 'dropped') {
      c[s] += 1
    }
  }
  return c
}

/** 后端 counts 优先；缺失或与列表明显不一致（total=0 但列表非空）时按列表重算 */
export function normalizeHypothesisCounts(raw: any, list: GoalHypothesis[]): HypothesisCounts {
  const c = computeHypothesisCounts(list)
  if (!raw || typeof raw !== 'object') return c
  const rawTotal = Number(raw.total)
  if (Number.isFinite(rawTotal) && rawTotal >= 0 && !(rawTotal === 0 && c.total > 0)) c.total = rawTotal
  for (const k of ['open', 'testing', 'supported', 'refuted', 'inconclusive', 'dropped'] as const) {
    const n = Number(raw[k])
    if (Number.isFinite(n) && n >= 0) c[k] = n
  }
  return c
}

export function isHypothesisActive(status: string | null | undefined): boolean {
  return status === 'open' || status === 'testing'
}

export function hypothesisStatusLabel(status: string): string {
  return HYPOTHESIS_STATUS_META[status as HypothesisStatus]?.label || status || '未知'
}

export function hypothesisStatusClass(status: string): string {
  return HYPOTHESIS_STATUS_META[status as HypothesisStatus]?.cls || 'hypo-badge-muted'
}

export function hypothesisCodeNum(h: GoalHypothesis): number {
  const m = /(\d+)/.exec(String(h?.code || ''))
  return m ? Number(m[1]) : Number.MAX_SAFE_INTEGER
}

export function hypothesisTimeValue(h: GoalHypothesis): number {
  const raw = h?.concluded_at || h?.updated_at || h?.created_at || ''
  const t = Date.parse(String(raw))
  return Number.isFinite(t) ? t : 0
}

/** 条目级「判定」徽标：需补证据（橙）/ 建议证实（绿）/ 建议证伪（红）/ 证据不足（灰） */
export const HYPOTHESIS_RECOMMENDED_META: Record<HypothesisEvidenceRecommendation, HypothesisStatusMeta> = {
  needs_more_data: { label: '需补证据', cls: 'hypo-badge-warn' },
  supported: { label: '建议证实', cls: 'hypo-badge-ok' },
  refuted: { label: '建议证伪', cls: 'hypo-badge-fail' },
  inconclusive: { label: '证据不足', cls: 'hypo-badge-muted' },
}

export type ExperimentVerdictKey = 'met' | 'not_met' | 'inconclusive'

/** 实验级自动判定标记：✓ 达标 / ✗ 未达 / ? 无法判定 */
export const EXPERIMENT_VERDICT_META: Record<ExperimentVerdictKey, HypothesisStatusMeta> = {
  met: { label: '✓ 达标', cls: 'exp-verdict-met' },
  not_met: { label: '✗ 未达', cls: 'exp-verdict-not-met' },
  inconclusive: { label: '? 无法判定', cls: 'exp-verdict-inconclusive' },
}

export function experimentVerdictKey(verdict: HypothesisVerdict | null | undefined): ExperimentVerdictKey | '' {
  if (verdict === 'predicted_met') return 'met'
  if (verdict === 'predicted_not_met') return 'not_met'
  if (verdict === 'inconclusive') return 'inconclusive'
  return ''
}

export function experimentVerdictLabel(verdict: HypothesisVerdict | null | undefined): string {
  const k = experimentVerdictKey(verdict)
  return k ? EXPERIMENT_VERDICT_META[k].label : ''
}

export function experimentVerdictClass(verdict: HypothesisVerdict | null | undefined): string {
  const k = experimentVerdictKey(verdict)
  return k ? EXPERIMENT_VERDICT_META[k].cls : ''
}

export function experimentChipTitle(ex: { serial?: number; verdict?: HypothesisVerdict | null; verdict_note?: string } | null | undefined): string {
  const note = String(ex?.verdict_note ?? '').trim()
  if (note) return note
  const label = experimentVerdictLabel(ex?.verdict)
  return label ? `自动判定：${label}` : `查看 EXP-${ex?.serial} 实验报告`
}

/** 推荐结论：优先取 evidence.recommended；旧数据缺 evidence 时按实验 verdict 兜底推导 */
export function hypothesisRecommended(h: GoalHypothesis | null | undefined): HypothesisEvidenceRecommendation | '' {
  const raw = h?.evidence?.recommended
  if (raw && HYPOTHESIS_RECOMMENDED_META[raw as HypothesisEvidenceRecommendation]) {
    return raw as HypothesisEvidenceRecommendation
  }
  let met = 0
  let notMet = 0
  for (const ex of h?.experiments || []) {
    if (!ex) continue
    if (ex.verdict === 'predicted_met') met += 1
    else if (ex.verdict === 'predicted_not_met') notMet += 1
  }
  if (!met && !notMet) return ''
  if (met > notMet) return 'supported'
  if (notMet > met) return 'refuted'
  return 'inconclusive'
}

/** 条目已有自动判定信号：至少一条实验 verdict 或 evidence 字段存在 */
export function hasHypothesisVerdictSignal(h: GoalHypothesis | null | undefined): boolean {
  if (!h) return false
  if (h.evidence && typeof h.evidence === 'object') return true
  return Array.isArray(h.experiments) && h.experiments.some((ex) => !!ex && experimentVerdictKey(ex.verdict) !== '')
}

/** 推荐结论文案（未知值返回空串） */
export function hypothesisRecommendedLabel(h: GoalHypothesis | null | undefined): string {
  const r = hypothesisRecommended(h)
  return (r && HYPOTHESIS_RECOMMENDED_META[r]?.label) || ''
}

export function hypothesisRecommendedClass(h: GoalHypothesis | null | undefined): string {
  const r = hypothesisRecommended(h)
  return (r && HYPOTHESIS_RECOMMENDED_META[r]?.cls) || 'hypo-badge-muted'
}

/** 是否展示条目级「判定」徽标：有 verdict/evidence 信号且 status 仍为进行中（open/testing）；
 *  status 已结论（supported/refuted/inconclusive/dropped）时优先显示状态本身，不重复显示 recommended */
export function showHypothesisVerdictBadge(h: GoalHypothesis | null | undefined): boolean {
  if (!h) return false
  if (HYPOTHESIS_STATUS_META[h.status as HypothesisStatus] && !isHypothesisActive(h.status)) return false
  if (!hasHypothesisVerdictSignal(h)) return false
  return !!hypothesisRecommended(h)
}

export function hypothesisNeedsMoreData(h: GoalHypothesis | null | undefined): boolean {
  return hypothesisRecommended(h) === 'needs_more_data'
}

export function hypothesisEvidenceWarning(h: GoalHypothesis | null | undefined): string {
  return String(h?.evidence_warning ?? '').trim()
}

/** 证据行文案：验证 N 次 · 有/无对照 */
export function hypothesisEvidenceText(h: GoalHypothesis): string {
  const ev = h?.evidence
  if (!ev) return ''
  const n = Number.isFinite(Number(ev.repeats)) ? Math.max(0, Number(ev.repeats)) : 0
  return `验证 ${n} 次 · ${ev.has_control ? '有对照' : '无对照'}`
}
