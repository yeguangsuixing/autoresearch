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

export function errText(e: any): string {
  if (!e) return '操作失败'
  if (typeof e === 'string') return e
  if (e instanceof Error) return e.message
  return String(e)
}
