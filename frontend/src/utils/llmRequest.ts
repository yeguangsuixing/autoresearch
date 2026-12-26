import type { LlmPromptSegment, LlmRequestLog } from '../api/types'

/** 复制反馈时长（毫秒），与 CodeBlock / clipboard 保持一致 */
export const LLM_COPY_FEEDBACK_MS = 1500

const SEGMENT_SOURCE_LABELS: Record<string, string> = {
  system_prompt: '系统提示词',
  system: '系统提示词',
  context: '上下文',
  tools: '工具',
  tool: '工具',
  history: '历史',
  user: '用户',
  compaction: '压缩摘要',
  summary: '压缩摘要',
}

export function statusKey(status?: string | null): string {
  const s = String(status || '')
  if (s === 'success') return 'success'
  if (s === 'error' || s === 'failed') return 'error'
  if (s === 'running' || s === 'pending') return 'running'
  return 'unknown'
}

export function statusLabel(status?: string | null): string {
  const s = String(status || '')
  if (s === 'success') return '成功'
  if (s === 'error' || s === 'failed') return '失败'
  if (s === 'running' || s === 'pending') return '请求中…'
  return s || '未知'
}

export function isRunning(req: LlmRequestLog): boolean {
  return statusKey(req?.status) === 'running'
}

export function durationText(ms: any): string {
  if (ms === null || ms === undefined || ms === '') return '—'
  const n = Number(ms)
  if (Number.isNaN(n)) return String(ms)
  return `${n} ms`
}

export function formatLlmJson(value: any): string {
  if (value === undefined) return ''
  if (value === null) return 'null'
  if (typeof value === 'string') return value
  try {
    const seen = new WeakSet<object>()
    return JSON.stringify(
      value,
      (_key, v) => {
        if (v && typeof v === 'object') {
          if (seen.has(v)) return '[循环引用]'
          seen.add(v)
        }
        return v
      },
      2,
    )
  } catch {
    try {
      return String(value)
    } catch {
      return '[无法序列化]'
    }
  }
}

export function formatLlmContent(value: any): string {
  return typeof value === 'string' ? value : formatLlmJson(value)
}

function asRecord(value: any): Record<string, any> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
}

function pickFirst(...values: any[]): any {
  for (const v of values) {
    if (v !== undefined && v !== null && v !== '') return v
  }
  return undefined
}

export interface LlmResponseParts {
  content: any
  reasoning: any
  toolCalls: any
  finishReason: any
  model: any
  raw: any
  hasRaw: boolean
}

export function responseParts(req: LlmRequestLog): LlmResponseParts {
  const body = asRecord(req?.response_body)
  const message = asRecord(body.message)
  const choice0 = Array.isArray(body.choices) ? asRecord(body.choices[0]) : {}
  const choiceMsg = asRecord(choice0.message)
  const content = pickFirst(body.content, message.content, choiceMsg.content, body.text)
  const reasoning = pickFirst(
    body.reasoning_content,
    body.reasoning,
    message.reasoning_content,
    message.reasoning,
    choiceMsg.reasoning_content,
    choiceMsg.reasoning,
  )
  const toolCalls = pickFirst(body.tool_calls, message.tool_calls, choiceMsg.tool_calls)
  const hasToolCalls = Array.isArray(toolCalls) ? toolCalls.length > 0 : !!toolCalls
  const finishReason = pickFirst(body.finish_reason, choice0.finish_reason)
  const model = pickFirst(body.model, req?.model)
  const raw = req?.response_body
  const hasRaw =
    raw !== null &&
    raw !== undefined &&
    !(typeof raw === 'object' && !Array.isArray(raw) && Object.keys(raw).length === 0) &&
    raw !== ''
  return {
    content,
    reasoning,
    toolCalls: hasToolCalls ? toolCalls : null,
    finishReason,
    model,
    raw,
    hasRaw,
  }
}

export function hasResponse(req: LlmRequestLog): boolean {
  const p = responseParts(req)
  return !!(p.content || p.reasoning || p.toolCalls || p.hasRaw)
}

export function segmentsOf(req: LlmRequestLog): LlmPromptSegment[] {
  return Array.isArray(req?.prompt_segments) ? req.prompt_segments.filter((s) => !!s) : []
}

