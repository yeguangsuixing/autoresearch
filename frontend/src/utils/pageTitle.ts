/**
 * 浏览器标签页标题统一格式：
 *   Orbit Auto Research Platform - XXXX
 * 当 XXXX 为空/缺省时只显示品牌名 `Orbit Auto Research Platform`。
 */
export const APP_TITLE = 'Orbit Auto Research Platform'

/** 把多个标题片段用 ` - ` 连接，自动过滤空值 */
export function joinTitleParts(...parts: Array<string | null | undefined>): string {
  return parts
    .map((p) => String(p ?? '').trim())
    .filter(Boolean)
    .join(' - ')
}

/** 生成完整标签页标题（纯函数，便于测试） */
export function formatPageTitle(segment?: string | null): string {
  const s = String(segment ?? '').trim()
  return s ? `${APP_TITLE} - ${s}` : APP_TITLE
}

/** 设置 document.title；SSR/无 document 环境下安全跳过 */
export function setPageTitle(segment?: string | null): void {
  if (typeof document === 'undefined') return
  document.title = formatPageTitle(segment)
}
