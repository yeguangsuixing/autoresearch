/**
 * Mermaid 流程图渲染：把 renderMarkdown 生成的 `.md-mermaid[data-mermaid-block]` 占位块
 * 异步渲染为 SVG（mermaid 按需动态加载，不进入首屏主包）。
 *
 * 使用方式：
 * - 应用启动时调用一次 `initMermaidBlocks()`：在 document 上安装事件委托（查看/收起源码）
 *   与 MutationObserver，任何通过 v-html 插入的 mermaid 块（各对话框、流式气泡、报告、约束等）
 *   都会自动渲染；
 * - MutationObserver 只把新增的 Element 轻量入队（叶子节点无子元素直接跳过），
 *   同一帧内合并到一次 requestAnimationFrame（不可用时退回 setTimeout 16ms）里按文档顺序批量扫描；
 * - 组件内也可主动调用 `renderMermaidIn(root)`。
 */
import { escapeHtml } from './htmlEscape'

const SVG_NS = 'http://www.w3.org/2000/svg'

/** 与系统主色一致的 mermaid 主题（浅色现代卡片风） */
const MERMAID_THEME_VARIABLES = {
  primaryColor: '#eef4ff',
  primaryTextColor: '#16243a',
  primaryBorderColor: '#6f93e8',
  primaryBkgColor: '#ffffff',
  secondaryColor: '#f5f8fd',
  secondaryTextColor: '#16243a',
  secondaryBorderColor: '#c9dbfa',
  tertiaryColor: '#f8fbff',
  tertiaryBorderColor: '#dfe7f1',
  lineColor: '#7a93b5',
  textColor: '#16243a',
  mainBkg: '#ffffff',
  nodeBorder: '#8fb0e6',
  clusterBkg: '#f6f9fe',
  clusterBorder: '#c9dbfa',
  edgeLabelBackground: '#ffffff',
  noteBkgColor: '#fff8e6',
  noteBorderColor: '#f0d49a',
  noteTextColor: '#6b4a00',
  actorBkg: '#f2f7ff',
  actorBorder: '#6f93e8',
  actorTextColor: '#16243a',
  signalColor: '#3d6bea',
  signalTextColor: '#16243a',
  labelBoxBkgColor: '#eef4ff',
  labelBoxBorderColor: '#6f93e8',
  labelTextColor: '#16243a',
  loopTextColor: '#16243a',
  activationBkgColor: '#e6efff',
  activationBorderColor: '#6f93e8',
  fontFamily: 'system-ui, "Noto Sans CJK SC", "PingFang SC", "Microsoft YaHei", sans-serif',
  fontSize: '13px',
}

type MermaidLike = {
  initialize: (config: Record<string, unknown>) => void
  render: (id: string, source: string) => Promise<{ svg: string; bindFunctions?: (el: Element) => void }>
}

let mermaidPromise: Promise<MermaidLike> | null = null
let renderSeq = 0
let observerInstalled = false
/** 已安装的全局 MutationObserver（销毁 / 测试重置时断开） */
let observer: MutationObserver | null = null
let mutationQueued = false
/** 待扫描节点：同一帧内的新增 Element 去重收集（Set 按插入顺序，祖先通常先入列） */
const pendingRoots = new Set<Node>()
/** 调度句柄：rAF 返回的帧 id 或 setTimeout 的 timer id（二者不会同时在用） */
let scheduledFrame: number | null = null
let scheduledTimer: ReturnType<typeof setTimeout> | null = null

/** 按需加载 mermaid 并初始化与系统统一的主题 */
export function loadMermaid(): Promise<MermaidLike> {
  if (!mermaidPromise) {
    mermaidPromise = import('mermaid').then((mod) => {
      const mermaid = ((mod as any).default || mod) as MermaidLike
      mermaid.initialize({
        startOnLoad: false,
        securityLevel: 'strict',
        theme: 'base',
        themeVariables: MERMAID_THEME_VARIABLES,
        flowchart: { useMaxWidth: true, htmlLabels: true, curve: 'basis', padding: 12 },
        sequence: { useMaxWidth: true, showSequenceNumbers: false },
        gantt: { useMaxWidth: true },
        journey: { useMaxWidth: true },
        er: { useMaxWidth: true },
        mindmap: { useMaxWidth: true },
        timeline: { useMaxWidth: true },
      })
      return mermaid
    })
  }
  return mermaidPromise
}

