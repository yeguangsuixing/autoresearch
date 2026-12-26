/**
 * 桌面端系统通知偏好（纯函数，可在 Node 中单测）。
 *
 * - normalizePrefs：清洗/补全偏好（启用开关、分类开关、免打扰时段、静音目标/项目、聚合窗口）。
 * - inQuietHours：判断本地时间是否落在免打扰时段（支持跨午夜，如 22:00–08:00）。
 * - targetOf：从 link_path / target_type+target_id 解析目标或项目 ID，用于静音匹配。
 * - shouldDesktopNotify：是否应弹系统通知；critical 严重通知不受免打扰与静音目标影响
 *   （想彻底关闭严重通知可在分类里关闭 critical）。
 */

const DEFAULT_PREFS = {
  enabled: true,
  kinds: { info: true, warning: true, critical: true },
  dndEnabled: false,
  dndStart: '22:00',
  dndEnd: '08:00',
  mutedGoals: [],
  mutedProjects: [],
  groupWindowMs: 1500,
}

function normalizeTime(value, fallback) {
  const m = /^(\d{1,2}):(\d{2})$/.exec(String(value || '').trim())
  if (!m) return fallback
  const h = Number(m[1])
  const min = Number(m[2])
  if (!Number.isInteger(h) || !Number.isInteger(min) || h > 23 || min > 59) return fallback
  return String(h).padStart(2, '0') + ':' + String(min).padStart(2, '0')
}

function toMinutes(hhmm, fallback = 0) {
  const norm = normalizeTime(hhmm, '')
  if (!norm) return fallback
  const [h, m] = norm.split(':').map(Number)
  return h * 60 + m
}

function normalizeIdList(value) {
  const arr = Array.isArray(value) ? value : []
  return Array.from(new Set(arr.map((x) => Number(x)).filter((n) => Number.isInteger(n) && n > 0)))
}

function normalizePrefs(raw) {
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
    dndStart: normalizeTime(src.dndStart, DEFAULT_PREFS.dndStart),
    dndEnd: normalizeTime(src.dndEnd, DEFAULT_PREFS.dndEnd),
    mutedGoals: normalizeIdList(src.mutedGoals),
    mutedProjects: normalizeIdList(src.mutedProjects),
    groupWindowMs: Number.isFinite(groupWindow) && groupWindow >= 0
      ? Math.min(10000, Math.round(groupWindow))
      : DEFAULT_PREFS.groupWindowMs,
  }
}

function inQuietHours(prefs, date = new Date()) {
  const p = normalizePrefs(prefs)
  if (!p.dndEnabled) return false
  const start = toMinutes(p.dndStart)
  const end = toMinutes(p.dndEnd)
  if (start === end) return false
  const now = date.getHours() * 60 + date.getMinutes()
  if (start < end) return now >= start && now < end
  // 跨午夜：22:00–08:00
  return now >= start || now < end
}

function targetOf(item) {
  const path = String(item?.link_path || item?.linkPath || item?.path || '')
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

function shouldDesktopNotify(prefs, item, now = new Date()) {
  const p = normalizePrefs(prefs)
  if (!p.enabled) return { notify: false, reason: 'disabled' }
  const sev = ['info', 'warning', 'critical'].includes(item?.severity) ? item.severity : 'info'
  if (!p.kinds[sev]) return { notify: false, reason: 'kind-disabled' }
  if (sev === 'critical') return { notify: true, reason: 'critical' }
  const { goalId, projectId } = targetOf(item)
  if (goalId && p.mutedGoals.includes(goalId)) return { notify: false, reason: 'muted-goal' }
  if (projectId && p.mutedProjects.includes(projectId)) return { notify: false, reason: 'muted-project' }
  if (inQuietHours(p, now)) return { notify: false, reason: 'dnd' }
  return { notify: true, reason: 'ok' }
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    DEFAULT_PREFS,
    normalizePrefs,
    inQuietHours,
    targetOf,
    shouldDesktopNotify,
  }
}
