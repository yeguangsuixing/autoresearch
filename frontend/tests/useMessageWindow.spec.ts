import { describe, expect, it } from 'vitest'
import { computed, ref } from 'vue'
import { CHAT_WINDOW_INITIAL, CHAT_WINDOW_STEP, createMessageWindow, useMessageWindow } from '../src/utils/useMessageWindow'

function listOf(n: number) {
  return Array.from({ length: n }, (_, i) => ({ id: i + 1, text: `m${i + 1}` }))
}

describe('createMessageWindow（长列表「最近 N 条 + 加载更早」纯计数逻辑）', () => {
  it('不超过初始条数时全部可见、无隐藏、加载更早为空操作', () => {
    const win = createMessageWindow()
    expect(win.visibleSize(0)).toBe(0)
    expect(win.hiddenSize(0)).toBe(0)
    expect(win.hasHidden(0)).toBe(false)
    expect(win.loadEarlier(0)).toBe(false)

    expect(win.visibleSize(CHAT_WINDOW_INITIAL)).toBe(CHAT_WINDOW_INITIAL)
    expect(win.hiddenSize(CHAT_WINDOW_INITIAL)).toBe(0)
    expect(win.stepSize(CHAT_WINDOW_INITIAL)).toBe(0)
    expect(win.hasHidden(CHAT_WINDOW_INITIAL)).toBe(false)
    expect(win.loadEarlier(CHAT_WINDOW_INITIAL)).toBe(false)
  })

  it('超出时默认只显示最近 60 条，每次加载更早补 40 条直至全部显示', () => {
    const win = createMessageWindow()
    expect(win.visibleSize(150)).toBe(60)
    expect(win.hiddenSize(150)).toBe(90)
    expect(win.stepSize(150)).toBe(40)

    expect(win.loadEarlier(150)).toBe(true)
    expect(win.visibleSize(150)).toBe(100)
    expect(win.stepSize(150)).toBe(40)

    expect(win.loadEarlier(150)).toBe(true)
    expect(win.visibleSize(150)).toBe(140)
    expect(win.stepSize(150)).toBe(10)

    expect(win.loadEarlier(150)).toBe(true)
    expect(win.visibleSize(150)).toBe(150)
    expect(win.hasHidden(150)).toBe(false)
    expect(win.loadEarlier(150)).toBe(false)
  })

  it('forceAll（如搜索中）时全部可见并隐藏加载更早', () => {
    const win = createMessageWindow()
    expect(win.visibleSize(150, true)).toBe(150)
    expect(win.hiddenSize(150, true)).toBe(0)
    expect(win.loadEarlier(150, true)).toBe(false)
    // forceAll 只影响显示，不改变已加载的计数
    expect(win.visibleSize(150, false)).toBe(60)
  })

  it('reset 回到初始条数；非法/负的列表长度按 0 处理', () => {
    const win = createMessageWindow()
    win.loadEarlier(150)
    expect(win.visibleSize(150)).toBe(100)
    win.reset()
    expect(win.visibleSize(150)).toBe(60)
    expect(win.visibleSize(-3)).toBe(0)
    expect(win.hiddenSize(Number.NaN)).toBe(0)
  })

  it('自定义 initial / step', () => {
    const win = createMessageWindow({ initial: 10, step: 5 })
    expect(win.visibleSize(23)).toBe(10)
    expect(win.hiddenSize(23)).toBe(13)
    expect(win.stepSize(23)).toBe(5)
    win.loadEarlier(23)
    expect(win.visibleSize(23)).toBe(15)
  })
})

describe('useMessageWindow（响应式窗口）', () => {
  it('列表变短/变长时窗口始终取最后 N 条且不拷贝未裁剪的列表', () => {
    const items = ref(listOf(150))
    const win = useMessageWindow(items)
    expect(win.visible.value).toHaveLength(CHAT_WINDOW_INITIAL)
    expect(win.visible.value[0].id).toBe(91)
    expect(win.visible.value[win.visible.value.length - 1].id).toBe(150)
    expect(win.hiddenCount.value).toBe(150 - CHAT_WINDOW_INITIAL)

    items.value = listOf(10)
    expect(win.visible.value).toHaveLength(10)
    expect(win.visible.value[0].id).toBe(1)
    expect(win.hiddenCount.value).toBe(0)
    expect(win.hasHidden.value).toBe(false)
  })

  it('短列表直接返回原数组引用（零拷贝）', () => {
    const short = listOf(5)
    const win = useMessageWindow(short)
    expect(win.visible.value).toBe(short)
    expect(win.hiddenCount.value).toBe(0)
    expect(win.loadEarlier()).toBe(false)
  })

  it('loadEarlier 每次向前补 step 条并保持尾部不变；forceAll 为真时全部可见', () => {
    const items = ref(listOf(130))
    const searching = ref(false)
    const win = useMessageWindow(items, { forceAll: searching })
    expect(win.visible.value).toHaveLength(60)
    expect(win.loadEarlierStep.value).toBe(CHAT_WINDOW_STEP)
    expect(win.loadEarlier()).toBe(true)
    expect(win.visible.value).toHaveLength(100)
    expect(win.visible.value[0].id).toBe(31)
    expect(win.visible.value[win.visible.value.length - 1].id).toBe(130)

    searching.value = true
    expect(win.visible.value).toHaveLength(130)
    expect(win.hiddenCount.value).toBe(0)
    searching.value = false
    expect(win.visible.value).toHaveLength(100)

    win.reset()
    expect(win.visible.value).toHaveLength(60)
    // 新增消息后窗口仍固定为最近 N 条（滚动跟随到底部逻辑不受影响）
    items.value = [...items.value, { id: 131, text: 'm131' }]
    expect(win.visible.value[win.visible.value.length - 1].id).toBe(131)
    expect(win.visible.value).toHaveLength(60)
  })

  it('接受 getter 形式的列表', () => {
    const items = ref(listOf(70))
    const win = useMessageWindow(() => items.value)
    expect(win.visible.value).toHaveLength(CHAT_WINDOW_INITIAL)
    items.value = listOf(3)
    expect(win.visible.value).toHaveLength(3)
    expect(win.hiddenCount.value).toBe(0)
    const c = computed(() => win.visible.value.length)
    expect(c.value).toBe(3)
  })
})