function errorText(err: unknown): string {
  const anyErr = err as any
  const msg = anyErr?.message || String(err || '未知错误')
  return String(msg).split('\n').filter(Boolean).slice(0, 2).join(' ').slice(0, 200)
}

function sourceOf(el: HTMLElement): string {
  const src = el.querySelector('[data-mermaid-src]')
  return (src?.textContent || '').trim()
}

function setSourceVisible(el: HTMLElement, visible: boolean): void {
  const btn = el.querySelector('[data-mermaid-toggle]') as HTMLElement | null
  el.classList.toggle('is-src-open', visible)
  if (btn) {
    btn.textContent = visible ? '收起源码' : '查看源码'
    btn.setAttribute('aria-expanded', visible ? 'true' : 'false')
  }
}

/** 渲染单个 mermaid 占位块（幂等；成功后 data-mermaid-state=done） */
export async function renderMermaidBlock(el: HTMLElement): Promise<void> {
  const state = el.getAttribute('data-mermaid-state') || ''
  if (state === 'done' || state === 'rendering') return
  const body = el.querySelector('[data-mermaid-body]') as HTMLElement | null
  if (!body) return
  const source = sourceOf(el)
  if (!source) {
    el.setAttribute('data-mermaid-state', 'error')
    body.innerHTML = `<div class="md-mermaid-error" role="alert">流程图源码为空</div>`
    return
  }
  el.setAttribute('data-mermaid-state', 'rendering')
  try {
    const mermaid = await loadMermaid()
    const id = el.getAttribute('data-mermaid-id') || `md-mermaid-${++renderSeq}`
    const { svg, bindFunctions } = await mermaid.render(id, source)
    body.innerHTML = svg
    el.setAttribute('data-mermaid-state', 'done')
    el.classList.add('is-rendered')
    try {
      bindFunctions?.(body)
    } catch {
      /* 绑定交互失败不影响图表展示 */
    }
    if (typeof window !== 'undefined' && typeof CustomEvent === 'function') {
      el.dispatchEvent(new CustomEvent('mermaid-rendered', { bubbles: true }))
    }
  } catch (err) {
    el.setAttribute('data-mermaid-state', 'error')
    el.classList.add('is-error')
    body.innerHTML = `<div class="md-mermaid-error" role="alert">流程图渲染失败：${escapeHtml(errorText(err))}</div>`
    // 渲染失败时展开源码，便于用户复制到 mermaid.live 等工具排查
    setSourceVisible(el, true)
  }
}

/** 在指定根节点内查找并渲染所有尚未处理的 mermaid 块 */
export function renderMermaidIn(root: ParentNode | null | undefined): void {
  if (!root) return
  let els: NodeListOf<HTMLElement> | HTMLElement[]
  if (typeof Element !== 'undefined' && root instanceof Element && root.matches?.('[data-mermaid-block]')) {
    els = [root as HTMLElement]
  } else {
    els = (root.querySelectorAll?.('[data-mermaid-block]') || []) as NodeListOf<HTMLElement>
  }
  for (const el of Array.from(els)) {
    const state = el.getAttribute('data-mermaid-state') || ''
    if (state === 'done' || state === 'rendering') continue
    void renderMermaidBlock(el)
  }
}

const MERMAID_SELECTOR = '[data-mermaid-block]'

/**
 * 把新增节点加入待扫描集合，并在下一帧统一处理（同一帧内只调度一次）。
 * 入队本身不做查询：matches / querySelectorAll 延迟到帧回调里执行，
 * 避免流式输出每个 delta 都在 MutationObserver 回调里同步遍历新增子树。
 */
function queueScan(root: Node): void {
  pendingRoots.add(root)
  if (mutationQueued) return
  mutationQueued = true
  // 用句柄判空而不是依赖时间：测试里 rAF 可能被替换成「立即执行」的桩函数
  const run = () => {
    scheduledFrame = null
    scheduledTimer = null
    flushPendingScans()
  }
  if (typeof requestAnimationFrame === 'function') {
    const frame = requestAnimationFrame(run)
    // rAF 同步执行（桩函数）时 run 里已置回 null，此时不能再写回句柄
    if (mutationQueued) scheduledFrame = frame
  } else {
    const timer = setTimeout(run, 16)
    if (mutationQueued) scheduledTimer = timer
  }
}

