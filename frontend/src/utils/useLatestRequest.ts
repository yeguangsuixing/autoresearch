import { getCurrentScope, onScopeDispose } from 'vue'

export interface UseLatestRequestOptions {
  /**
   * 动态在飞键：返回非 null 时，若同一键的请求正在飞则跳过新请求（run 返回 null）。
   * 用于「同一目标/实验只允许一个请求在飞」，不同键（例如切换目标）允许并发并靠序号丢弃旧响应。
   */
  inFlightKey?: () => string | number | null | undefined
}

export interface LatestRequestRunOptions {
  /** 本次请求的在飞键；提供时覆盖 UseLatestRequestOptions.inFlightKey */
  key?: string | number | null
  /** 静默请求：错误不抛出、统一返回 null（用于后台轮询） */
  silent?: boolean
}

export type LatestRequestResult<T> =
  /** 最新请求成功，value 为返回结果 */
  | { status: 'ok'; value: T }
  /** 被更新的请求取代或被 cancel() 作废（过期请求，结果已丢弃） */
  | { status: 'stale'; error?: unknown }
  /** 同键已有请求在飞，本次未发起 */
  | { status: 'skipped' }
  /** 最新请求失败，error 为原始异常 */
  | { status: 'error'; error: unknown }

export interface LatestRequestController<T> {
  /**
   * 执行一次带结果状态的请求（不会 reject）：
   * - 同键已有请求在飞 → 不发起，返回 { status: 'skipped' }；
   * - 发起时递增序号（并取代此前尚未返回的请求）；响应回来时若已被取消 / 被取代 → 返回 { status: 'stale' }；
   * - 失败时返回 { status: 'error', error }。
   */
  runDetailed(fn: () => Promise<T>, opts?: LatestRequestRunOptions): Promise<LatestRequestResult<T>>
  /**
   * 执行一次请求：
   * - 同键已有请求在飞 → 跳过并返回 null；
   * - 发起时递增序号；响应回来时若已被 cancel() / 被更新的请求取代 → 丢弃并返回 null；
   * - 请求失败：最新请求默认原样抛出（silent=true 时吞掉返回 null）；过期请求的错误同样丢弃。
   */
  run(fn: () => Promise<T>, opts?: LatestRequestRunOptions): Promise<T | null>
  /** 作废当前在飞请求（其响应/错误都被丢弃），并清空在飞键 */
  cancel(): void
  /** 最新一次请求是否仍在飞（被取代的旧请求不计入） */
  isInFlight(): boolean
  /** 当前最新请求序号（发起新请求 / cancel 时递增） */
  readonly seq: number
}

type RequestKey = string | number

/**
 * 「带序号 / 在飞保护」的请求 composable：统一替代手写的 `xxxSeq` + `xxxInFlightGid` 模式。
 * 只有最新一次请求的结果会返回给调用方，被取代 / 被取消的请求统一返回 null。
 * 在组件 / effectScope 内调用时，作用域销毁会自动 cancel()，避免卸载后回写状态。
 */
export function useLatestRequest<T = unknown>(
  options: UseLatestRequestOptions = {},
): LatestRequestController<T> {
  let seq = 0
  let tokenSeq = 0
  /** 最新一次请求的 token（null 表示当前没有在飞请求） */
  let activeToken: number | null = null
  /** 最新一次请求的在飞键（null 表示不参与同键去重） */
  let activeKey: RequestKey | null = null

  function resolveKey(opts: LatestRequestRunOptions): RequestKey | null {
    if (opts.key !== undefined) return opts.key === null ? null : opts.key
    const k = options.inFlightKey?.()
    return k === null || k === undefined ? null : k
  }

  function runDetailed(
    fn: () => Promise<T>,
    opts: LatestRequestRunOptions = {},
  ): Promise<LatestRequestResult<T>> {
    const key = resolveKey(opts)
    if (key !== null && activeToken !== null && activeKey === key) {
      return Promise.resolve({ status: 'skipped' })
    }
    const mySeq = ++seq
    const token = ++tokenSeq
    activeToken = token
    activeKey = key
    let promise: Promise<T>
    try {
      promise = Promise.resolve(fn())
    } catch (err) {
      promise = Promise.reject(err)
    }
    const finish = () => {
      if (activeToken === token) {
        activeToken = null
        activeKey = null
      }
    }
    return promise.then(
      (value): LatestRequestResult<T> => {
        finish()
        if (mySeq !== seq) return { status: 'stale' }
        return { status: 'ok', value }
      },
      (error): LatestRequestResult<T> => {
        finish()
        if (mySeq !== seq) return { status: 'stale', error }
        return { status: 'error', error }
      },
    )
  }

  function run(fn: () => Promise<T>, opts: LatestRequestRunOptions = {}): Promise<T | null> {
    return runDetailed(fn, opts).then((r) => {
      if (r.status === 'ok') return r.value
      if (r.status === 'error' && !opts.silent) throw r.error
      return null
    })
  }

  function cancel(): void {
    seq += 1
    activeToken = null
    activeKey = null
  }

  function isInFlight(): boolean {
    return activeToken !== null
  }

  if (getCurrentScope()) {
    onScopeDispose(() => cancel())
  }

  return {
    runDetailed,
    run,
    cancel,
    isInFlight,
    get seq() {
      return seq
    },
  }
}
