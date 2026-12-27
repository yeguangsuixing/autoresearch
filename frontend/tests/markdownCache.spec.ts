import { mount } from '@vue/test-utils'
import MarkdownIt from 'markdown-it'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, effectScope, h, nextTick } from 'vue'
import {
  STREAM_MARKDOWN_INTERVAL_MS,
  createThrottledMarkdownRenderer,
  renderMarkdown,
  renderMarkdownUncached,
  resetMarkdownCacheForTest,
} from '../src/utils/markdown'
import { MAX_TRACKED_STREAM_SEGMENTS, useStreamMarkdown } from '../src/utils/useStreamMarkdown'

describe('renderMarkdown 缓存（相同文本只渲染一次）', () => {
  let renderSpy: ReturnType<typeof vi.spyOn>

  beforeEach(() => {
    resetMarkdownCacheForTest()
    renderSpy = vi.spyOn(MarkdownIt.prototype, 'render')
  })

  afterEach(() => {
    renderSpy.mockRestore()
    vi.useRealTimers()
  })

  it('相同文本重复调用命中缓存：md.render 只执行一次，输出一致', () => {
    const text = '重复消息 **加粗** 与 `const x = 1`'
    const first = renderMarkdown(text)
    const second = renderMarkdown(text)
    const third = renderMarkdown(text)
    expect(second).toBe(first)
    expect(third).toBe(first)
    expect(first).toContain('<strong>加粗</strong>')
    expect(renderSpy).toHaveBeenCalledTimes(1)
  })

  it('带代码块的文本同样缓存；不同文本不会互相命中', () => {
    const a = '```python\nprint("hi")\n```'
    const b = '```python\nprint("bye")\n```'
    const ha = renderMarkdown(a)
    expect(renderMarkdown(a)).toBe(ha)
    expect(renderSpy).toHaveBeenCalledTimes(1)
    const hb = renderMarkdown(b)
    expect(hb).not.toBe(ha)
    expect(hb).toContain('bye')
    expect(renderSpy).toHaveBeenCalledTimes(2)
  })

  it('空文本不进入缓存且直接返回空串', () => {
    expect(renderMarkdown('')).toBe('')
    expect(renderMarkdown(null)).toBe('')
    expect(renderMarkdown(undefined)).toBe('')
    expect(renderSpy).not.toHaveBeenCalled()
  })

  it('含 mermaid 围栏的文本不做缓存：每次生成新的唯一 data-mermaid-id', () => {
    const src = '```mermaid\ngraph LR\nA-->B\n```'
    const a = renderMarkdown(src)
    const b = renderMarkdown(src)
    expect(a).not.toBe(b)
    const idsA = Array.from(a.matchAll(/data-mermaid-id="([^"]+)"/g)).map((m) => m[1])
    const idsB = Array.from(b.matchAll(/data-mermaid-id="([^"]+)"/g)).map((m) => m[1])
    expect(idsA).toHaveLength(1)
    expect(idsB).toHaveLength(1)
    expect(idsA[0]).not.toBe(idsB[0])
    expect(renderSpy).toHaveBeenCalledTimes(2)
  })

  it('renderMarkdownUncached 每次都重新渲染、不写入缓存', () => {
    const text = '不缓存的流式片段'
    renderMarkdownUncached(text)
    renderMarkdownUncached(text)
    expect(renderSpy).toHaveBeenCalledTimes(2)
    // 未写入缓存：首次 renderMarkdown 仍需渲染一次
    renderMarkdown(text)
    expect(renderSpy).toHaveBeenCalledTimes(3)
    renderMarkdown(text)
    expect(renderSpy).toHaveBeenCalledTimes(3)
  })

  it('缓存超过上限时淘汰最旧项，避免无限增长', () => {
    for (let i = 0; i < 510; i++) renderMarkdown(`消息 ${i}`)
    const callsBefore = renderSpy.mock.calls.length
    // 最近写入的仍命中
    renderMarkdown('消息 509')
    expect(renderSpy.mock.calls.length).toBe(callsBefore)
    // 最早的已被淘汰
    renderMarkdown('消息 0')
    expect(renderSpy.mock.calls.length).toBe(callsBefore + 1)
  })
})