/** 帧回调：一次性处理本帧收集到的全部新增节点（已被祖先覆盖 / 已脱离文档的节点跳过） */
function flushPendingScans(): void {
  mutationQueued = false
  const roots = Array.from(pendingRoots)
  pendingRoots.clear()
  if (!roots.length) return
  // 本批次已处理（扫描过整棵子树）的根节点：后入列的后代节点直接跳过，避免重复查找
  const covered = new WeakSet<Element>()
  for (const node of roots) {
    if (node.nodeType !== 1) continue
    const el = node as Element
    if (typeof el.isConnected === 'boolean' && !el.isConnected) continue
    if (isCoveredByAncestor(el, covered)) continue
    covered.add(el)
    scanElementForMermaid(el)
  }
}

/** 节点自身或某个祖先已在本批次被扫描过 */
function isCoveredByAncestor(node: Element, covered: WeakSet<Element>): boolean {
  let cur: Element | null = node
  while (cur) {
    if (covered.has(cur)) return true
    cur = cur.parentElement
  }
  return false
}

/** 扫描一个新增元素：它本身可能是占位块，也可能是占位块的祖先 */
function scanElementForMermaid(el: Element): void {
  const blocks: Element[] = el.matches?.(MERMAID_SELECTOR)
    ? [el]
    : Array.from(el.querySelectorAll?.(MERMAID_SELECTOR) || [])
  for (const block of blocks) {
    // 已渲染 / 渲染中的块直接跳过（同一节点重复 mutation 不会重复渲染）
    const state = block.getAttribute('data-mermaid-state') || ''
    if (state === 'done' || state === 'rendering') continue
    void renderMermaidBlock(block as HTMLElement)
  }
}

function onDocumentClick(event: MouseEvent): void {
  const target = event.target as HTMLElement | null
  if (!target || typeof target.closest !== 'function') return
  const toggle = target.closest('[data-mermaid-toggle]') as HTMLElement | null
  if (!toggle) return
  const el = toggle.closest('[data-mermaid-block]') as HTMLElement | null
  if (!el) return
  event.preventDefault()
  const btn = el.querySelector('[data-mermaid-toggle]') as HTMLElement | null
  const expanded = btn?.getAttribute('aria-expanded') === 'true'
  setSourceVisible(el, !expanded)
}

function onMutations(mutations: MutationRecord[]): void {
  for (const m of mutations) {
    // 只观察了 childList：文本节点增删（流式文本更新）不需要扫描，只收集新增 Element
    if (m.type !== 'childList') continue
    const added = m.addedNodes
    for (let i = 0; i < added.length; i++) {
      const node = added[i]
      if (node.nodeType !== 1) continue
      const el = node as Element
      // 轻量预筛（O(1)）：既不是占位块、又没有子元素的叶子节点不可能包含 mermaid，无需入队
      if (!el.matches?.(MERMAID_SELECTOR) && !el.firstElementChild) continue
      queueScan(el)
    }
  }
}

/** 安装全局 mermaid 观察者与源码面板开关（应用启动时调用一次） */
export function initMermaidBlocks(): void {
  if (observerInstalled) return
  if (typeof document === 'undefined' || !document.body) return
  observerInstalled = true
  document.addEventListener('click', onDocumentClick)
  if (typeof MutationObserver !== 'undefined') {
    try {
      observer = new MutationObserver(onMutations)
      observer.observe(document.body, { childList: true, subtree: true })
    } catch {
      observer = null
      /* 观察器不可用时退化为仅对已有节点渲染 */
    }
  }
  renderMermaidIn(document)
}

/** 断开全局观察者 / 取消尚未执行的帧扫描（仅用于测试清理或显式销毁） */
export function resetMermaidBlocksForTest(): void {
  mermaidPromise = null
  renderSeq = 0
  observerInstalled = false
  mutationQueued = false
  pendingRoots.clear()
  if (observer) {
    try {
      observer.disconnect()
    } catch {
      /* 忽略断开失败 */
    }
    observer = null
  }
  if (scheduledFrame !== null && typeof cancelAnimationFrame === 'function') {
    try {
      cancelAnimationFrame(scheduledFrame)
    } catch {
      /* 忽略取消失败 */
    }
  }
  if (scheduledTimer !== null) clearTimeout(scheduledTimer)
  scheduledFrame = null
  scheduledTimer = null
  if (typeof document !== 'undefined') document.removeEventListener('click', onDocumentClick)
  void SVG_NS
}
