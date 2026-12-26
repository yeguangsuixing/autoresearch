import type { GoalDetail } from '../api/types'

// 目标事件流（协调者事件 + 日志）的纯展示辅助：从 ResearchView.vue 抽出。

export type EventItem = NonNullable<GoalDetail['coordinator_events']>[number]

export type EventKind = 'all' | 'experiment' | 'platform' | 'tool' | 'log' | 'warn'

export function eventKindOf(e: EventItem): Exclude<EventKind, 'all'> {
  if (String(e.id || '').startsWith('log-')) return 'log'
  const text = String(e.text || '')
  if (/失败|错误|异常|中断|超时|拦截|error|failed/i.test(text)) return 'warn'
  if (/派发给|工具|调用/.test(text)) return 'tool'
  if (e.serial != null) return 'experiment'
  return 'platform'
}

/** 事件正文：去掉「通知协调者 · 状态 · 」前缀，保留可读内容 */
export function eventText(e: EventItem): string {
  return String(e.text || '').replace(/^通知协调者 · [^·]+ · /, '')
}
