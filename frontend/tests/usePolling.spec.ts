import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, effectScope, h } from 'vue'
import { usePolling } from '../src/utils/usePolling'

function deferred<T = void>() {
  let resolve!: (v: T) => void
  let reject!: (e: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function pending(): { promise: Promise<void>; resolve: () => void } {
  const d = deferred<void>()
  return { promise: d.promise, resolve: () => d.resolve() }
}

function setDocumentHidden(value: boolean) {
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => value })
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  setDocumentHidden(false)
})

afterEach(() => {
  vi.useRealTimers()
  setDocumentHidden(false)
})

describe('usePolling', () => {
  it('immediate 默认 true：start 时立刻调用一次，之后每 interval 调用一次', async () => {
    const fn = vi.fn()
    const poll = usePolling(fn, { interval: 1000 })
    expect(fn).not.toHaveBeenCalled()

    poll.start()
    expect(fn).toHaveBeenCalledTimes(1)
    expect(poll.isRunning()).toBe(true)

    await vi.advanceTimersByTimeAsync(999)
    expect(fn).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(fn).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(2000)
    expect(fn).toHaveBeenCalledTimes(4)
    poll.stop()
  })

  it('immediate=false：start 时先等 interval 再首次调用', async () => {
    const fn = vi.fn()
    const poll = usePolling(fn, { interval: 500, immediate: false })
    poll.start()
    expect(fn).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(499)
    expect(fn).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(fn).toHaveBeenCalledTimes(1)
    poll.stop()
  })

  it('stop 后不再调用；重复 start 不会叠加多个定时器', async () => {
    const fn = vi.fn()
    const poll = usePolling(fn, { interval: 1000 })
    poll.start()
    poll.start()
    poll.start()
    expect(fn).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(1000)
    expect(fn).toHaveBeenCalledTimes(2)

    poll.stop()
    expect(poll.isRunning()).toBe(false)
    await vi.advanceTimersByTimeAsync(10000)
    expect(fn).toHaveBeenCalledTimes(2)

    // 停止后再 start 会重新按 immediate 立刻执行一次
    poll.start()
    expect(fn).toHaveBeenCalledTimes(3)
    poll.stop()
  })

  it('restart：取消当前排程并立即重新执行（immediate 时）', async () => {
    const fn = vi.fn()
    const poll = usePolling(fn, { interval: 1000, immediate: false })
    poll.start()
    await vi.advanceTimersByTimeAsync(600)
    poll.restart()
    expect(fn).not.toHaveBeenCalled()

    // 旧的 1000ms 排程已被取消：从 restart 起再等 1000ms 才触发
    await vi.advanceTimersByTimeAsync(999)
    expect(fn).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(fn).toHaveBeenCalledTimes(1)

    // immediate=true 的 restart 立刻执行
    const fn2 = vi.fn()
    const poll2 = usePolling(fn2, { interval: 1000 })
    poll2.start()
    expect(fn2).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(400)
    poll2.restart()
    expect(fn2).toHaveBeenCalledTimes(2)
    poll2.stop()
    poll.stop()
  })

  it('慢请求不堆叠：fn 返回挂起的 Promise 时等它结束后才排下一次', async () => {
    const pendingList: Array<{ promise: Promise<void>; resolve: () => void }> = []
    const fn = vi.fn(() => {
      const d = pending()
      pendingList.push(d)
      return d.promise
    })
    const poll = usePolling(fn, { interval: 1000 })
    poll.start()
    expect(fn).toHaveBeenCalledTimes(1)

    // 请求未结束，时间推进多个周期也不再调用
    await vi.advanceTimersByTimeAsync(10000)
    expect(fn).toHaveBeenCalledTimes(1)

    // 结束后从「结束时刻」起再等一个 interval 才排下一次
    pendingList[0].resolve()
    await flushPromises()
    await vi.advanceTimersByTimeAsync(999)
    expect(fn).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(fn).toHaveBeenCalledTimes(2)

    pendingList[1].resolve()
    await flushPromises()
    await vi.advanceTimersByTimeAsync(1000)
    expect(fn).toHaveBeenCalledTimes(3)
    poll.stop()
  })

  it('在飞期间收到 trigger / restart 不会并发调用，而是等结束后立刻补一次', async () => {
    const pendingList: Array<{ promise: Promise<void>; resolve: () => void }> = []
    const fn = vi.fn(() => {
      const d = pending()
      pendingList.push(d)
      return d.promise
    })
    const poll = usePolling(fn, { interval: 1000 })
    poll.start()
    poll.trigger()
    poll.trigger()
    expect(fn).toHaveBeenCalledTimes(1)

    pendingList[0].resolve()
    await flushPromises()
    // 结束后立刻补一次（合并多次 trigger）
    expect(fn).toHaveBeenCalledTimes(2)
    pendingList[1].resolve()
    await flushPromises()
    await vi.advanceTimersByTimeAsync(1000)
    expect(fn).toHaveBeenCalledTimes(3)
    poll.stop()
  })

  it('pauseWhenHidden：document.hidden 时跳过并在恢复可见时立即触发一次', async () => {
    const fn = vi.fn()
    const poll = usePolling(fn, { interval: 1000, pauseWhenHidden: true })
    poll.start()
    expect(fn).toHaveBeenCalledTimes(1)

    setDocumentHidden(true)
    await vi.advanceTimersByTimeAsync(3000)
    expect(fn).toHaveBeenCalledTimes(1)

    // 恢复可见：不必等下一个 interval，立刻触发一次
    setDocumentHidden(false)
    document.dispatchEvent(new Event('visibilitychange'))
    expect(fn).toHaveBeenCalledTimes(2)

    // 之后的周期照常
    await vi.advanceTimersByTimeAsync(1000)
    expect(fn).toHaveBeenCalledTimes(3)

    poll.stop()
    // stop 后解绑 visibilitychange，恢复可见不再触发
    document.dispatchEvent(new Event('visibilitychange'))
    expect(fn).toHaveBeenCalledTimes(3)
  })

  it('pauseWhenHidden=false（默认）：文档隐藏时仍按周期触发，由 fn 自行决定是否跳过', async () => {
    const fn = vi.fn()
    const poll = usePolling(fn, { interval: 1000 })
    poll.start()
    setDocumentHidden(true)
    document.dispatchEvent(new Event('visibilitychange'))
    expect(fn).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1000)
    expect(fn).toHaveBeenCalledTimes(2)
    poll.stop()
  })

  it('trigger：未 start 时只执行一次、不开启轮询；已运行时立即执行并重置下一次触发时间', async () => {
    const fn = vi.fn()
    const poll = usePolling(fn, { interval: 1000, immediate: false })
    poll.trigger()
    expect(fn).toHaveBeenCalledTimes(1)
    expect(poll.isRunning()).toBe(false)
    await vi.advanceTimersByTimeAsync(5000)
    expect(fn).toHaveBeenCalledTimes(1)

    poll.start()
    await vi.advanceTimersByTimeAsync(700)
    poll.trigger()
    expect(fn).toHaveBeenCalledTimes(2)
    // 下一次触发从 trigger 时刻起算 interval
    await vi.advanceTimersByTimeAsync(999)
    expect(fn).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(fn).toHaveBeenCalledTimes(3)
    poll.stop()
  })

  it('组件卸载自动 stop（onScopeDispose）；effectScope.dispose 同样生效', async () => {
    const fn = vi.fn()
    const Comp = defineComponent({
      setup() {
        const poll = usePolling(fn, { interval: 1000 })
        poll.start()
        return () => h('div')
      },
    })
    const wrapper = mount(Comp)
    expect(fn).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1000)
    expect(fn).toHaveBeenCalledTimes(2)

    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(10000)
    expect(fn).toHaveBeenCalledTimes(2)

    // 非组件环境：在 effectScope 内创建，dispose 后停止
    const fn2 = vi.fn()
    const scope = effectScope()
    scope.run(() => {
      const poll = usePolling(fn2, { interval: 1000 })
      poll.start()
    })
    expect(fn2).toHaveBeenCalledTimes(1)
    scope.stop()
    await vi.advanceTimersByTimeAsync(5000)
    expect(fn2).toHaveBeenCalledTimes(1)
  })

  it('fn 同步抛错 / Promise 拒绝：调用 onError，轮询不中断；达到 maxConsecutiveErrors 后自动停止', async () => {
    const onError = vi.fn()
    const fn = vi.fn().mockRejectedValueOnce(new Error('boom')).mockResolvedValue(undefined)
    const poll = usePolling(fn, { interval: 1000, onError, maxConsecutiveErrors: 3 })
    poll.start()
    await flushPromises()
    expect(onError).toHaveBeenCalledTimes(1)
    expect(onError.mock.calls[0][0]).toBeInstanceOf(Error)
    expect(poll.isRunning()).toBe(true)
    // 成功后连续错误计数清零
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    expect(fn).toHaveBeenCalledTimes(2)

    fn.mockReset()
    fn.mockImplementation(() => {
      throw new Error('sync boom')
    })
    await vi.advanceTimersByTimeAsync(1000)
    expect(fn).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1000)
    expect(fn).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(1000)
    expect(fn).toHaveBeenCalledTimes(3)
    expect(poll.isRunning()).toBe(false)
    await vi.advanceTimersByTimeAsync(5000)
    expect(fn).toHaveBeenCalledTimes(3)
    expect(onError).toHaveBeenCalledTimes(4)
  })
})
