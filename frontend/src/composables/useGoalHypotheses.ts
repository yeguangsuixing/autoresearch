import { computed, onBeforeUnmount, ref, type Ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus/es/components/message/index'
import { concludeGoalHypothesis, getGoalHypotheses } from '../api/client'
import type {
  GoalDetail,
  GoalHypothesis,
  GoalHypothesesResponse,
  HypothesisCounts,
  HypothesisStatus,
} from '../api/types'
import {
  HYPOTHESIS_COLLAPSED_CONCLUDED,
  HYPOTHESIS_CONCLUSION_MAX,
  computeHypothesisCounts,
  emptyHypothesisCounts,
  hypothesisCodeNum,
  hypothesisRecommendedLabel,
  hypothesisTimeValue,
  isHypothesisActive,
  normalizeHypothesisCounts,
} from '../utils/hypothesisView'
import { errText } from '../utils/format'
import { formatMetricValue, metricDefByKey } from '../utils/metricFormat'

export interface UseGoalHypothesesOptions {
  /** 当前目标详情（由父页面传入）；用于判断属主、目标 id 以及过期响应丢弃 */
  goal: Ref<GoalDetail | null>
  /** 指标定义（用于把假设预测里的 metric key 映射为展示文案） */
  metricDefs: Ref<any[]>
}

/**
 * 研究假设账本：数据拉取（含在飞保护/序号）、排序折叠、人工裁断弹窗状态。
 * 原逻辑位于 ResearchView.vue，拆分后由 GoalHypothesesCard.vue 使用。
 */
export function useGoalHypotheses({ goal, metricDefs }: UseGoalHypothesesOptions) {
  const route = useRoute()

  const hypotheses = ref<GoalHypothesis[]>([])
  const hypothesisCounts = ref<HypothesisCounts>(emptyHypothesisCounts())
  const hypothesesLoading = ref(false)
  const hypothesesLoaded = ref(false)
  const hypothesesError = ref('')
  const hypothesesExpanded = ref(false)
  let hypothesisReqSeq = 0
  let hypothesisReqInFlightGid = 0

  /** 列表排序：按 H 编号自然序；无编号的排在最后并按 id 兜底 */
  const sortedHypotheses = computed(() =>
    [...hypotheses.value].sort((a, b) => {
      const na = hypothesisCodeNum(a)
      const nb = hypothesisCodeNum(b)
      if (na !== nb) return na - nb
      return Number(a.id) - Number(b.id)
    }),
  )

  const concludedHypotheses = computed(() => sortedHypotheses.value.filter((h) => !isHypothesisActive(h.status)))

  /** 默认显示 open/testing + 最近 3 条已结论；展开后显示全部 */
  const visibleHypotheses = computed(() => {
    if (hypothesesExpanded.value) return sortedHypotheses.value
    const recent = [...concludedHypotheses.value]
      .sort((a, b) => hypothesisTimeValue(b) - hypothesisTimeValue(a))
      .slice(0, HYPOTHESIS_COLLAPSED_CONCLUDED)
    const recentIds = new Set(recent.map((h) => h.id))
    return sortedHypotheses.value.filter((h) => isHypothesisActive(h.status) || recentIds.has(h.id))
  })

  /** 头部统计：验证中 · 已证实 · 已证伪 · 待验证等非零项 + 总数；空账本显示「尚无假设」 */
  const hypothesisCountsText = computed(() => {
    const c = hypothesisCounts.value || emptyHypothesisCounts()
    const total = Math.max(Number(c.total) || 0, hypotheses.value.length)
    if (!total) return '尚无假设'
    const parts: string[] = []
    const add = (n: any, label: string) => {
      const v = Number(n) || 0
      if (v > 0) parts.push(`${label} ${v}`)
    }
    add(c.testing, '验证中')
    add(c.supported, '已证实')
    add(c.refuted, '已证伪')
    add(c.inconclusive, '暂不确定')
    add(c.dropped, '已放弃')
    add(c.open, '待验证')
    parts.push(`共 ${total} 条`)
    return parts.join(' · ')
  })

  /** 预测条件展示：预测：指标 op 阈值 @测试集 */
  function hypothesisPredictedText(h: GoalHypothesis): string {
    const p = h?.predicted
    if (!p) return ''
    const def = metricDefByKey(metricDefs.value, p.metric)
    const metric = String(def?.label || def?.name || p.metric || '').trim()
    const rawOp = String(p.op ?? '').trim()
    const opMap: Record<string, string> = { ge: '≥', gte: '≥', '>=': '≥', le: '≤', lte: '≤', '<=': '≤', gt: '>', lt: '<', eq: '=', '==': '=' }
    const op = opMap[rawOp.toLowerCase()] || rawOp
    let target = ''
    if (p.target !== null && p.target !== undefined && String(p.target) !== '') {
      target = def ? formatMetricValue(def, Number(p.target)) : String(p.target)
    }
    const testSet = String(p.test_set ?? '').trim()
    const head = [metric, op, target].filter((x) => String(x).length > 0).join(' ')
    return `预测：${head}${testSet ? ' @' + testSet : ''}`.trim()
  }

  /* ---------- 人工裁断弹窗状态 ---------- */

  const concludeOpen = ref(false)
  const concludeTarget = ref<GoalHypothesis | null>(null)
  const concludeStatus = ref<HypothesisStatus | ''>('')
  const concludeConclusion = ref('')
  const concludeSaving = ref(false)
  const concludeError = ref('')

  /** 人工裁断证据不足的提醒（不阻止保存）：仅当用户选择已证实/已证伪且自动证据不足以支撑 */
  const concludeEvidenceWarning = computed(() => {
    const h = concludeTarget.value
    if (!h) return ''
    const s = concludeStatus.value
    if (s !== 'supported' && s !== 'refuted') return ''
    const ev = h.evidence
    if (!ev) return ''
    const repeats = Number.isFinite(Number(ev.repeats)) ? Math.max(0, Number(ev.repeats)) : 0
    const hasControl = !!ev.has_control
    const lacks = ev.recommended === 'needs_more_data' || repeats < 2 || !hasControl
    if (!lacks) return ''
    const reasons: string[] = []
    if (repeats < 2) reasons.push(`仅 ${repeats} 个验证实验`)
    if (!hasControl) reasons.push('缺对照')
    return `证据不足（${reasons.join(' / ') || '自动证据不足'}），人工裁断将以你的判断为准`
  })

  /** 裁断弹窗自动证据小结：推荐结论 + 验证 N 次 · 有无对照 · 达标 x / 未达 y */
  const concludeEvidenceText = computed(() => {
    const h = concludeTarget.value
    const ev = h?.evidence
    if (!ev) return ''
    const n = Number.isFinite(Number(ev.repeats)) ? Math.max(0, Number(ev.repeats)) : 0
    const met = Number.isFinite(Number(ev.met_count)) ? Math.max(0, Number(ev.met_count)) : 0
    const notMet = Number.isFinite(Number(ev.not_met_count)) ? Math.max(0, Number(ev.not_met_count)) : 0
    const rec = hypothesisRecommendedLabel(h)
    const parts = [
      `验证 ${n} 次`,
      ev.has_control ? '有对照' : '无对照',
      `达标 ${met} / 未达 ${notMet}`,
    ]
    return `${rec ? rec + ' · ' : ''}${parts.join(' · ')}`
  })

  async function loadGoalHypotheses(force = false) {
    const gid = Number(route.params.id)
    if (!gid) return
    // 同一目标的请求已有在飞时跳过（轮询场景不堆积）；force（初始化/切换目标/重试）允许强制刷新
    if (!force && hypothesisReqInFlightGid === gid) return
    const seq = ++hypothesisReqSeq
    hypothesisReqInFlightGid = gid
    // 首次加载 / 用户重试才显示加载态；后台轮询刷新不切加载态，避免空账本在「尚无假设」与「加载中…」之间闪烁
    if (force || !hypothesesLoaded.value) hypothesesLoading.value = true
    try {
      const res = (await getGoalHypotheses(gid)) as GoalHypothesesResponse | null | undefined
      if (seq !== hypothesisReqSeq) return
      if (Number(route.params.id) !== gid) return
      if (goal.value && goal.value.id !== gid) return
      const list: GoalHypothesis[] = Array.isArray(res?.hypotheses) ? (res!.hypotheses as GoalHypothesis[]) : []
      hypotheses.value = list
      hypothesisCounts.value = normalizeHypothesisCounts(res?.counts, list)
      hypothesesLoaded.value = true
      hypothesesError.value = ''
    } catch (e) {
      if (seq !== hypothesisReqSeq) return
      if (Number(route.params.id) !== gid) return
      // 假设账本失败不阻断目标详情，仅在卡片内提示重试
      hypothesesError.value = errText(e)
    } finally {
      if (seq === hypothesisReqSeq) {
        hypothesisReqInFlightGid = 0
        hypothesesLoading.value = false
      }
    }
  }

  function resetGoalHypothesesState() {
    hypothesisReqSeq += 1
    hypothesisReqInFlightGid = 0
    hypotheses.value = []
    hypothesisCounts.value = emptyHypothesisCounts()
    hypothesesLoading.value = false
    hypothesesLoaded.value = false
    hypothesesError.value = ''
    hypothesesExpanded.value = false
    concludeOpen.value = false
    concludeTarget.value = null
    concludeStatus.value = ''
    concludeConclusion.value = ''
    concludeSaving.value = false
    concludeError.value = ''
  }

  /** 裁断成功后用返回 DTO 更新对应条目并重算 counts */
  function applyHypothesisUpdate(updated: GoalHypothesis | null | undefined, target: GoalHypothesis) {
    const next = hypotheses.value.slice()
    const idx = next.findIndex((x) => x && x.id === target.id)
    const merged: GoalHypothesis = updated && typeof updated === 'object' ? { ...target, ...updated } : target
    // 裁断响应未携带 evidence_warning（旧后端/明确为空）时清掉旧提示，避免残留
    if (updated && typeof updated === 'object' && !String(updated.evidence_warning ?? '').trim()) {
      delete (merged as any).evidence_warning
    }
    if (idx >= 0) next[idx] = merged
    else next.push(merged)
    hypotheses.value = next
    hypothesisCounts.value = computeHypothesisCounts(next)
  }

  const canSaveConclude = computed(
    () =>
      !concludeSaving.value &&
      !!concludeStatus.value &&
      concludeConclusion.value.trim().length > 0 &&
      concludeConclusion.value.trim().length <= HYPOTHESIS_CONCLUSION_MAX,
  )

  function openConcludeDialog(h: GoalHypothesis) {
    if (!goal.value?.mine) return
    concludeTarget.value = h
    concludeStatus.value = ''
    concludeConclusion.value = ''
    concludeError.value = ''
    concludeSaving.value = false
    concludeOpen.value = true
  }

  function resetConcludeForm() {
    if (concludeSaving.value) return
    concludeTarget.value = null
    concludeStatus.value = ''
    concludeConclusion.value = ''
    concludeError.value = ''
  }

  async function saveConclude() {
    const g = goal.value
    const h = concludeTarget.value
    if (!g || !h || !canSaveConclude.value) return
    const gid = g.id
    const status = concludeStatus.value as HypothesisStatus
    const conclusion = concludeConclusion.value.trim()
    concludeSaving.value = true
    concludeError.value = ''
    try {
      const updated = await concludeGoalHypothesis(gid, h.id, { status, conclusion })
      if (goal.value?.id !== gid) return
      applyHypothesisUpdate(updated, h)
      concludeOpen.value = false
      ElMessage.success('已记录假设裁断')
    } catch (e) {
      concludeError.value = errText(e)
    } finally {
      concludeSaving.value = false
    }
  }

  onBeforeUnmount(() => {
    hypothesisReqSeq += 1
    hypothesisReqInFlightGid = 0
  })

  return {
    hypotheses,
    hypothesisCounts,
    hypothesesLoading,
    hypothesesLoaded,
    hypothesesError,
    hypothesesExpanded,
    sortedHypotheses,
    concludedHypotheses,
    visibleHypotheses,
    hypothesisCountsText,
    hypothesisPredictedText,
    concludeOpen,
    concludeTarget,
    concludeStatus,
    concludeConclusion,
    concludeSaving,
    concludeError,
    concludeEvidenceWarning,
    concludeEvidenceText,
    canSaveConclude,
    loadGoalHypotheses,
    resetGoalHypothesesState,
    openConcludeDialog,
    resetConcludeForm,
    saveConclude,
  }
}
