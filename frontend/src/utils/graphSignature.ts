import type { GraphData } from '../api/types'

/** 稳定序列化：对象键按字典序排列，保证同一数据无论字段顺序都得到同一字符串 */
function stableStringify(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value) ?? 'null'
  if (Array.isArray(value)) return '[' + value.map(stableStringify).join(',') + ']'
  const obj = value as Record<string, unknown>
  const keys = Object.keys(obj)
    .filter((k) => obj[k] !== undefined)
    .sort()
  return '{' + keys.map((k) => JSON.stringify(k) + ':' + stableStringify(obj[k])).join(',') + '}'
}

/**
 * 图谱数据的内容签名：用于判断轮询/事件刷新得到的图谱是否与当前一致。
 * 把后端 `GET /goals/{gid}/graph` 返回的整个对象纳入签名（计数 / nodes / edges / 附加展示字段），
 * 任何字段变化都会触发更新；仅键序或 undefined 字段差异不算变化。
 */
export function graphDataSignature(data: GraphData | null | undefined): string {
  if (!data) return ''
  return stableStringify(data)
}
