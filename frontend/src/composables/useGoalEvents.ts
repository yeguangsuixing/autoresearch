import { computed, ref, watch, type ComputedRef, type Ref } from 'vue'
import { api } from '../api/client'
import type { GoalDetail } from '../api/types'
import { errText } from '../utils/format'
import { eventKindOf } from '../utils/researchEvents'
import type { EventItem, EventKind } from '../utils/researchEvents'
import { useMessageWindow } from '../utils/useMessageWindow'

export type GoalEventsView = 'timeline' | 'audit'

/** 事件时间线首屏只渲染最近 N 条事件，每次「加载更早」向前补 STEP 条 */
export const GOAL_EVENTS_WINDOW_INITIAL = 100
export const GOAL_EVENTS_WINDOW_STEP = 100

type EventGroup = { key: string; serial: number | null; events: EventItem[] }

/**
 * 把事件列表按「同一实验的连续事件」分组。
 * 保留完整事件数组引用：窗口按事件条数裁剪后再分组，避免组内事件很多时仍整组渲染。
 */
function groupEvents(events: EventItem[]): EventGroup[] {
  const out: EventGroup[] = []
  for (const e of events) {
    const serial = e.serial ?? null
    const last = out[out.length - 1]
    if (serial != null && last && last.serial === serial) last.events.push(e)
    else out.push({ key: String(e.id), serial, events: [e] })
  }
  return out
}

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

  /** 切换目标 / 重新初始化：清空审计状态并回到时间线视图（事件窗口回到默认最近 N 条） */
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
    eventWindow.reset()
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

  /** 未裁剪的分组（供既有调用方 / 调试使用；面板只渲染 eventWindowGroups 窗口内的部分） */
  const eventGroups = computed<EventGroup[]>(() => groupEvents(filteredEvents.value))

  /* ---------- 事件列表渲染窗口：默认最近 100 条 + 「加载更早」 ---------- */

  /**
   * 窗口按「事件条数」裁剪（从末尾往前数），裁剪后再分组：
   * - 默认只渲染最近 GOAL_EVENTS_WINDOW_INITIAL 条事件，不受组内事件数量影响；
   * - forceAll：选用了非「全部」筛选时渲染全部（筛选结果通常少，且保证筛选能命中未渲染历史）。
   */
  const eventWindow = useMessageWindow<EventItem>(() => filteredEvents.value, {
    initial: GOAL_EVENTS_WINDOW_INITIAL,
    step: GOAL_EVENTS_WINDOW_STEP,
    forceAll: () => eventFilter.value !== 'all',
  })
  const eventWindowGroups = computed<EventGroup[]>(() => groupEvents(eventWindow.visible.value))

  /**
   * 用户是否点过「加载更早」（已加载的历史超出默认窗口）。
   * 只在用户主动向前加载后，才在轮询刷新时保留已加载历史的起点；
   * 默认窗口跟随列表末尾滑动（新事件挤掉最早的 1 条是预期行为）。
   */
  const earlierLoaded = ref(false)

  /** 当前窗口最早一条事件的 id（「已加载历史」的锚点）；空串表示锚点失效 */
  let windowAnchorId = ''

  function captureWindowAnchor(events: EventItem[], visibleCount: number): void {
    const shown = Math.min(Number(visibleCount) || 0, events.length)
    windowAnchorId = shown > 0 ? String(events[events.length - shown]?.id ?? '') : ''
  }

  /*
   * 轮询刷新会整体替换 goal（coordinator_events / log）以及切换筛选：
   * 若用户已加载更早的历史，记录当前窗口最早一条事件的 id 作为锚点；
   * 新列表到来时找到锚点位置，按「锚点到末尾」的条数扩大 visibleCount，
   * 保证已加载的旧事件不会被新事件挤出窗口；窗口末尾始终是最新事件。
   */
  watch(
    filteredEvents,
    (next, prev) => {
      const win = eventWindow.visibleCount
      if (!prev || !prev.length) {
        captureWindowAnchor(next || [], Number(win.value) || 0)
        return
      }
      if (!earlierLoaded.value) {
        captureWindowAnchor(next, Number(win.value) || 0)
        return
      }
      const anchorId = windowAnchorId
      if (!anchorId) return
      let anchorIdx = next.findIndex((e) => String(e?.id ?? '') === anchorId)
      if (anchorIdx < 0) {
        // 锚点事件已被后端裁剪掉：退而找旧列表里最早一个仍然存在的事件
        const prevIds = new Set(prev.map((e) => String(e?.id ?? '')))
        anchorIdx = next.findIndex((e) => prevIds.has(String(e?.id ?? '')))
      }
      if (anchorIdx < 0) {
        captureWindowAnchor(next, Number(win.value) || 0)
        return
      }
      const nextShown = next.length - anchorIdx
      if (nextShown > win.value) win.value = nextShown
      captureWindowAnchor(next, Number(win.value) || 0)
    },
    { flush: 'sync' },
  )

  function loadEarlierEvents(): boolean {
    const changed = eventWindow.loadEarlier()
    if (changed) {
      earlierLoaded.value = true
      captureWindowAnchor(filteredEvents.value, Number(eventWindow.visibleCount.value) || 0)
    }
    return changed
  }

  function resetEventWindow(): void {
    earlierLoaded.value = false
    eventWindow.reset()
    windowAnchorId = ''
  }

  /* ---------- 实验分组折叠状态（跨轮询/重新分组保留）：记录被用户收起的分组 key / 实验 serial ---------- */

  /** 被用户收起的分组：用「分组 key」或「实验 serial」记录（serial 让同一实验的多个分组片段一起联动） */
  const collapsedGroupKeys = ref<Map<string, number | null>>(new Map())

  function isGroupCollapsed(g: EventGroup): boolean {
    const map = collapsedGroupKeys.value
    if (map.size === 0) return false
    if (map.has(g.key)) return true
    if (g.serial == null) return false
    for (const serial of map.values()) {
      if (serial === g.serial) return true
    }
    return false
  }

  function setGroupCollapsed(g: EventGroup, collapsed: boolean): void {
    const prev = collapsedGroupKeys.value
    if (collapsed === isGroupCollapsed(g)) return
    const next = new Map(prev)
    if (collapsed) {
      // 同 serial 的所有分组片段一起折叠（新出现的片段也自动折叠）
      next.set(g.key, g.serial ?? null)
    } else {
      next.delete(g.key)
      if (g.serial != null) {
        for (const [key, serial] of Array.from(next.entries())) {
          if (serial === g.serial) next.delete(key)
        }
      }
    }
    collapsedGroupKeys.value = next
  }

  function onEventGroupToggle(g: EventGroup, event: Event): void {
    const details = event.target as HTMLDetailsElement | null
    setGroupCollapsed(g, !(details?.open ?? false))
  }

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
    eventWindowGroups,
    eventWindowHidden: eventWindow.hiddenCount,
    eventWindowLoadEarlierStep: eventWindow.loadEarlierStep,
    loadEarlierEvents,
    resetEventWindow,
    isGroupCollapsed,
    onEventGroupToggle,
  }
}
