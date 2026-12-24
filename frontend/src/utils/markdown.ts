import MarkdownIt from 'markdown-it'

// html:false：Markdown 中的原始 HTML 不执行，避免 XSS；链接自动识别，单换行视为换行
const md = new MarkdownIt({ html: false, linkify: true, breaks: true })

export function renderMarkdown(text?: string | null): string {
  return md.render(String(text ?? ''))
}
