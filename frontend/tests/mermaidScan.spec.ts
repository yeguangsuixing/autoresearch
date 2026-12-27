import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const renderMock = vi.fn()
const initializeMock = vi.fn()

vi.mock('mermaid', () => ({
  default: {
    initialize: (...args: any[]) => initializeMock(...args),
    render: (...args: any[]) => renderMock(...args),
  },
}))

import { renderMarkdown } from '../src/utils/markdown'
import { initMermaidBlocks, renderMermaidIn, resetMermaidBlocksForTest } from '../src/utils/mermaidRender'

const SVG = '<svg data-testid="mermaid-svg" viewBox="0 0 100 40"><g></g></svg>'

/** 让 MutationObserver 回调与 rAF 回调（jsdom 里约 16ms 一帧）都跑完 */
async function settle(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 40))
  await flushPromises()
}

function mermaidHtml(src = 'graph TD\nA-->B'): string {
  return renderMarkdown('```mermaid\n' + src + '\n```')
}

beforeEach(() => {
  document.body.innerHTML = ''
  renderMock.mockReset()
  initializeMock.mockReset()
  renderMock.mockResolvedValue({ svg: SVG })
  resetMermaidBlocksForTest()
})

afterEach(() => {
  vi.restoreAllMocks()
  resetMermaidBlocksForTest()
})

