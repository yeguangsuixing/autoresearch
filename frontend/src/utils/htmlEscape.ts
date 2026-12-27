const HTML_ESCAPE_RE = /[&<>"']/g
const HTML_ESCAPE_MAP: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}

/**
 * 手动转义 HTML（highlight.js 未知语言 / 异常回退时使用，避免 v-html 注入）。
 * 独立成极小的无依赖模块：mermaidRender 只需转义源码，不应因此把 markdown-it / highlight.js 拉进首屏主包。
 */
export function escapeHtml(text?: string | null): string {
  return String(text ?? '').replace(HTML_ESCAPE_RE, (ch) => HTML_ESCAPE_MAP[ch] || ch)
}
