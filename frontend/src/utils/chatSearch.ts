/**
 * 对话内搜索的纯函数工具：从消息中提取可搜索文本、生成命中片段、拆分高亮片段。
 * 所有函数对缺字段/异常结构容错，不抛错，不拼 HTML 字符串。
 */

export interface ChatSearchMatch {
  /** 消息在消息数组中的下标 */
  index: number
  /** 命中词附近约 60 字上下文（空白折叠） */
  snippet: string
  /** 命中的字段类别（content/reasoning/segments/tools/developer 等） */
  fields: string[]
}

export interface HighlightPart {
  text: string
  hit: boolean
}

interface TextField {
  name: string
  text: string
}

const SNIPPET_BEFORE = 24
const SNIPPET_AFTER = 36
const MAX_FIELD_CHARS = 8000

/** 把任意值转成受限长度的字符串；对象经 JSON 序列化，循环引用/异常安全降级 */
function valueText(value: unknown, max = 2000): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value.slice(0, max)
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (typeof value !== 'object') return ''
  try {
    const seen = new WeakSet<object>()
    const s = JSON.stringify(value, (_key, v) => {
      if (v && typeof v === 'object') {
        if (seen.has(v)) return '[循环引用]'
        seen.add(v)
      }
      return v
    })
    return typeof s === 'string' ? s.slice(0, max) : ''
  } catch {
    return ''
  }
}

function pushField(out: TextField[], name: string, value: unknown, max = MAX_FIELD_CHARS) {
  const text = valueText(value, max)
  if (!text || !text.trim()) return
  out.push({ name, text })
}

function collectToolFields(out: TextField[], tool: unknown, prefix: string) {
  if (!tool || typeof tool !== 'object') {
    if (typeof tool === 'string') pushField(out, prefix, tool)
    return
  }
  const t = tool as Record<string, any>
  pushField(out, prefix, t.name)
  pushField(out, prefix, t.label)
  pushField(out, prefix, t.purpose)
  pushField(out, prefix, t.summary)
  pushField(out, prefix, t.argsText)
  pushField(out, prefix, t.output)
  if (t.args !== undefined) pushField(out, prefix, t.args, 2000)
  if (t.arguments !== undefined) pushField(out, prefix, t.arguments, 2000)
  if (Array.isArray(t.questions)) pushField(out, prefix, t.questions, 2000)
}

function collectSegmentFields(out: TextField[], segments: unknown) {
  if (!Array.isArray(segments)) {
    if (segments && typeof segments === 'object') collectSegmentFields(out, [segments])
    return
  }
  for (const seg of segments) {
    if (typeof seg === 'string') {
      pushField(out, 'segments', seg)
      continue
    }
    if (!seg || typeof seg !== 'object') continue
    const s = seg as Record<string, any>
    if (s.type === 'tool' || s.name || s.purpose || s.summary || s.output) {
      collectToolFields(out, s, 'tools')
      continue
    }
    pushField(out, 'segments', s.text)
    pushField(out, 'segments', s.reasoning)
    pushField(out, 'segments', s.content)
    pushField(out, 'segments', s.label)
    pushField(out, 'segments', s.summary)
  }
}

function collectToolList(out: TextField[], tools: unknown) {
  if (!Array.isArray(tools)) {
    if (tools && typeof tools === 'object') collectToolFields(out, tools, 'tools')
    return
  }
  for (const tool of tools) collectToolFields(out, tool, 'tools')
}

/** 按字段拆出一条消息的可搜索文本（通用结构容错：字符串/对象/缺失字段） */
function messageFields(msg: unknown): TextField[] {
  const out: TextField[] = []
  if (msg === null || msg === undefined) return out
  if (typeof msg === 'string') {
    pushField(out, 'content', msg)
    return out
  }
  if (typeof msg !== 'object') return out
  const m = msg as Record<string, any>
  pushField(out, 'content', m.content)
  // 兼容部分平台/开发者消息只用 text 字段存放正文
  pushField(out, 'content', m.text)
  pushField(out, 'reasoning', m.reasoning)
  pushField(out, 'reasoning', m.thinking)
  collectSegmentFields(out, m.segments)
  collectToolList(out, m.tools)
  pushField(out, 'developer', m.developer)
  pushField(out, 'developer', m.developer_message)
  pushField(out, 'developer', m.platform_message)
  pushField(out, 'title', m.title)
  return out
}

