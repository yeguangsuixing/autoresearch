import { describe, expect, it, vi } from 'vitest'
import { effectScope } from 'vue'
import { useLatestRequest } from '../src/utils/useLatestRequest'

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

describe('useLatestRequest', () => {
  it('正常返回最新请求的结果并递增序号，结束后不再在飞', async () => {
    const req = useLatestRequest<string>()
    expect(req.seq).toBe(0)
    expect(req.isInFlight()).toBe(false)

    const p = req.run(() => Promise.resolve('ok'))
    expect(req.seq).toBe(1)
    expect(req.isInFlight()).toBe(true)
    await expect(p).resolves.toBe('ok')
    expect(req.isInFlight()).toBe(false)
  })

  it('同 key 已有请求在飞时跳过（返回 null，不调用 fn、不递增序号）', async () => {
    const d = deferred<string>()
    const req = useLatestRequest<string>({ inFlightKey: () => '4' })
    const first = req.run(() => d.promise)
    const secondFn = vi.fn(() => Promise.resolve('second'))
    await expect(req.run(secondFn)).resolves.toBeNull()
    expect(secondFn).not.toHaveBeenCalled()
    expect(req.seq).toBe(1)

    d.resolve('first')
    await expect(first).resolves.toBe('first')
    // 结束后同一个 key 可以再次发起
    await expect(req.run(() => Promise.resolve('again'))).resolves.toBe('again')
  })

  it('不同 key（例如切换目标）允许并发，但旧请求结果被新请求取代后丢弃', async () => {
    let currentKey = '4'
    const req = useLatestRequest<string>({ inFlightKey: () => currentKey })
    const old = deferred<string>()
    const p1 = req.run(() => old.promise)

    currentKey = '5'
    const p2 = req.run(() => Promise.resolve('new-goal'))
    await expect(p2).resolves.toBe('new-goal')

    // 旧目标迟到响应：已被取代 → null
    old.resolve('old-goal')
    await expect(p1).resolves.toBeNull()
    expect(req.isInFlight()).toBe(false)
  })

  it('新请求（同 key 也）取代旧请求：只有最新序号能拿到结果', async () => {
    const req = useLatestRequest<string>()
    const first = deferred<string>()
    const p1 = req.run(() => first.promise)
    const p2 = req.run(() => Promise.resolve('latest'))
    await expect(p2).resolves.toBe('latest')
    first.resolve('stale')
    await expect(p1).resolves.toBeNull()
    expect(req.seq).toBe(2)
  })

  it('cancel 后在飞请求的结果被丢弃（返回 null），并清空在飞状态', async () => {
    const req = useLatestRequest<string>()
    const d = deferred<string>()
    const p = req.run(() => d.promise)
    expect(req.isInFlight()).toBe(true)
    const seqBefore = req.seq
    req.cancel()
    expect(req.seq).toBe(seqBefore + 1)
    expect(req.isInFlight()).toBe(false)

    d.resolve('late')
    await expect(p).resolves.toBeNull()

    // cancel 之后新请求序号继续递增，不受旧请求影响
    await expect(req.run(() => Promise.resolve('fresh'))).resolves.toBe('fresh')
    expect(req.seq).toBe(seqBefore + 2)
  })

  it('错误传播：最新请求失败默认抛出；silent=true 吞掉并返回 null；过期请求的错误被丢弃', async () => {
    const req = useLatestRequest<string>()
    const err = new Error('网络错误')
    await expect(req.run(() => Promise.reject(err))).rejects.toBe(err)
    expect(req.isInFlight()).toBe(false)

    await expect(req.run(() => Promise.reject(err), { silent: true })).resolves.toBeNull()

    // 过期请求失败：不向调用方抛错
    const old = deferred<string>()
    const p1 = req.run(() => old.promise)
    await expect(req.run(() => Promise.resolve('newer'))).resolves.toBe('newer')
    old.reject(new Error('old failed'))
    await expect(p1).resolves.toBeNull()
  })

  it('runDetailed：区分 ok / skipped / stale / error', async () => {
    const req = useLatestRequest<string>()
    await expect(req.runDetailed(() => Promise.resolve('v'))).resolves.toEqual({ status: 'ok', value: 'v' })
    const err = new Error('x')
    await expect(req.runDetailed(() => Promise.reject(err))).resolves.toEqual({ status: 'error', error: err })

    const d = deferred<string>()
    const first = req.runDetailed(() => d.promise, { key: 'k1' })
    await expect(req.runDetailed(() => Promise.resolve('x'), { key: 'k1' })).resolves.toEqual({ status: 'skipped' })
    req.cancel()
    d.resolve('late')
    await expect(first).resolves.toEqual({ status: 'stale' })
  })

  it('作用域销毁（effectScope.dispose / 组件卸载）自动 cancel', async () => {
    const scope = effectScope()
    let req!: ReturnType<typeof useLatestRequest<string>>
    scope.run(() => {
      req = useLatestRequest<string>()
    })
    const d = deferred<string>()
    const p = req.run(() => d.promise)
    scope.stop()
    expect(req.isInFlight()).toBe(false)
    d.resolve('late')
    await expect(p).resolves.toBeNull()
  })
})
