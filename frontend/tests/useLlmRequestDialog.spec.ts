import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { effectScope, nextTick, ref } from 'vue'
import { llmRequestsRunning, useLlmRequestDialog } from '../src/composables/useLlmRequestDialog'

function llmReq(overrides: Record<string, any> = {}): any {
  return {
    id: 1,
    kind: 'chat',
    message_id: 1,
    turn_id: 1,
    round_no: 1,
    attempt_no: 1,
    status: 'success',
    model: 'gpt-test',
    provider: 'openai',
    base_url: 'https://api.example.com/v1',
    request_url: 'https://api.example.com/v1/chat/completions',
    request_headers: {},
    request_body: {},
    prompt_segments: [],
    response_body: {},
    error: '',
    duration_ms: 100,
    created_at: '2026-12-25 10:00:00',
    ...overrides,
  }
}

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function setup(options: Record<string, any> = {}) {
  const scope = effectScope()
  const live = ref(false)
  const context = ref<number>(1)
  const fetcher = vi.fn(async () => ({ requests: [], active: false }) as any)
  let ctrl!: ReturnType<typeof useLlmRequestDialog>
  scope.run(() => {
    ctrl = useLlmRequestDialog({
      fetcher,
      isLive: () => live.value,
      context,
      ...options,
    })
  })
  return { scope, live, context, fetcher, ctrl }
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
})

afterEach(() => {
  vi.useRealTimers()
})