describe('createThrottledMarkdownRenderer（流式节流渲染）', () => {
  let renderSpy: ReturnType<typeof vi.spyOn>

  beforeEach(() => {
    vi.useFakeTimers()
    renderSpy = vi.spyOn(MarkdownIt.prototype, 'render')
  })

  afterEach(() => {
    renderSpy.mockRestore()
    vi.useRealTimers()
  })

  it('首个结果与零星 delta 立即输出；窗口内高频 delta 合并为一次尾帧渲染，最终文本完整', () => {
    const r = createThrottledMarkdownRenderer({ intervalMs: 100 })
    const first = r.update('第一段', true)
    expect(first).toContain('第一段')
    expect(renderSpy).toHaveBeenCalledTimes(1)

    // 突发容忍：窗口内前 2 次更新立即渲染（零星 delta 无延迟）
    const second = r.update('第一段-2', true)
    expect(second).toContain('第一段-2')
    expect(renderSpy).toHaveBeenCalledTimes(2)

    // 同一窗口内继续高频 delta：不立即渲染，而是合并到窗口尾
    expect(r.update('第一段-3', true)).toBe(second)
    expect(r.update('第一段-4', true)).toBe(second)
    expect(r.update('第一段-5', true)).toBe(second)
    expect(renderSpy).toHaveBeenCalledTimes(2)
    expect(r.isPending()).toBe(true)

    vi.advanceTimersByTime(100)
    expect(renderSpy).toHaveBeenCalledTimes(3)
    expect(r.isPending()).toBe(false)
    // 尾帧已包含全部 delta
    expect(r.update('第一段-5', true)).toContain('第一段-5')
    expect(renderSpy).toHaveBeenCalledTimes(3)
  })

  it('窗口过后再次 delta 立即渲染（leading 节流）', () => {
    const r = createThrottledMarkdownRenderer({ intervalMs: 100 })
    r.update('a', true)
    expect(renderSpy).toHaveBeenCalledTimes(1)
    vi.advanceTimersByTime(150)
    r.update('ab', true)
    expect(renderSpy).toHaveBeenCalledTimes(2)
    expect(r.update('ab', true)).toContain('ab')
    expect(renderSpy).toHaveBeenCalledTimes(2)
  })

  it('finishStreaming / 非流式 update 立即输出完整结果并清掉定时器', () => {
    const r = createThrottledMarkdownRenderer({ intervalMs: 100 })
    r.update('a', true)
    r.update('ab', true)
    r.update('abc', true)
    r.update('abcd', true)
    // 窗口内 2 次立即渲染 + 其余被合并
    expect(renderSpy).toHaveBeenCalledTimes(2)
    const finalHtml = r.finishStreaming()
    expect(finalHtml).toContain('abcd')
    expect(renderSpy).toHaveBeenCalledTimes(3)
    vi.advanceTimersByTime(500)
    expect(renderSpy).toHaveBeenCalledTimes(3)

    // 非流式 update：立即渲染，不节流
    const r2 = createThrottledMarkdownRenderer({ intervalMs: 100 })
    expect(r2.update('历史消息', false)).toContain('历史消息')
    expect(r2.update('历史消息2', false)).toContain('历史消息2')
    expect(renderSpy).toHaveBeenCalledTimes(5)
  })

  it('dispose 清理待执行的定时器', () => {
    const r = createThrottledMarkdownRenderer({ intervalMs: 100 })
    r.update('a', true)
    r.update('ab', true)
    r.update('abc', true)
    r.dispose()
    vi.advanceTimersByTime(500)
    expect(renderSpy).toHaveBeenCalledTimes(2)
  })

  it('onRender 在每次真正渲染时回调（含尾帧定时器）', () => {
    const onRender = vi.fn()
    const r = createThrottledMarkdownRenderer({ intervalMs: 100, onRender })
    r.update('x', true)
    expect(onRender).toHaveBeenCalledTimes(1)
    r.update('xy', true)
    expect(onRender).toHaveBeenCalledTimes(2)
    r.update('xyz', true)
    r.update('xyzw', true)
    expect(onRender).toHaveBeenCalledTimes(2)
    vi.advanceTimersByTime(100)
    expect(onRender).toHaveBeenCalledTimes(3)
    expect(onRender.mock.calls[2][0]).toContain('xyzw')
  })

  it('流式结束（streaming=false）后下一轮流式重新计算突发窗口', () => {
    const r = createThrottledMarkdownRenderer({ intervalMs: 100 })
    r.update('a', true)
    r.update('ab', true)
    r.update('abc', true) // 被合并，等待尾帧
    expect(renderSpy).toHaveBeenCalledTimes(2)
    // 流式结束：同一文本立即补渲染完整结果
    expect(r.update('abc', false)).toContain('abc')
    expect(renderSpy).toHaveBeenCalledTimes(3)
    // 下一轮流式：前 2 次更新重新立即渲染
    expect(r.update('abcd', true)).toContain('abcd')
    expect(r.update('abcde', true)).toContain('abcde')
    expect(renderSpy).toHaveBeenCalledTimes(5)
    r.update('abcdef', true)
    expect(renderSpy).toHaveBeenCalledTimes(5)
    vi.advanceTimersByTime(100)
    expect(renderSpy).toHaveBeenCalledTimes(6)
  })
})

