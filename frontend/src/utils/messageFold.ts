/** 长消息折叠阈值：渲染后纯文本超过 1200 字，或气泡高度超过 600px */
export const LONG_MESSAGE_CHARS = 1200
export const LONG_MESSAGE_HEIGHT = 600

const ENTITY_MAP: Record<string, string> = {
  '&nbsp;': ' ',
  '&lt;': '<',
  '&gt;': '>',
  '&quot;': '"',
  '&#39;': "'",
  '&amp;': '&',
}

/** 粗略取渲染后 HTML 的纯文本（用于长度判定，不依赖 DOM 布局） */
export function htmlToPlainText(html?: string | null): string {
  return String(html ?? '')
    .replace(/<[^>]*>/g, ' ')
    .replace(/&(nbsp|lt|gt|quot|#39|amp);/g, (entity) => ENTITY_MAP[entity] || entity)
    .replace(/\s+/g, ' ')
    .trim()
}

/** 按渲染后文本长度判断是否属于需要折叠的长消息 */
export function isLongMessageHtml(html?: string | null): boolean {
  return htmlToPlainText(html).length > LONG_MESSAGE_CHARS
}