/** 从单条消息中拼出可搜索文本（消息 content、reasoning、segments 文本、工具卡片字段等） */
export function messageSearchText(msg: unknown): string {
  return messageFields(msg)
    .map((f) => f.text)
    .join('\n')
}

/** 生成命中词附近约 60 字的上下文片段（空白折叠，必要时加省略号） */
export function buildSnippet(text: string, matchPos: number, matchLen: number): string {
  const src = String(text ?? '')
  if (!src) return ''
  const len = src.length
  const start = Math.max(0, Math.max(0, matchPos) - SNIPPET_BEFORE)
  const end = Math.min(len, Math.max(0, matchPos) + Math.max(0, matchLen) + SNIPPET_AFTER)
  const slice = src.slice(start, end).replace(/\s+/g, ' ').trim()
  const prefix = start > 0 ? '…' : ''
  const suffix = end < len ? '…' : ''
  return prefix + slice + suffix
}

/**
 * 在消息列表中搜索：大小写不敏感，忽略纯空白查询；按消息下标升序返回最多 limit 条。
 * 每条消息最多返回一条匹配（首个命中字段决定 snippet）。
 */
export function searchMessages(messages: unknown, query: unknown, limit = 100): ChatSearchMatch[] {
  const q = String(query ?? '').trim().toLowerCase()
  if (!q || !Array.isArray(messages)) return []
  const max = Number.isFinite(limit) && limit > 0 ? Math.floor(limit) : 100
  const out: ChatSearchMatch[] = []
  for (let i = 0; i < messages.length && out.length < max; i++) {
    const fields = messageFields(messages[i])
    if (!fields.length) continue
    const matched: string[] = []
    let snippet = ''
    for (const f of fields) {
      const pos = f.text.toLowerCase().indexOf(q)
      if (pos < 0) continue
      if (!matched.includes(f.name)) matched.push(f.name)
      if (!snippet) snippet = buildSnippet(f.text, pos, q.length)
    }
    if (!matched.length) continue
    out.push({ index: i, snippet, fields: matched })
  }
  return out
}

/**
 * 把文本按不区分大小写的命中拆为 [{ text, hit }]，供模板安全渲染 <mark>（不拼 HTML）。
 * 空查询或空文本返回单段未命中结果；特殊字符按字面量匹配，不当作正则。
 */
export function splitHighlight(text: unknown, query: unknown): HighlightPart[] {
  const src = String(text ?? '')
  const raw = String(query ?? '').trim()
  if (!src) return []
  if (!raw) return [{ text: src, hit: false }]
  const lowerSrc = src.toLowerCase()
  const lowerQ = raw.toLowerCase()
  // 极少数 unicode 字符小写后长度变化：退回大小写敏感匹配，避免下标错位
  const useLower = lowerSrc.length === src.length && lowerQ.length === raw.length
  const haystack = useLower ? lowerSrc : src
  const needle = useLower ? lowerQ : raw
  if (!needle) return [{ text: src, hit: false }]
  const parts: HighlightPart[] = []
  let pos = 0
  let idx = haystack.indexOf(needle, pos)
  while (idx >= 0) {
    if (idx > pos) parts.push({ text: src.slice(pos, idx), hit: false })
    parts.push({ text: src.slice(idx, idx + needle.length), hit: true })
    pos = idx + needle.length
    idx = haystack.indexOf(needle, pos)
  }
  if (pos < src.length) parts.push({ text: src.slice(pos), hit: false })
  return parts.length ? parts : [{ text: src, hit: false }]
}