describe('useLlmRequestDialog', () => {
  it('打开时首次拉取并回填状态；无查询时直接展示空态且不发请求', async () => {
    const { ctrl, fetcher } = setup({
      title: '初始标题',
    })
    fetcher.mockResolvedValueOnce({ requests: [llmReq({ id: 7 })], active: false })
    ctrl.open({ title: '消息 LLM 请求', query: { messageId: 2 } })
    expect(ctrl.dialogOpen.value).toBe(true)
    expect(ctrl.loading.value).toBe(true)
    expect(ctrl.title.value).toBe('消息 LLM 请求')
    expect(fetcher).toHaveBeenCalledTimes(1)
    await flushPromises()
    expect(ctrl.loading.value).toBe(false)
    expect(ctrl.requests.value.map((r) => r.id)).toEqual([7])
    expect(ctrl.live.value).toBe(false)

    // query 为 null：不发请求，直接空态
    ctrl.open({ title: '空态', query: null, emptyText: '暂无可查看的记录' })
    await flushPromises()
    expect(fetcher).toHaveBeenCalledTimes(1)
    expect(ctrl.requests.value).toEqual([])
    expect(ctrl.emptyText.value).toBe('暂无可查看的记录')
    expect(ctrl.loading.value).toBe(false)
    expect(ctrl.live.value).toBe(false)
  })

  it('有 running 请求时每 1.5s 轮询；关闭后停止轮询并清空在飞响应', async () => {
    const { ctrl, fetcher } = setup()
    fetcher
      .mockResolvedValueOnce({ requests: [llmReq({ status: 'running' })], active: true })
      .mockResolvedValueOnce({ requests: [llmReq({ status: 'success' })], active: false })
    ctrl.open({ query: { latest: true } })
    await flushPromises()
    expect(ctrl.live.value).toBe(true)
    expect(fetcher).toHaveBeenCalledTimes(1)

    vi.advanceTimersByTime(1499)
    await flushPromises()
    expect(fetcher).toHaveBeenCalledTimes(1)

    vi.advanceTimersByTime(1)
    await flushPromises()
    expect(fetcher).toHaveBeenCalledTimes(2)
    expect(ctrl.live.value).toBe(false)

    // 已不再 running/active：不会继续轮询
    vi.advanceTimersByTime(5000)
    await flushPromises()
    expect(fetcher).toHaveBeenCalledTimes(2)
  })

  it('关闭弹窗后清除定时器；作用域销毁（卸载）后不再轮询且忽略在飞响应', async () => {
    const { ctrl, fetcher, scope } = setup()
    fetcher.mockResolvedValue({ requests: [llmReq({ status: 'running' })], active: true })
    ctrl.open({ query: { latest: true } })
    await flushPromises()
    expect(fetcher).toHaveBeenCalledTimes(1)
    ctrl.close()
    expect(ctrl.dialogOpen.value).toBe(false)
    expect(ctrl.live.value).toBe(false)
    vi.advanceTimersByTime(3000)
    await flushPromises()
    expect(fetcher).toHaveBeenCalledTimes(1)

    // 重新打开后卸载：定时器被清理，在飞响应因令牌递增被忽略
    const pending = deferred<any>()
    fetcher.mockImplementationOnce(() => pending.promise)
    ctrl.open({ query: { latest: true } })
    scope.stop()
    pending.resolve({ requests: [llmReq({ id: 99 })], active: true })
    await flushPromises()
    expect(ctrl.requests.value).toEqual([])
    vi.advanceTimersByTime(3000)
    await flushPromises()
    expect(fetcher).toHaveBeenCalledTimes(2)
  })

  it('context 变化后关闭并重置（弹窗仍打开时），过期响应被忽略', async () => {
    const { ctrl, fetcher, context, live } = setup()
    live.value = true
    const pending = deferred<any>()
    fetcher.mockImplementationOnce(() => pending.promise)
    ctrl.open({ title: '会话 1', query: { latest: true }, context: 1 })
    expect(ctrl.dialogOpen.value).toBe(true)
    context.value = 2
    await nextTick()
    expect(ctrl.dialogOpen.value).toBe(false)
    expect(ctrl.title.value).toBe('LLM 请求')
    expect(ctrl.requests.value).toEqual([])
    // 已过期上下文的在飞响应被忽略
    pending.resolve({ requests: [llmReq({ id: 5 })], active: true })
    await flushPromises()
    expect(ctrl.requests.value).toEqual([])
    expect(ctrl.live.value).toBe(false)
    vi.advanceTimersByTime(3000)
    await flushPromises()
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('首次拉取失败展示错误并熄灭实时提示；轮询失败时保留已有记录并在仍实时时继续重试', async () => {
    const { ctrl, fetcher, live } = setup()
    fetcher.mockRejectedValueOnce(new Error('网络炸了'))
    ctrl.open({ query: { messageId: 1 } })
    await flushPromises()
    expect(ctrl.error.value).toBe('网络炸了')
    expect(ctrl.loading.value).toBe(false)
    expect(ctrl.live.value).toBe(false)
    expect(ctrl.requests.value).toEqual([])

    // 轮询失败：保留已有记录，isLive() 仍为 true 时继续 1.5s 重试
    live.value = true
    fetcher
      .mockResolvedValueOnce({ requests: [llmReq({ status: 'running' })], active: true })
      .mockRejectedValueOnce(new Error('临时抖动'))
      .mockResolvedValueOnce({ requests: [llmReq({ status: 'success' })], active: false })
    ctrl.open({ query: { latest: true } })
    await flushPromises()
    expect(ctrl.requests.value).toHaveLength(1)
    expect(ctrl.live.value).toBe(true)
    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(ctrl.error.value).toBe('')
    expect(ctrl.requests.value).toHaveLength(1)
    expect(ctrl.live.value).toBe(true)
    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(ctrl.requests.value[0].status).toBe('success')
    expect(ctrl.live.value).toBe(true)
  })

  it('令牌防过期：连续打开两次时，较早的在飞响应被丢弃', async () => {
    const { ctrl, fetcher } = setup()
    const first = deferred<any>()
    fetcher.mockImplementationOnce(() => first.promise)
    fetcher.mockResolvedValueOnce({ requests: [llmReq({ id: 2 })], active: false })
    ctrl.open({ title: '第一条', query: { messageId: 1 } })
    ctrl.open({ title: '第二条', query: { messageId: 2 } })
    await flushPromises()
    expect(ctrl.requests.value.map((r) => r.id)).toEqual([2])
    first.resolve({ requests: [llmReq({ id: 1 }), llmReq({ id: 11 })], active: true })
    await flushPromises()
    expect(ctrl.requests.value.map((r) => r.id)).toEqual([2])
    expect(ctrl.title.value).toBe('第二条')
  })

  it('结果回调按查询区分实时提示与轮询（kind 过滤时提示熄灭但仍按 active/running 轮询）', async () => {
    const { ctrl, fetcher } = setup({
      resultsShouldBeLive: (res: any, running: boolean, q: any) => (q?.kind ? false : !!res.active || running),
      shouldPoll: (res: any, running: boolean) => !!res.active || running,
    })
    fetcher
      .mockResolvedValueOnce({ requests: [llmReq({ status: 'running' })], active: true })
      .mockResolvedValueOnce({ requests: [llmReq({ status: 'success' })], active: false })
    ctrl.open({ query: { latest: true, kind: 'compaction' } })
    await flushPromises()
    expect(ctrl.live.value).toBe(false)
    expect(fetcher).toHaveBeenCalledTimes(1)
    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(fetcher).toHaveBeenCalledTimes(2)
    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(fetcher).toHaveBeenCalledTimes(2)
  })

  it('llmRequestsRunning 识别 running 状态请求', () => {
    expect(llmRequestsRunning([])).toBe(false)
    expect(llmRequestsRunning([llmReq({ status: 'success' })])).toBe(false)
    expect(llmRequestsRunning([llmReq({ status: 'running' })])).toBe(true)
  })
})