export function segmentSource(seg: LlmPromptSegment): string {
  const raw = String(seg?.source || seg?.key || '').trim()
  if (!raw) return ''
  return SEGMENT_SOURCE_LABELS[raw] || raw
}

export function requestTitle(req: LlmRequestLog, index: number): string {
  return `第 ${req?.round_no ?? index + 1} 轮 · 第 ${req?.attempt_no ?? 1} 次请求`
}

export type LlmTextSection =
  | 'headers'
  | 'request-body'
  | 'response-content'
  | 'reasoning'
  | 'tool-calls'
  | 'response-raw'
  | 'segment'

/** 取某段内容的纯文本（请求/响应数据变化时由调用方响应式计算，用于全屏文本查看与复制） */
export function textSectionContent(
  req: LlmRequestLog,
  section: LlmTextSection,
  segmentIndex?: number,
): string {
  const parts = responseParts(req)
  switch (section) {
    case 'headers':
      return formatLlmJson(req?.request_headers || {})
    case 'request-body':
      return formatLlmJson(req?.request_body ?? null)
    case 'response-content':
      return formatLlmContent(parts.content)
    case 'reasoning':
      return formatLlmContent(parts.reasoning)
    case 'tool-calls':
      return formatLlmJson(parts.toolCalls)
    case 'response-raw':
      return formatLlmJson(parts.raw)
    case 'segment': {
      const segs = segmentsOf(req)
      const seg = segmentIndex !== undefined ? segs[segmentIndex] : undefined
      return seg ? String(seg.text ?? '') : ''
    }
    default:
      return ''
  }
}

/** 整张卡片的可读文本（卡片头一键复制） */
export function llmCardCopyText(req: LlmRequestLog, index: number): string {
  const parts = responseParts(req)
  const segs = segmentsOf(req)
  const lines: string[] = []
  lines.push(`${requestTitle(req, index)}（${statusLabel(req?.status)}）`)
  lines.push(`模型：${req?.model || '—'}`)
  if (req?.provider) lines.push(`提供方：${req.provider}`)
  lines.push(`耗时：${durationText(req?.duration_ms)}`)
  if (req?.created_at) lines.push(`时间：${req.created_at}`)
  if (req?.request_url) lines.push(`请求地址：${req.request_url}`)
  if (req?.error) lines.push(`错误：${req.error}`)
  lines.push('')
  lines.push('===== 请求头 =====')
  lines.push(formatLlmJson(req?.request_headers || {}))
  lines.push('')
  lines.push(`===== Prompt 分段（${segs.length}） =====`)
  if (!segs.length) {
    lines.push('无 Prompt 分段记录')
  } else {
    segs.forEach((seg, j) => {
      const label = seg.label || seg.key || `分段 ${j + 1}`
      const source = segmentSource(seg)
      lines.push(`--- [${j + 1}] ${label}${source ? `（${source}）` : ''}${seg.empty ? '（空）' : ''} ---`)
      if (seg.note) lines.push(`说明：${seg.note}`)
      lines.push(!seg.empty && seg.text ? String(seg.text) : '（空）')
    })
  }
  lines.push('')
  lines.push('===== 请求体 =====')
  lines.push(formatLlmJson(req?.request_body ?? null))
  lines.push('')
  lines.push('===== 响应 =====')
  if (isRunning(req)) lines.push('请求进行中，完成后自动更新…')
  if (parts.content) {
    lines.push('--- 响应内容 ---')
    lines.push(formatLlmContent(parts.content))
  }
  if (parts.reasoning) {
    lines.push('--- 思考过程 ---')
    lines.push(formatLlmContent(parts.reasoning))
  }
  if (parts.toolCalls) {
    lines.push('--- 工具调用 ---')
    lines.push(formatLlmJson(parts.toolCalls))
  }
  if (parts.finishReason || parts.model) {
    const meta: string[] = []
    if (parts.finishReason) meta.push(`finish_reason：${parts.finishReason}`)
    if (parts.model) meta.push(`model：${parts.model}`)
    lines.push(meta.join('  '))
  }
  if (parts.hasRaw) {
    lines.push('--- 响应原始 JSON ---')
    lines.push(formatLlmJson(parts.raw))
  }
  if (
    !parts.content &&
    !parts.reasoning &&
    !parts.toolCalls &&
    !parts.hasRaw &&
    !isRunning(req) &&
    !req?.error
  ) {
    lines.push('暂无响应内容')
  }
  return lines.join('\n')
}