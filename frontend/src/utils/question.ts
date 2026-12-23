/**
 * Question Tool 解析工具：兼容新旧 ask_user 参数格式，以及工具消息 ui 中的提问数据。
 *
 * - 新格式：{ purpose, questions: [{ question, options: [{ label, description }] }] }
 * - 旧格式：{ purpose, question, options: [{ label, description }] }
 * - arguments 为 JSON 字符串或已解析对象；非法 JSON 返回空结果。
 */

export interface AskOption {
  label: string
  description: string
}

export interface AskQuestion {
  question: string
  options: AskOption[]
}

export interface AskPayload {
  purpose: string
  questions: AskQuestion[]
}

function asObject(raw: unknown): Record<string, any> | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  return raw as Record<string, any>
}

export function normalizeAskOptions(raw: unknown): AskOption[] {
  if (!Array.isArray(raw)) return []
  const out: AskOption[] = []
  for (const item of raw) {
    if (typeof item === 'string') {
      const label = item.trim()
      if (label) out.push({ label, description: '' })
      continue
    }
    const obj = asObject(item)
    if (!obj) continue
    const label = String(obj.label ?? obj.text ?? obj.value ?? '').trim()
    if (!label) continue
    out.push({ label, description: String(obj.description ?? obj.desc ?? '').trim() })
  }
  return out
}

function normalizeQuestionItem(item: unknown): AskQuestion | null {
  if (typeof item === 'string') {
    const question = item.trim()
    return question ? { question, options: [] } : null
  }
  const obj = asObject(item)
  if (!obj) return null
  const question = String(obj.question ?? obj.text ?? '').trim()
  if (!question) return null
  return { question, options: normalizeAskOptions(obj.options) }
}

/** 解析 ask_user 的 questions：支持 questions 数组（新格式）、单个 question/options（旧格式）与 JSON 字符串 */
export function parseAskQuestions(raw: unknown): AskQuestion[] {
  let data: unknown = raw
  if (typeof data === 'string') {
    const text = data.trim()
    if (!text) return []
    try {
      data = JSON.parse(text)
    } catch {
      return []
    }
  }
  if (Array.isArray(data)) {
    return data.map(normalizeQuestionItem).filter((x): x is AskQuestion => !!x)
  }
  const obj = asObject(data)
  if (!obj) return []
  let list: unknown[] = Array.isArray(obj.questions) ? obj.questions : []
  if (!list.length && (obj.question || obj.text)) {
    list = [{ question: obj.question ?? obj.text, options: obj.options }]
  }
  return list.map(normalizeQuestionItem).filter((x): x is AskQuestion => !!x)
}

/** 解析 purpose + questions（用于 assistant tool_call arguments 或 tool 消息 ui） */
export function parseAskPayload(raw: unknown): AskPayload {
  let data: unknown = raw
  if (typeof data === 'string') {
    const text = data.trim()
    if (!text) return { purpose: '', questions: [] }
    try {
      data = JSON.parse(text)
    } catch {
      return { purpose: '', questions: [] }
    }
  }
  const obj = asObject(data)
  const purpose = String(obj?.purpose ?? obj?.description ?? '').trim()
  return { purpose, questions: parseAskQuestions(data) }
}
