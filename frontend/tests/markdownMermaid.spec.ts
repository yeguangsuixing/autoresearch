import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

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
import MessageBubble from '../src/components/MessageBubble.vue'

const MERMAID_SRC = 'graph TD\n  A[收集数据] --> B[训练模型]\n  B --> C{达标?}\n  C -->|是| D[上线]\n  C -->|否| E[调参]'

beforeEach(() => {
  document.body.innerHTML = ''
  renderMock.mockReset()
  initializeMock.mockReset()
  renderMock.mockResolvedValue({ svg: '<svg data-testid="mermaid-svg" viewBox="0 0 100 40"><g></g></svg>' })
  resetMermaidBlocksForTest()
})

describe('Markdown 渲染 mermaid 流程图', () => {
  it('mermaid 围栏输出占位块（含源码与切换按钮），不走 hljs 代码块', () => {
    const html = renderMarkdown('```mermaid\n' + MERMAID_SRC + '\n```')
    expect(html).toContain('class="md-mermaid"')
    expect(html).toContain('data-mermaid-block')
    expect(html).toContain('data-mermaid-state="pending"')
    expect(html).toContain('data-mermaid-toggle')
    expect(html).toContain('Mermaid 流程图')
    expect(html).toContain('class="md-mermaid-src" data-mermaid-src')
    expect(html).toContain('graph TD')
    expect(html).not.toContain('md-code')
    expect(html).not.toContain('hljs')
  })

  it('mermaid 源码中的 HTML 被转义（XSS 防护）', () => {
    const html = renderMarkdown('```mermaid\ngraph TD\n  A["<script>alert(1)</script>"] --> B\n```')
    expect(html).not.toContain('<script>')
    expect(html).toContain('&lt;script&gt;')
  })

  it('普通代码块仍走原有 md-code 渲染', () => {
    const html = renderMarkdown('```python\nx = 1\n```')
    expect(html).toContain('md-code')
    expect(html).not.toContain('md-mermaid')
  })

  it('多个 mermaid 块各自独立（唯一 data-mermaid-id）', () => {
    const html = renderMarkdown('```mermaid\ngraph LR\nA-->B\n```\n\n```mermaid\ngraph TD\nC-->D\n```')
    expect((html.match(/data-mermaid-block/g) || []).length).toBe(2)
    const ids = Array.from(html.matchAll(/data-mermaid-id="([^"]+)"/g)).map((m) => m[1])
    expect(new Set(ids).size).toBe(2)
  })

  it('renderMermaidIn 把占位块渲染为 SVG，并初始化统一主题', async () => {
    const root = document.createElement('div')
    root.innerHTML = renderMarkdown('```mermaid\n' + MERMAID_SRC + '\n```')
    document.body.appendChild(root)
    renderMermaidIn(root)
    await flushPromises()
    expect(initializeMock).toHaveBeenCalledTimes(1)
    const initCfg = initializeMock.mock.calls[0][0]
    expect(initCfg.theme).toBe('base')
    expect(initCfg.securityLevel).toBe('strict')
    expect(initCfg.themeVariables.primaryColor).toBe('#eef4ff')
    expect(renderMock).toHaveBeenCalledTimes(1)
    expect(renderMock.mock.calls[0][1]).toContain('graph TD')
    const block = root.querySelector('[data-mermaid-block]') as HTMLElement
    expect(block.getAttribute('data-mermaid-state')).toBe('done')
    expect(block.querySelector('[data-mermaid-body] svg')).not.toBeNull()
    expect(block.querySelector('.md-mermaid-loading')).toBeNull()
  })

  it('渲染失败时显示错误提示并自动展开源码', async () => {
    renderMock.mockRejectedValueOnce(new Error('Parse error on line 2'))
    const root = document.createElement('div')
    root.innerHTML = renderMarkdown('```mermaid\nnot valid mermaid\n```')
    document.body.appendChild(root)
    renderMermaidIn(root)
    await flushPromises()
    const block = root.querySelector('[data-mermaid-block]') as HTMLElement
    expect(block.getAttribute('data-mermaid-state')).toBe('error')
    expect(block.textContent).toContain('流程图渲染失败')
    expect(block.textContent).toContain('Parse error on line 2')
    expect(block.classList.contains('is-src-open')).toBe(true)
    expect((block.querySelector('[data-mermaid-toggle]') as HTMLElement).textContent).toBe('收起源码')
  })

  it('已渲染的块重复调用渲染器不会重复渲染', async () => {
    const root = document.createElement('div')
    root.innerHTML = renderMarkdown('```mermaid\ngraph LR\nA-->B\n```')
    document.body.appendChild(root)
    renderMermaidIn(root)
    await flushPromises()
    renderMermaidIn(root)
    await flushPromises()
    expect(renderMock).toHaveBeenCalledTimes(1)
  })

  it('点击「查看源码」切换显示源码，再点收起', async () => {
    initMermaidBlocks()
    const root = document.createElement('div')
    root.innerHTML = renderMarkdown('```mermaid\ngraph LR\nA-->B\n```')
    document.body.appendChild(root)
    renderMermaidIn(root)
    await flushPromises()
    const block = root.querySelector('[data-mermaid-block]') as HTMLElement
    const btn = block.querySelector('[data-mermaid-toggle]') as HTMLElement
    expect(block.classList.contains('is-src-open')).toBe(false)
    btn.click()
    expect(block.classList.contains('is-src-open')).toBe(true)
    expect(btn.getAttribute('aria-expanded')).toBe('true')
    btn.click()
    expect(block.classList.contains('is-src-open')).toBe(false)
  })

  it('MessageBubble 挂载时自动渲染其中的 mermaid 块（各对话框消息气泡共用）', async () => {
    const html = renderMarkdown('```mermaid\ngraph TD\nA-->B\n```')
    const wrapper = mount(MessageBubble, { props: { html } })
    await flushPromises()
    expect(wrapper.find('[data-mermaid-block]').exists()).toBe(true)
    expect(wrapper.find('[data-mermaid-body] svg').exists()).toBe(true)
    expect(renderMock).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('MessageBubble 内容更新出现新的 mermaid 块时重新渲染', async () => {
    const wrapper = mount(MessageBubble, { props: { html: renderMarkdown('阶段一：还没画图') } })
    await flushPromises()
    expect(renderMock).not.toHaveBeenCalled()

    await wrapper.setProps({ html: renderMarkdown('```mermaid\ngraph LR\nX-->Y\n```') })
    await flushPromises()
    expect(wrapper.find('[data-mermaid-body] svg').exists()).toBe(true)
    expect(renderMock).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('全局观察者：动态 v-html 插入（流式气泡 / 用户消息 / 报告）中的 mermaid 块也会自动渲染', async () => {
    initMermaidBlocks()
    const holder = document.createElement('div')
    holder.innerHTML = renderMarkdown('```mermaid\ngraph TD\nA-->B\n```')
    document.body.appendChild(holder)
    // 等待 MutationObserver + requestAnimationFrame 调度
    await new Promise((resolve) => setTimeout(resolve, 80))
    await flushPromises()
    expect(renderMock).toHaveBeenCalledTimes(1)
    expect(holder.querySelector('[data-mermaid-body] svg')).not.toBeNull()
    expect(holder.querySelector('[data-mermaid-block]')?.getAttribute('data-mermaid-state')).toBe('done')
  })
})
