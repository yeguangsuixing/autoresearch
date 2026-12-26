/** 复制反馈时长（毫秒） */
export const COPY_FEEDBACK_MS = 1500

const codeCopyTimers = new WeakMap<HTMLElement, number>()

function legacyCopy(text: string): boolean {
  if (typeof document === 'undefined') return false
  try {
    const el = document.createElement('textarea')
    el.value = text
    el.setAttribute('readonly', '')
    el.style.position = 'fixed'
    el.style.top = '-1000px'
    el.style.opacity = '0'
    document.body.appendChild(el)
    el.select()
    const ok = typeof document.execCommand === 'function' ? document.execCommand('copy') : false
    document.body.removeChild(el)
    return !!ok
  } catch {
    return false
  }
}

/**
 * 复制文本到剪贴板：优先 navigator.clipboard.writeText，
 * 无权限 / 不可用时回退 document.execCommand('copy')。
 */
export async function copyText(text: string): Promise<boolean> {
  const value = String(text ?? '')
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(value)
      return true
    }
  } catch {
    /* 剪贴板权限不可用：走回退方案 */
  }
  return legacyCopy(value)
}

function flashCopyButton(btn: HTMLElement, text: string, idleText: string, ms = COPY_FEEDBACK_MS) {
  const prev = codeCopyTimers.get(btn)
  if (prev !== undefined) window.clearTimeout(prev)
  btn.textContent = text
  const timer = window.setTimeout(() => {
    btn.textContent = idleText
    codeCopyTimers.delete(btn)
  }, ms)
  codeCopyTimers.set(btn, timer)
}

/**
 * 代码块复制的事件委托处理器：把 @click 绑在渲染容器（thread）上，
 * 由 data-copy-code 按钮找到所属 .md-code 容器里的 <pre>，复制其文本内容
 * （不包含顶栏语言名与按钮文案）。返回是否复制成功。
 */
export async function copyCodeFromClick(event: Event): Promise<boolean> {
  const target = event?.target as HTMLElement | null
  if (!target || typeof target.closest !== 'function') return false
  const btn = target.closest('[data-copy-code]') as HTMLElement | null
  if (!btn) return false
  if (typeof event.stopPropagation === 'function') event.stopPropagation()
  if (typeof event.preventDefault === 'function') event.preventDefault()
  const root = btn.closest('.md-code') || btn.closest('.md-mermaid')
  const pre = root ? root.querySelector('pre') : null
  const text = pre ? pre.textContent || '' : ''
  const idleText = btn.dataset.copyLabel || btn.textContent || '复制'
  btn.dataset.copyLabel = idleText
  const ok = await copyText(text)
  flashCopyButton(btn, ok ? '已复制' : '复制失败', idleText)
  return ok
}
