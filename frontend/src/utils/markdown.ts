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

/** 普通（非流式）消息渲染结果缓存上限：足够覆盖一屏长对话，超出按插入顺序淘汰最旧项 */
const RENDER_CACHE_MAX = 500
const renderCache = new Map<string, string>()

// 含 mermaid 围栏的输出带自增 data-mermaid-id，每次都必须重新生成（渲染器以唯一 id 去重），不做缓存
const MERMAID_FENCE_RE = /(?:^|\n)[ \t]{0,3}(?:`{3,}|~{3,})[ \t]*mermaid\b/

export function renderMarkdown(text?: string | null): string {
  const source = String(text ?? '')
  if (!source) return ''
  const hit = renderCache.get(source)
  if (hit !== undefined) return hit
  const html = md.render(source)
  if (!MERMAID_FENCE_RE.test(source)) {
    if (renderCache.size >= RENDER_CACHE_MAX) {
      const oldest = renderCache.keys().next().value
      if (oldest !== undefined) renderCache.delete(oldest)
    }
    renderCache.set(source, html)
  }
  return html
}

/** 仅测试用：清空 renderMarkdown 缓存 */
export function resetMarkdownCacheForTest(): void {
  renderCache.clear()
}

/** 不经缓存的 Markdown 渲染（流式文本的中间版本不进入缓存，避免挤掉稳定消息的缓存项） */
export function renderMarkdownUncached(text?: string | null): string {
  const source = String(text ?? '')
  if (!source) return ''
  return md.render(source)
}

/**
 * 流式 Markdown 节流渲染器（每个流式气泡 / 面板各持有一个实例）：
 * - 文本未变时直接返回上次结果（不重复渲染）；
 * - 流式期间（streaming=true）：每次更新都产出新文本（首跳和零星 delta）时立即渲染；
 *   同一窗口（intervalMs）内渲染次数超出 burst 的突发 delta 合并，在窗口尾（定时器）再输出一次最新文本，
 *   最终渲染次数与 delta 频率解耦；
 * - 非流式（streaming=false）或调用 flush() 时：立即输出最新文本的完整结果；
 * - 定时器由调用方在组件卸载时通过 dispose() 清理。
 */
export interface ThrottledMarkdownRenderer {
  /** 记录最新文本并返回当前应展示的 html */
  update(text: string, streaming: boolean): string
  /** 立即按最新文本渲染（结束流式、搜索等场景） */
  flush(): string
  /** 流式结束：清掉定时器并立即输出最终结果 */
  finishStreaming(): string
  /** 清理定时器（组件卸载时调用） */
  dispose(): void
  /** 最近一次输出的 html 是否已落后于最新文本（用于渲染结束后做一次 nextTick 同步） */
  isPending(): boolean
}

export function createThrottledMarkdownRenderer(
  options: { intervalMs?: number; burst?: number; onRender?: (html: string) => void } = {},
) {
  const rawInterval = Number(options.intervalMs)
  const intervalMs = Number.isFinite(rawInterval) && rawInterval > 0 ? rawInterval : 100
  const rawBurst = Number(options.burst)
  const burst = Number.isFinite(rawBurst) && rawBurst >= 1 ? Math.floor(rawBurst) : STREAM_MARKDOWN_BURST
  const onRender = typeof options.onRender === 'function' ? options.onRender : null
  let latest = ''
  let renderedText = ''
  let renderedHtml = ''
  let wasStreaming = false
  let timer: ReturnType<typeof setTimeout> | null = null
  let lastRenderAt = -Infinity
  /** 当前窗口内已发生的渲染次数（含尾帧），用于突发合并 */
  let rendersInWindow = 0

  function clear() {
    if (timer !== null) {
      clearTimeout(timer)
      timer = null
    }
  }

  function renderNow(): string {
    clear()
    if (renderedText !== latest || !renderedHtml) {
      renderedText = latest
      renderedHtml = renderMarkdownUncached(latest)
      onRender?.(renderedHtml)
    }
    const now = Date.now()
    if (now - lastRenderAt >= intervalMs) rendersInWindow = 0
    rendersInWindow += 1
    lastRenderAt = now
    return renderedHtml
  }

  /** 非流式 / 流结束：立即输出完整结果，并让下一轮流式从新窗口开始计数 */
  function finishNow(): string {
    const out = renderNow()
    rendersInWindow = 0
    lastRenderAt = -Infinity
    return out
  }

  function update(text: string, isStreaming?: boolean): string {
    const next = String(text ?? '')
    const streaming = !!isStreaming
    if (next === latest) {
      // 文本未变但流式结束：把仍在节流中、尚未输出的最新文本立即补渲染
      if (!streaming && wasStreaming) {
        wasStreaming = false
        return finishNow()
      }
      wasStreaming = streaming
      return renderedHtml
    }
    latest = next
    wasStreaming = streaming
    if (!streaming) return finishNow()
    const now = Date.now()
    const windowElapsed = now - lastRenderAt >= intervalMs
    if (!renderedHtml || (windowElapsed ? true : rendersInWindow < burst)) return renderNow()
    // 突发 delta：合并到窗口尾，期间不重渲染
    if (timer === null) {
      timer = setTimeout(() => {
        timer = null
        renderNow()
      }, intervalMs)
    }
    return renderedHtml
  }

  return {
    update,
    flush(): string {
      wasStreaming = false
      return finishNow()
    },
    finishStreaming(): string {
      wasStreaming = false
      return finishNow()
    },
    dispose(): void {
      clear()
    },
    isPending(): boolean {
      return renderedHtml !== '' ? renderedText !== latest : latest !== ''
    },
  } satisfies ThrottledMarkdownRenderer
}

/** 每个窗口（STREAM_MARKDOWN_INTERVAL_MS）内允许立即渲染的突发 delta 次数，超出后合并到窗口尾 */
export const STREAM_MARKDOWN_BURST = 2

/** 流式 Markdown 节流窗口（毫秒）：流式气泡的 md.render 高频合并为每窗口最多一次 */
export const STREAM_MARKDOWN_INTERVAL_MS = 100

