/**
 * SSE 断线重连退避：1s → 2s → 4s → 8s → 16s → 30s（封顶），连接恢复后重置。
 */
export function nextReconnectDelay(attempt: number, baseMs = 1000, maxMs = 30000): number {
  const n = Math.max(0, Math.floor(Number(attempt) || 0))
  const raw = baseMs * Math.pow(2, Math.min(n, 5))
  return Math.min(maxMs, Math.max(baseMs, raw))
}