describe('mermaid 全局观察者：新增节点批量扫描节流', () => {
  it('一次性插入 200 个不含 mermaid 的节点：不触发任何扫描/渲染', async () => {
    initMermaidBlocks()
    const qsaSpy = vi.spyOn(Element.prototype, 'querySelectorAll')
    const frag = document.createDocumentFragment()
    for (let i = 0; i < 200; i++) {
      const div = document.createElement('div')
      div.className = 'stream-delta'
      div.textContent = `delta ${i}`
      frag.appendChild(div)
    }
    document.body.appendChild(frag)
    await settle()

    // 不含 mermaid 的新增节点（叶子元素）在入队阶段就被过滤掉，不产生任何子树查询
    const mermaidQueries = qsaSpy.mock.calls.filter((args) => String(args[0]).includes('data-mermaid-block'))
    expect(mermaidQueries).toHaveLength(0)
    expect(renderMock).not.toHaveBeenCalled()
  })

  it('一次性插入 200 个无 mermaid 的容器节点（每个容器含子元素）：只做有限次扫描，不渲染', async () => {
    initMermaidBlocks()
    const qsaSpy = vi.spyOn(Element.prototype, 'querySelectorAll')
    const holder = document.createElement('div')
    for (let i = 0; i < 200; i++) {
      const item = document.createElement('div')
      item.className = 'item'
      item.appendChild(document.createElement('span')).textContent = `item ${i}`
      holder.appendChild(item)
    }
    document.body.appendChild(holder)
    await settle()

    const mermaidQueries = qsaSpy.mock.calls.filter((args) => String(args[0]).includes('data-mermaid-block'))
    // 只扫描了 holder 根节点一次（子项已被祖先覆盖，不会逐项再查）
    expect(mermaidQueries.length).toBe(1)
    expect(renderMock).not.toHaveBeenCalled()
  })

  it('插入包含 mermaid 占位块的容器：帧回调里渲染一次', async () => {
    initMermaidBlocks()
    const holder = document.createElement('div')
    holder.innerHTML = mermaidHtml('graph LR\nX-->Y')
    document.body.appendChild(holder)
    await settle()

    expect(renderMock).toHaveBeenCalledTimes(1)
    expect(renderMock.mock.calls[0][1]).toContain('graph LR')
    const block = holder.querySelector('[data-mermaid-block]') as HTMLElement
    expect(block.getAttribute('data-mermaid-state')).toBe('done')
    expect(block.querySelector('[data-mermaid-body] svg')).not.toBeNull()
  })

  it('插入的节点本身就是 mermaid 占位块：能被识别并渲染', async () => {
    initMermaidBlocks()
    const wrap = document.createElement('div')
    wrap.innerHTML = mermaidHtml('graph TD\nP-->Q')
    const block = wrap.firstElementChild as HTMLElement
    expect(block.matches('[data-mermaid-block]')).toBe(true)
    document.body.appendChild(block)
    await settle()

    expect(renderMock).toHaveBeenCalledTimes(1)
    expect(block.getAttribute('data-mermaid-state')).toBe('done')
  })

  it('同一节点重复 mutation（追加到别处/重复插入）不重复渲染', async () => {
    initMermaidBlocks()
    const holder = document.createElement('div')
    holder.innerHTML = mermaidHtml('graph TD\nR-->S')
    document.body.appendChild(holder)
    await settle()
    expect(renderMock).toHaveBeenCalledTimes(1)

    const block = holder.querySelector('[data-mermaid-block]') as HTMLElement
    // 再次移动 / 重复插入同一个已渲染的块
    document.body.appendChild(holder)
    const other = document.createElement('div')
    document.body.appendChild(other)
    other.appendChild(block)
    await settle()
    expect(renderMock).toHaveBeenCalledTimes(1)
    expect(block.getAttribute('data-mermaid-state')).toBe('done')
  })

  it('同一帧内祖先与后代同时被插入（父节点先入队）：同一占位块只渲染一次', async () => {
    initMermaidBlocks()
    const outer = document.createElement('div')
    outer.innerHTML = `<div class="inner">${mermaidHtml('graph TD\nU-->V')}</div>`
    document.body.appendChild(outer)
    // 同一轮里再把内部节点移到外层之外（也会触发 mutation）
    const inner = outer.querySelector('.inner') as HTMLElement
    document.body.appendChild(inner)
    await settle()

    expect(renderMock).toHaveBeenCalledTimes(1)
    const block = inner.querySelector('[data-mermaid-block]') as HTMLElement
    expect(block.getAttribute('data-mermaid-state')).toBe('done')
  })

  it('文本节点增删（流式 delta）不触发扫描，也不调度额外渲染', async () => {
    initMermaidBlocks()
    const span = document.createElement('span')
    document.body.appendChild(span)
    await settle()
    const qsaSpy = vi.spyOn(Element.prototype, 'querySelectorAll')
    for (let i = 0; i < 50; i++) {
      span.appendChild(document.createTextNode('x'))
    }
    await settle()
    const mermaidQueries = qsaSpy.mock.calls.filter((args) => String(args[0]).includes('data-mermaid-block'))
    expect(mermaidQueries).toHaveLength(0)
    expect(renderMock).not.toHaveBeenCalled()
  })

  it('一帧内多次 mutation 合并到单次 requestAnimationFrame 调度', async () => {
    const callbacks: FrameRequestCallback[] = []
    const rafSpy = vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb: FrameRequestCallback) => {
      callbacks.push(cb)
      return callbacks.length
    })
    initMermaidBlocks()
    rafSpy.mockClear()

    const p = document.createElement('div')
    document.body.appendChild(p)
    for (let i = 0; i < 20; i++) {
      const item = document.createElement('div')
      item.innerHTML = mermaidHtml(`graph TD\nA${i}-->B${i}`)
      document.body.appendChild(item)
    }
    // 等待 MutationObserver 微任务回调把新增节点入队（此时尚未到 rAF）
    await Promise.resolve()
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(rafSpy.mock.calls.length).toBe(1)
    expect(renderMock).not.toHaveBeenCalled()

    // 手动冲刷唯一的帧回调：本轮 20 个块一次性全部渲染
    expect(callbacks).toHaveLength(1)
    callbacks.shift()!(performance.now())
    await flushPromises()
    expect(renderMock).toHaveBeenCalledTimes(20)

    // 之后不再有同一批次的重复渲染
    await settle()
    expect(renderMock).toHaveBeenCalledTimes(20)
  })

  it('requestAnimationFrame 不可用时退回 setTimeout(16ms) 调度', async () => {
    const originalRaf = (window as any).requestAnimationFrame
    ;(window as any).requestAnimationFrame = undefined
    try {
      vi.useFakeTimers()
      initMermaidBlocks()
      const holder = document.createElement('div')
      holder.innerHTML = mermaidHtml('graph TD\nW-->Z')
      document.body.appendChild(holder)
      // MutationObserver 回调在微任务里；冲刷微任务让节点入队并 setTimeout
      await Promise.resolve()
      await vi.advanceTimersByTimeAsync(0)
      await vi.advanceTimersByTimeAsync(15)
      expect(renderMock).not.toHaveBeenCalled()
      await vi.advanceTimersByTimeAsync(1)
      await vi.runOnlyPendingTimersAsync()
      expect(renderMock).toHaveBeenCalledTimes(1)
      expect(holder.querySelector('[data-mermaid-block]')?.getAttribute('data-mermaid-state')).toBe('done')
    } finally {
      vi.useRealTimers()
      window.requestAnimationFrame = originalRaf
    }
  })

  it('重置 / 销毁时断开观察者：之后插入的 mermaid 块不再被自动渲染', async () => {
    initMermaidBlocks()
    const first = document.createElement('div')
    first.innerHTML = mermaidHtml('graph TD\nI-->J')
    document.body.appendChild(first)
    await settle()
    expect(renderMock).toHaveBeenCalledTimes(1)

    resetMermaidBlocksForTest()
    renderMock.mockClear()
    const second = document.createElement('div')
    second.innerHTML = mermaidHtml('graph TD\nK-->L')
    document.body.appendChild(second)
    await settle()
    expect(renderMock).not.toHaveBeenCalled()

    // 重新安装后恢复自动渲染
    initMermaidBlocks()
    await settle()
    expect(renderMock).toHaveBeenCalledTimes(1)
    expect(second.querySelector('[data-mermaid-block]')?.getAttribute('data-mermaid-state')).toBe('done')
  })

  it('renderMermaidIn 主动扫描不受影响', async () => {
    const root = document.createElement('div')
    root.innerHTML = mermaidHtml('graph TD\nM-->N')
    document.body.appendChild(root)
    renderMermaidIn(root)
    await flushPromises()
    expect(renderMock).toHaveBeenCalledTimes(1)
    expect(root.querySelector('[data-mermaid-block]')?.getAttribute('data-mermaid-state')).toBe('done')
  })
})
