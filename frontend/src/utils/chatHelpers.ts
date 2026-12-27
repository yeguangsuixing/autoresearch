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