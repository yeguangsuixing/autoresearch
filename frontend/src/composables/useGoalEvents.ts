import { computed, ref, type Ref } from 'vue'
import { api } from '../api/client'
import type { GoalDetail } from '../api/types'
import { errText } from '../utils/format'
import { eventKindOf } from '../utils/researchEvents'
import type { EventItem, EventKind } from '../utils/researchEvents'

export type GoalEventsView = 'timeline' | 'audit'

/**
 * 目标详情页「协调时间线与活动审计」：时间线筛选/按实验分组 + 运维审计（按需加载、分页、状态筛选）。
 * 原逻辑位于 ResearchView.vue，拆分后由 GoalEventsPanel.vue 使用。
 */
export function useGoalEvents(goal: Ref<GoalDetail | null>) {
  const AUDIT_PAGE = 20
  const auditEvents = ref<any[]>([])
  const auditTotal = ref(0)
  const auditOffset = ref(0)
  const auditStatus = ref('')
  const auditQuery = ref('')
  const auditLoading = ref(false)
  const auditError = ref('')
  let auditSeq = 0
  const goalEventsView = ref<GoalEventsView>('timeline')
  let auditLoaded = false

  function showGoalEventsView(view: GoalEventsView) {
    if (view === 'audit' && !goal.value?.mine) return
    goalEventsView.value = view
    // 审计视图按需加载：只有第一次切入时才请求
    if (view === 'audit' && !auditLoaded) {
      auditLoaded = true
      void loadAudit(true)
    }
  }

  function setAuditStatus(status: string) {
    auditStatus.value = status
    void loadAudit(true)
  }

  function auditDetailText(a: any): string {
    const detail = a?.detail
    if (!detail || (typeof detail === 'object' && !Object.keys(detail).length)) return ''
    try {
      return JSON.stringify(detail, null, 2).slice(0, 2000)
    } catch {
      return String(detail)
    }
  }

  async function loadAudit(reset = false, delta = 0) {
    if (!goal.value?.mine) return
    const seq = ++auditSeq
    if (reset) auditOffset.value = 0
    else auditOffset.value = Math.max(0, auditOffset.value + delta)
    auditLoading.value = true
    auditError.value = ''
    try {
      const params = new URLSearchParams({ limit: String(AUDIT_PAGE), offset: String(auditOffset.value) })
      if (auditStatus.value) params.set('status', auditStatus.value)
      if (auditQuery.value.trim()) params.set('q', auditQuery.value.trim())
      const res = await api.get(`/goals/${goal.value.id}/audit?${params.toString()}`)
      if (seq !== auditSeq) return
      auditEvents.value = Array.isArray(res?.items) ? res.items : []
      auditTotal.value = Number(res?.total) || 0
      auditOffset.value = Number(res?.offset) || 0
    } catch (e) {
      if (seq !== auditSeq) return
      auditError.value = errText(e)
    } finally {
      if (seq === auditSeq) auditLoading.value = false
    }
  }

  /** 切换目标 / 重新初始化：清空审计状态并回到时间线视图 */
  function resetGoalEventsState() {
    auditEvents.value = []
    auditTotal.value = 0
    auditOffset.value = 0
    auditStatus.value = ''
    auditQuery.value = ''
    auditError.value = ''
    auditSeq += 1
    goalEventsView.value = 'timeline'
    auditLoaded = false
  }

  /* ---------- 协调事件：筛选与按实验分组 ---------- */

  const EVENT_FILTERS: { key: EventKind; label: string }[] = [
    { key: 'all', label: '全部' },
    { key: 'experiment', label: '实验' },
    { key: 'tool', label: '派发' },
    { key: 'platform', label: '平台' },
    { key: 'log', label: '协调动作' },
    { key: 'warn', label: '仅异常' },
  ]
  const eventFilter = ref<EventKind>('all')

  const allEvents = computed<EventItem[]>(() => {
    const base = goal.value?.coordinator_events || []
    const logs = (goal.value?.log || []).map((text, i) => {
      const m = /#(\d+)/.exec(String(text || ''))
      return {
        id: 'log-' + i,
        text: String(text || ''),
        serial: m ? Number(m[1]) : null,
        created_at: '',
      } as EventItem
    })
    return [...base, ...logs]
  })

  const eventCounts = computed<Record<string, number>>(() => {
    const counts: Record<string, number> = { all: allEvents.value.length, experiment: 0, platform: 0, tool: 0, log: 0, warn: 0 }
    for (const e of allEvents.value) counts[eventKindOf(e)] += 1
    return counts
  })

  const filteredEvents = computed<EventItem[]>(() => {
    if (eventFilter.value === 'all') return allEvents.value
    return allEvents.value.filter((e) => eventKindOf(e) === eventFilter.value)
  })

  const eventGroups = computed<{ key: string; serial: number | null; events: EventItem[] }[]>(() => {
    const out: { key: string; serial: number | null; events: EventItem[] }[] = []
    for (const e of filteredEvents.value) {
      const serial = e.serial ?? null
      const last = out[out.length - 1]
      if (serial != null && last && last.serial === serial) last.events.push(e)
      else out.push({ key: String(e.id), serial, events: [e] })
    }
    return out
  })

  return {
    AUDIT_PAGE,
    auditEvents,
    auditTotal,
    auditOffset,
    auditStatus,
    auditQuery,
    auditLoading,
    auditError,
    goalEventsView,
    showGoalEventsView,
    setAuditStatus,
    auditDetailText,
    loadAudit,
    resetGoalEventsState,
    EVENT_FILTERS,
    eventFilter,
    eventCounts,
    eventGroups,
  }
}
