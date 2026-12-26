import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js/lib/common'

const HTML_ESCAPE_RE = /[&<>"']/g
const HTML_ESCAPE_MAP: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}

/** 手动转义 HTML（highlight.js 未知语言 / 异常回退时使用，避免 v-html 注入） */
export function escapeHtml(text?: string | null): string {
  return String(text ?? '').replace(HTML_ESCAPE_RE, (ch) => HTML_ESCAPE_MAP[ch] || ch)
}

/** 取围栏代码块 info 中的首个语言标识（去掉附加参数并小写归一化） */
export function normalizeCodeLang(info?: string | null): string {
  const raw = String(info ?? '').trim().split(/\s+/)[0] || ''
  return raw.toLowerCase()
}

/** 语法高亮：已知语言交给 highlight.js（输出已转义），未知语言回退纯转义文本 */
export function highlightCode(code: string, lang?: string | null): string {
  const source = String(code ?? '')
  const normalized = normalizeCodeLang(lang)
  if (normalized && hljs.getLanguage(normalized)) {
    try {
      return hljs.highlight(source, { language: normalized, ignoreIllegals: true }).value
    } catch {
      return escapeHtml(source)
    }
  }
  return escapeHtml(source)
}

/** 渲染带顶栏（语言名 + 复制按钮）的代码块容器；复制按钮由事件委托统一处理 */
export function renderCodeBlock(code: string, lang?: string | null): string {
  const normalized = normalizeCodeLang(lang)
  const label = normalized || 'text'
  const langClass = normalized ? ` class="hljs language-${escapeHtml(normalized)}"` : ' class="hljs"'
  const body = highlightCode(code, normalized)
  return (
    '<div class="md-code">' +
    '<div class="md-code-head">' +
    `<span class="md-code-lang">${escapeHtml(label)}</span>` +
    '<button type="button" class="md-code-copy" data-copy-code>复制</button>' +
    '</div>' +
    `<pre class="md-code-pre"><code${langClass}>${body}</code></pre>` +
    '</div>'
  )
}

// html:false：Markdown 中的原始 HTML 不执行，避免 XSS；链接自动识别，单换行视为换行
const md = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: true,
  highlight(code, lang) {
    return highlightCode(code, lang)
  },
})

let mermaidSeq = 0

/** mermaid 流程图占位块：异步渲染器（mermaidRender.ts）扫描 `.md-mermaid[data-mermaid-block]` 后替换为 SVG */
export function renderMermaidBlock(code: string): string {
  const id = `md-mermaid-${++mermaidSeq}`
  const source = String(code ?? '').trim()
  return (
    `<div class="md-mermaid" data-mermaid-block data-mermaid-id="${id}" data-mermaid-state="pending">` +
    '<div class="md-mermaid-head">' +
    '<span class="md-mermaid-title"><span class="md-mermaid-dot" aria-hidden="true"></span>Mermaid 流程图</span>' +
    '<span class="md-mermaid-actions">' +
    '<button type="button" class="md-mermaid-btn" data-mermaid-toggle aria-expanded="false">查看源码</button>' +
    '<button type="button" class="md-mermaid-btn" data-copy-code>复制</button>' +
    '</span>' +
    '</div>' +
    '<div class="md-mermaid-body" data-mermaid-body>' +
    '<div class="md-mermaid-loading">正在渲染流程图…</div>' +
    '</div>' +
    `<pre class="md-mermaid-src" data-mermaid-src>${escapeHtml(source)}</pre>` +
    '</div>'
  )
}

// 仅覆写围栏代码块（```lang）：没有代码块的文本输出与 markdown-it 默认完全一致
md.renderer.rules.fence = (tokens, idx) => {
  const token = tokens[idx]
  const info = token.info ? md.utils.unescapeAll(token.info).trim() : ''
  if (normalizeCodeLang(info) === 'mermaid') return renderMermaidBlock(token.content)
  return renderCodeBlock(token.content, info)
}

export function renderMarkdown(text?: string | null): string {
  return md.render(String(text ?? ''))
}
