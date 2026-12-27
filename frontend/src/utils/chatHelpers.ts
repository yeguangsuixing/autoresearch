/**
 * 对话面板（协调者 / 模型训练专家 / 草稿对话）共用的纯函数小工具。
 * 原样抽取自三个面板各自那份逐字相同的实现，语义不变。
 */

/** 本地时间戳（`YYYY-MM-DD HH:mm:ss`，与后端 created_at 格式一致） */
export function localChatTime(): string {
  const now = new Date()
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 19).replace('T', ' ')
}

/** 流式片段的渲染 key：类型 + (片段 id 或下标) + 下标 */
export function streamSegKey(seg: { type: string; id?: string | number | null }, i: number): string {
  return `${seg.type}-${seg.id || i}-${i}`
}

/** 整条消息复制的纯文本正文：仅取正文文本段，不包含推理与工具调用 */
export function messageCopyText(
  msg: { role?: string | null; segments?: any[] | null; content?: any } | null | undefined,
): string {
  if (!msg) return ''
  if (msg.role === 'assistant' && Array.isArray(msg.segments) && msg.segments.length) {
    return msg.segments
      .filter((seg) => seg && seg.type === 'text' && String(seg.text || '').trim())
      .map((seg) => String(seg.text || ''))
      .join('\n\n')
  }
  return String(msg.content || '')
}

/** 工具调用的参数 JSON 文本（优先结构化 args，否则回退已格式化的 argsText；截断到 4000 字符） */
export function toolArgsJson(t: { args?: any; argsText?: string } | null | undefined): string {
  if (!t) return ''
  if (t.args && typeof t.args === 'object' && Object.keys(t.args).length) {
    try {
      return JSON.stringify(t.args, null, 2).slice(0, 4000)
    } catch {
      return ''
    }
  }
  return String(t.argsText || '').slice(0, 4000)
}

export interface StreamDeltaSegment {
  type: string
  text?: string | null
  created_at?: string | null
}

/**
 * 流式片段按真实事件顺序追加：同类型追加文本，切换类型必须新起一段。
 * 原样抽取自协调者 / 导演 / 草稿对话三个面板各自那份逐字相同的实现，语义不变：
 * - 空增量忽略；
 * - 末尾段与本次类型相同则拼接文本，并补齐缺失的 created_at；
 * - 否则新起一段（created_at 取参数或当前本地时间）。
 */
export function appendStreamDelta<S extends StreamDeltaSegment>(
  list: S[],
  type: 'reasoning' | 'text',
  delta: string,
  createdAt?: string,
): void {
  if (!delta) return
  const last = list[list.length - 1]
  if (last && last.type === type) {
    last.text = String(last.text || '') + delta
    if (!last.created_at) last.created_at = createdAt || localChatTime()
  } else {
    list.push({ type, text: delta, created_at: createdAt || localChatTime() } as S)
  }
}