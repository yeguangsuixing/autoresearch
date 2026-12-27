/**
 * 流式/普通 Markdown 渲染的组合式辅助（对话气泡用）：
 * - `mdHtml(seg, text, streaming)` 按「文本段对象」复用节流渲染器：
 *   - 文本未变时直接返回上次 html（不因其它状态变化重复 md.render）；
 *   - 流式期间（streaming=true）：窗口内前 STREAM_MARKDOWN_BURST 次更新立即渲染，之后的突发 delta
 *     按 STREAM_MARKDOWN_INTERVAL_MS 合并到窗口尾再输出一次最新文本；
 *   - 非流式（streaming=false，例如流结束后同一片段回落为普通文本）立即输出完整结果；
 *   - 渲染结果通过内部 ref 触发重渲染（尾帧定时器回调里更新），避免依赖模板里的响应式追踪；
 * - `dropStreamMarkdown(seg)`：流结束/清空时清理定时器并移除缓存；
 * - 组件卸载时（作用域销毁）清理全部定时器；跟踪片段数有上限（MAX_TRACKED_STREAM_SEGMENTS）。
 */
import { getCurrentScope, onScopeDispose, ref, type Ref } from 'vue'
import {
  STREAM_MARKDOWN_INTERVAL_MS,
  createThrottledMarkdownRenderer,
  renderMarkdown,
  type ThrottledMarkdownRenderer,
} from './markdown'

interface ThrottledMarkdownCell {
  html: Ref<string>
  renderer: ThrottledMarkdownRenderer
}

/** 每个组件实例最多跟踪的流式片段数：超出后淘汰最早的片段，避免长时间会话里 Map 无限增长 */
export const MAX_TRACKED_STREAM_SEGMENTS = 200

export function useStreamMarkdown() {
  const cells = new Map<object, ThrottledMarkdownCell>()

  function evictOldest(): void {
    const oldestKey = cells.keys().next().value
    if (oldestKey === undefined) return
    const oldest = cells.get(oldestKey)
    oldest?.renderer.dispose()
    cells.delete(oldestKey)
  }

  function ensureCell(seg: object): ThrottledMarkdownCell {
    let cell = cells.get(seg)
    if (!cell) {
      if (cells.size >= MAX_TRACKED_STREAM_SEGMENTS) evictOldest()
      const html = ref('')
      const renderer = createThrottledMarkdownRenderer({
        intervalMs: STREAM_MARKDOWN_INTERVAL_MS,
        onRender: (next) => {
          html.value = next
        },
      })
      cell = { html, renderer }
      cells.set(seg, cell)
    }
    return cell
  }

  function mdHtml(seg: object | null | undefined, text: string | null | undefined, streaming = false): string {
    if (!seg) return renderMarkdown(text)
    const cell = ensureCell(seg)
    cell.renderer.update(String(text ?? ''), streaming)
    // 读取内部 ref：让当前渲染函数订阅它，尾帧定时器更新后能触发重渲染
    return cell.html.value
  }

  /** 丢弃一条流式片段（流结束/清空时调用：清掉定时器并移除缓存） */
  function dropStreamMarkdown(seg: object | null | undefined): void {
    if (!seg) return
    const cell = cells.get(seg)
    if (!cell) return
    cell.renderer.dispose()
    cells.delete(seg)
  }

  if (getCurrentScope()) {
    onScopeDispose(() => {
      for (const cell of cells.values()) cell.renderer.dispose()
      cells.clear()
    })
  }

  return { mdHtml, dropStreamMarkdown }
}