describe('useStreamMarkdown（气泡级节流渲染）', () => {
  const Bubble = defineComponent({
    props: { seg: { type: Object, required: true }, text: { type: String, default: '' }, streaming: { type: Boolean, default: false } },
    setup(props) {
      const { mdHtml } = useStreamMarkdown()
      return () => h('div', { class: 'bubble', innerHTML: mdHtml(props.seg, props.text, props.streaming) })
    },
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('流式 delta 合并渲染：窗口尾输出最新内容，结束流式后同步输出完整文本', async () => {
    vi.useFakeTimers()
    const seg = { type: 'text', text: '' }
    const wrapper = mount(Bubble, { props: { seg, text: '甲', streaming: true } })
    expect(wrapper.text()).toContain('甲')

    // 窗口内第 2 次更新仍在突发容忍内：立即渲染
    await wrapper.setProps({ text: '甲乙', streaming: true })
    await nextTick()
    expect(wrapper.text()).toContain('甲乙')

    // 之后的高频 delta 合并：窗口内不再立即重渲染
    await wrapper.setProps({ text: '甲乙丙', streaming: true })
    await wrapper.setProps({ text: '甲乙丙丁', streaming: true })
    await nextTick()
    expect(wrapper.text()).not.toContain('甲乙丙')

    vi.advanceTimersByTime(STREAM_MARKDOWN_INTERVAL_MS)
    await nextTick()
    expect(wrapper.text()).toContain('甲乙丙丁')

    await wrapper.setProps({ text: '甲乙丙丁戊', streaming: true })
    await wrapper.setProps({ text: '甲乙丙丁戊己', streaming: true })
    await wrapper.setProps({ text: '甲乙丙丁戊己庚', streaming: true })
    await wrapper.setProps({ streaming: false })
    await nextTick()
    // 非流式：立即输出完整最终文本
    expect(wrapper.text()).toContain('甲乙丙丁戊己庚')
    wrapper.unmount()
  })

  it('同一 seg 文本不变时不重复渲染；流式结束后卸载清理定时器', async () => {
    vi.useFakeTimers()
    const spy = vi.spyOn(MarkdownIt.prototype, 'render')
    const seg = { type: 'text', text: '稳定内容' }
    const wrapper = mount(Bubble, { props: { seg, text: '稳定内容', streaming: true } })
    expect(spy).toHaveBeenCalledTimes(1)
    await wrapper.setProps({ text: '稳定内容', streaming: true })
    await wrapper.setProps({ streaming: false })
    expect(spy).toHaveBeenCalledTimes(1)
    // 流式结束后新一轮：前 2 次更新立即渲染，第 3 次起突发 delta 交给尾帧定时器
    await wrapper.setProps({ text: '稳定内容2', streaming: true })
    await nextTick()
    expect(spy).toHaveBeenCalledTimes(2)
    await wrapper.setProps({ text: '稳定内容3', streaming: true })
    await nextTick()
    expect(spy).toHaveBeenCalledTimes(3)
    await wrapper.setProps({ text: '稳定内容4', streaming: true })
    await nextTick()
    expect(spy).toHaveBeenCalledTimes(3)
    // 尾帧定时器待执行时卸载：定时器必须被作用域销毁清理
    wrapper.unmount()
    vi.advanceTimersByTime(1000)
    expect(spy).toHaveBeenCalledTimes(3)
    spy.mockRestore()
  })

  it('跟踪的流式片段数有上限：超出后淘汰最早片段并在再次渲染时重建', () => {
    const renderSpy = vi.spyOn(MarkdownIt.prototype, 'render')
    const scope = effectScope()
    const api = scope.run(() => useStreamMarkdown())!
    const segs = Array.from({ length: MAX_TRACKED_STREAM_SEGMENTS + 5 }, (_, i) => ({ id: i }))
    for (let i = 0; i < segs.length; i++) {
      expect(api.mdHtml(segs[i], `片段 ${i}`)).toContain(`片段 ${i}`)
    }
    const callsAfterBuild = renderSpy.mock.calls.length
    // 最近使用过的片段命中缓存，不重渲染
    api.mdHtml(segs[segs.length - 1], `片段 ${segs.length - 1}`)
    expect(renderSpy.mock.calls.length).toBe(callsAfterBuild)
    // 最早的片段已被淘汰：再次渲染会重建（重新 md.render 一次）
    api.mdHtml(segs[0], '片段 0')
    expect(renderSpy.mock.calls.length).toBe(callsAfterBuild + 1)
    scope.stop()
    renderSpy.mockRestore()
  })

  it('dropStreamMarkdown 清理定时器并移除片段缓存', () => {
    vi.useFakeTimers()
    const renderSpy = vi.spyOn(MarkdownIt.prototype, 'render')
    const scope = effectScope()
    const api = scope.run(() => useStreamMarkdown())!
    const seg = { id: 'x' }
    api.mdHtml(seg, 'a', true)
    api.mdHtml(seg, 'ab', true)
    api.mdHtml(seg, 'abc', true) // 合并，等待尾帧
    expect(renderSpy).toHaveBeenCalledTimes(2)
    api.dropStreamMarkdown(seg)
    vi.advanceTimersByTime(500)
    expect(renderSpy).toHaveBeenCalledTimes(2)
    // 已移除缓存：再次传入按新片段从头渲染
    expect(api.mdHtml(seg, 'abc', true)).toContain('abc')
    expect(renderSpy).toHaveBeenCalledTimes(3)
    scope.stop()
    renderSpy.mockRestore()
  })
})
