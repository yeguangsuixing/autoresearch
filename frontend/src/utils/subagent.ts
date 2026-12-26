import type { Subagent } from '../api/types'

/** 子 Agent 状态中文标签（运行中 / 已中断 / 已完成 / 失败 / 已停止） */
export const SUBAGENT_STATUS_LABELS: Record<string, string> = {
  running: '运行中',
  interrupted: '已中断',
  done: '已完成',
  failed: '失败',
  stopped: '已停止',
}

export function subagentStatusLabel(status?: string | null, fallback = '未知'): string {
  const s = String(status ?? '').trim()
  return SUBAGENT_STATUS_LABELS[s] || s || fallback
}

/** 状态标签样式类（与 SubagentDialog 的专属样式对应） */
export function subagentStatusClass(status?: string | null): string {
  const s = String(status ?? '').trim()
  if (s === 'running') return 'subagent-status-running'
  if (s === 'interrupted') return 'subagent-status-interrupted'
  if (s === 'done') return 'subagent-status-done'
  if (s === 'failed') return 'subagent-status-failed'
  if (s === 'stopped') return 'subagent-status-stopped'
  return 'subagent-status-unknown'
}

/** 模式中文标签：wait → 等待，background → 后台 */
export function subagentModeLabel(mode?: string | null): string {
  const m = String(mode ?? '').trim()
  if (m === 'wait') return '等待'
  if (m === 'background') return '后台'
  return m
}

/** 权限中文标签：协调者授权可写 → 可写，否则 只读 */
export function subagentPermissionLabel(writable?: boolean | null): string {
  return writable === true ? '可写' : '只读'
}

/** 权限标签样式类（可写 / 只读） */
export function subagentPermissionClass(writable?: boolean | null): string {
  return writable === true ? 'subagent-perm-writable' : 'subagent-perm-readonly'
}

/** 运行中 / 已中断视为活跃（仍需轮询刷新） */
export function isSubagentActiveStatus(status?: string | null): boolean {
  const s = String(status ?? '').trim()
  return s === 'running' || s === 'interrupted'
}

export function isSubagentActive(s?: Subagent | null): boolean {
  return !!s && isSubagentActiveStatus(s.status)
}

export function clipSubagentText(text: string, max = 42): string {
  const s = String(text ?? '').trim()
  return s.length > max ? s.slice(0, max) + '…' : s
}

/** 列表展示标题：优先 title，无标题时用 objective 截断，最后兜底 #id */
export function subagentDisplayTitle(s: Subagent, max = 42): string {
  const t = String(s.title ?? '').trim()
  if (t) return t
  const o = clipSubagentText(String(s.objective ?? ''), max)
  if (o) return o
  return s.id ? `#${s.id}` : '子 Agent'
}

function sortTime(s: Subagent): number {
  const raw = String(s.updated_at || s.last_event_at || s.created_at || '').trim()
  if (!raw) return 0
  const t = Date.parse(raw.replace(' ', 'T'))
  return Number.isFinite(t) ? t : 0
}

/** 运行中/已中断优先，其次按更新时间（缺省创建时间）倒序 */
export function sortSubagents(list: Subagent[]): Subagent[] {
  return list.slice().sort((a, b) => {
    const aa = isSubagentActive(a) ? 0 : 1
    const bb = isSubagentActive(b) ? 0 : 1
    if (aa !== bb) return aa - bb
    const dt = sortTime(b) - sortTime(a)
    if (dt !== 0) return dt
    return (Number(b.id) || 0) - (Number(a.id) || 0)
  })
}
