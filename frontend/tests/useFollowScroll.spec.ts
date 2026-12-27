import { describe, expect, it } from 'vitest'
import { nextTick, ref } from 'vue'
import { useFollowScroll } from '../src/composables/useFollowScroll'

function fakeEl(init: { scrollHeight?: number; clientHeight?: number; scrollTop?: number } = {}) {
  const el = {
    scrollHeight: init.scrollHeight ?? 1000,
    clientHeight: init.clientHeight ?? 400,
    scrollTop: init.scrollTop ?? 0,
  }
  return el as unknown as HTMLElement & { scrollHeight: number; clientHeight: number; scrollTop: number }
}

describe('useFollowScroll', () => {
  it('默认跟随：距底 < 阈值保持跟随，距底 >= 阈值放开', () => {
    const el = fakeEl()
    const ctl = useFollowScroll(ref(el))
    expect(ctl.follow.value).toBe(true)

    // 距底 10px（1000 - 590 - 400）
    el.scrollTop = 590
    ctl.trackScroll()
    expect(ctl.follow.value).toBe(true)

    // 距底 200px
    el.scrollTop = 400
    ctl.trackScroll()
    expect(ctl.follow.value).toBe(false)

    // 距底 10px 恢复跟随
    el.scrollTop = 590
    ctl.trackScroll()
    expect(ctl.follow.value).toBe(true)
  })

  it('向上滚动立即放开跟随（即使仍在底部附近）；阈值可配置', () => {
    const el = fakeEl()
    const ctl = useFollowScroll(ref(el), { threshold: 120 })
    el.scrollTop = 590
    ctl.trackScroll()
    expect(ctl.follow.value).toBe(true)

    // 距底 40px，但在向上滚动 → 立即放开
    el.scrollTop = 560
    ctl.trackScroll()
    expect(ctl.follow.value).toBe(false)

    // 向下滚回底部附近 → 恢复跟随
    el.scrollTop = 600
    ctl.trackScroll()
    expect(ctl.follow.value).toBe(true)

    // threshold=120：距底 100px 保持跟随（默认 80 下会是 false）
    const elT = fakeEl()
    const ctlT = useFollowScroll(ref(elT), { threshold: 120 })
    elT.scrollTop = 500
    ctlT.trackScroll()
    expect(ctlT.follow.value).toBe(true)

    const el80 = fakeEl()
    const ctl80 = useFollowScroll(ref(el80))
    el80.scrollTop = 500
    ctl80.trackScroll()
    expect(ctl80.follow.value).toBe(false)
  })

  it('onUserWheel：向上滚轮放开跟随，向下滚轮不影响', () => {
    const el = fakeEl()
    const ctl = useFollowScroll(ref(el))
    ctl.onUserWheel({ deltaY: 30 })
    expect(ctl.follow.value).toBe(true)
    ctl.onUserWheel({ deltaY: -1 })
    expect(ctl.follow.value).toBe(false)
    ctl.onUserWheel({ deltaY: -30 })
    expect(ctl.follow.value).toBe(false)
  })

  it('scrollToBottom 仅在跟随状态下于 nextTick 后滚到底部', async () => {
    const el = fakeEl()
    const ctl = useFollowScroll(ref(el))
    await ctl.scrollToBottom()
    expect(el.scrollTop).toBe(1000)

    ctl.follow.value = false
    el.scrollTop = 100
    await ctl.scrollToBottom()
    expect(el.scrollTop).toBe(100)
  })

  it('scrollToBottom 期间用户离开底部则不强行拽回', async () => {
    const el = fakeEl()
    const ctl = useFollowScroll(ref(el))
    el.scrollTop = 0
    const p = ctl.scrollToBottom()
    ctl.follow.value = false
    await p
    expect(el.scrollTop).toBe(0)
  })

  it('followToLatest 恢复跟随后滚到底部', async () => {
    const el = fakeEl()
    const ctl = useFollowScroll(ref(el))
    el.scrollTop = 0
    ctl.trackScroll()
    expect(ctl.follow.value).toBe(false)
    ctl.followToLatest()
    expect(ctl.follow.value).toBe(true)
    await nextTick()
    await nextTick()
    expect(el.scrollTop).toBe(1000)
  })

  it('resetScrollTracking 清除上次滚动位置记录', () => {
    // scrollHeight 500 / clientHeight 400：top=0 时距底 100px < 120 → 仅按阈值判定应保持跟随
    const el = fakeEl({ scrollHeight: 500, clientHeight: 400, scrollTop: 90 })

    const withoutReset = useFollowScroll(ref(el), { threshold: 120 })
    withoutReset.trackScroll() // last = 90，距底 10 → 跟随
    expect(withoutReset.follow.value).toBe(true)
    el.scrollTop = 0
    withoutReset.trackScroll() // 0 < 90 - 1 → 判为向上滚动，放开跟随
    expect(withoutReset.follow.value).toBe(false)

    el.scrollTop = 90
    const withReset = useFollowScroll(ref(el), { threshold: 120 })
    withReset.trackScroll()
    expect(withReset.follow.value).toBe(true)
    withReset.resetScrollTracking()
    el.scrollTop = 0
    withReset.trackScroll() // 重置后不判为向上滚动，距底 100 < 120 → 仍跟随
    expect(withReset.follow.value).toBe(true)
  })

  it('容器缺失时安全无操作', async () => {
    const ctl = useFollowScroll(ref<HTMLElement | null>(null))
    expect(() => ctl.trackScroll()).not.toThrow()
    await expect(ctl.scrollToBottom()).resolves.toBeUndefined()
    expect(ctl.follow.value).toBe(true)
  })
})
