/**
 * 桌面端系统通知偏好（与 desktop/notify-prefs.js 保持同一规则，供渲染进程本地预过滤与面板编辑）。
 * 规则：总开关 → 分类开关(info/warning/critical) → critical 直接放行 → 静音目标/项目 → 免打扰时段。
 */

export interface NotificationPrefs {
  enabled: boolean
  kinds: { info: boolean; warning: boolean; critical: boolean }
  dndEnabled: boolean
  dndStart: string
  dndEnd: string
  mutedGoals: number[]
  mutedProjects: number[]
  groupWindowMs: number
}

export const DEFAULT_NOTIFY_PREFS: NotificationPrefs = {
  enabled: true,
  kinds: { info: true, warning: true, critical: true },
  dndEnabled: false,
  dndStart: '22:00',
  dndEnd: '08:00',
  mutedGoals: [],
  mutedProjects: [],
  groupWindowMs: 1500,
}

function normalizeTime(value: any, fallback: string): string {
  const m = /^(\d{1,2}):(\d{2})$/.exec(String(value || '').trim())
  if (!m) return fallback
  const h = Number(m[1])
  const min = Number(m[2])
  if (!Number.isInteger(h) || !Number.isInteger(min) || h > 23 || min > 59) return fallback
  return `${String(h).padStart(2, '0')}:${String(min).padStart(2, '0')}`
}

function toMinutes(hhmm: string, fallback = 0): number {
  const norm = normalizeTime(hhmm, '')
  if (!norm) return fallback
  const [h, m] = norm.split(':').map(Number)
  return h * 60 + m
}

function normalizeIdList(value: any): number[] {
  const arr = Array.isArray(value) ? value : []
  const set = new Set<number>()
  for (const x of arr) {
    const n = Number(x)
    if (Number.isInteger(n) && n > 0) set.add(n)
  }
  return Array.from(set)
}

export function normalizeNotifyPrefs(raw: any): NotificationPrefs {
  const src = raw && typeof raw === 'object' ? raw : {}
  const kinds = src.kinds && typeof src.kinds === 'object' ? src.kinds : {}
  const groupWindow = Number(src.groupWindowMs)
  return {
    enabled: src.enabled !== false,
    kinds: {
      info: kinds.info !== false,
      warning: kinds.warning !== false,
      critical: kinds.critical !== false,
    },
    dndEnabled: Boolean(src.dndEnabled),
    dndStart: normalizeTime(src.dndStart, DEFAULT_NOTIFY_PREFS.dndStart),
    dndEnd: normalizeTime(src.dndEnd, DEFAULT_NOTIFY_PREFS.dndEnd),
    mutedGoals: normalizeIdList(src.mutedGoals),
    mutedProjects: normalizeIdList(src.mutedProjects),
    groupWindowMs: Number.isFinite(groupWindow) && groupWindow >= 0
      ? Math.min(10000, Math.round(groupWindow))
      : DEFAULT_NOTIFY_PREFS.groupWindowMs,
  }
}

export function inQuietHours(prefs: NotificationPrefs, date: Date = new Date()): boolean {
  if (!prefs.dndEnabled) return false
  const start = toMinutes(prefs.dndStart)
  const end = toMinutes(prefs.dndEnd)
  if (start === end) return false
  const now = date.getHours() * 60 + date.getMinutes()
  if (start < end) return now >= start && now < end
  return now >= start || now < end
}

/** 从通知的 link_path（或 target_type + target_id）解析目标/项目 ID，用于静音匹配 */
export function notifyTargetOf(item: { link_path?: string; target_type?: string; target_id?: number | null }): { goalId: number; projectId: number } {
  const path = String(item?.link_path || '')
  let goalId = 0
  let projectId = 0
  const gm = /^\/goals\/(\d+)/.exec(path)
  if (gm) goalId = Number(gm[1])
  const pm = /^\/projects\/(\d+)/.exec(path)
  if (pm) projectId = Number(pm[1])
  if (!goalId && item?.target_type === 'goal') goalId = Number(item.target_id) || 0
  if (!projectId && item?.target_type === 'project') projectId = Number(item.target_id) || 0
  return { goalId, projectId }
}

export function shouldDesktopNotify(
  prefs: NotificationPrefs,
  item: { severity?: string; link_path?: string; target_type?: string; target_id?: number | null },
  now: Date = new Date(),
): { notify: boolean; reason: string } {
  if (!prefs.enabled) return { notify: false, reason: 'disabled' }
  const sev = ['info', 'warning', 'critical'].includes(String(item?.severity)) ? String(item.severity) : 'info'
  if (!prefs.kinds[sev as 'info' | 'warning' | 'critical']) return { notify: false, reason: 'kind-disabled' }
  if (sev === 'critical') return { notify: true, reason: 'critical' }
  const { goalId, projectId } = notifyTargetOf(item)
  if (goalId && prefs.mutedGoals.includes(goalId)) return { notify: false, reason: 'muted-goal' }
  if (projectId && prefs.mutedProjects.includes(projectId)) return { notify: false, reason: 'muted-project' }
  if (inQuietHours(prefs, now)) return { notify: false, reason: 'dnd' }
  return { notify: true, reason: 'ok' }
}

/** 从通知列表条目读取所属目标/项目（用于「静音此目标 / 静音此项目」按钮） */
export function notifyTargetIds(item: { link_path?: string; target_type?: string; target_id?: number | null }): { goalId: number; projectId: number } {
  return notifyTargetOf(item)
}
