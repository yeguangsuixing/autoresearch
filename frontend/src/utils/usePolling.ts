import { getCurrentScope, onScopeDispose } from 'vue'

/** 轮询默认间隔（毫秒） */
export const DEFAULT_POLL_INTERVAL = 5000

export interface UsePollingOptions {
  /** 轮询间隔（毫秒），默认 5000 */
  interval?: number
  /** start 时是否立刻执行一次，默认 true */
  immediate?: boolean
  /**
   * 页面隐藏（document.hidden 为真）时跳过本次触发，并在恢复可见（visibilitychange）时立即补一次，默认 false。
   * 与旧实现一样「隐藏时跳过但仍在原周期上尝试」的语义，应保持 false 并在 fn 内自行判断 document.hidden。
   */
  pauseWhenHidden?: boolean
  /** 连续失败达到该次数后自动停止；0 或未设置表示不因错误停止 */
  maxConsecutiveErrors?: number
  /** fn 抛错 / 返回的 Promise 拒绝时的回调（错误不会中断轮询，除非达到 maxConsecutiveErrors） */
  onError?: (err: unknown) => void
}

export interface PollingController {
  /** 开始轮询（已在运行则无操作）；immediate（默认 true）时立即执行一次再按 interval 排下一次 */
  start(): void
  /** 停止轮询并清理定时器 / visibilitychange 监听；已在飞的 fn 结束后不再排程 */
  stop(): void
  /** 等价于 stop() + start()（immediate 时重新立刻执行一次） */
  restart(): void
  /** 立即执行一次（若正在运行则同时重置下一次触发时间；未 start 时只执行这一次，不开启轮询） */
  trigger(): void
  isRunning(): boolean
}

function isDocumentHidden(): boolean {
  return typeof document !== 'undefined' && document.hidden === true
}

function isThenable(value: unknown): value is PromiseLike<unknown> {
  return !!value && typeof (value as { then?: unknown }).then === 'function'
}

/**
 * 通用轮询 composable。
 *
 * - 采用 setTimeout 链而非 setInterval：fn 返回 Promise 时等它结束后才排下一次，慢请求不会堆叠；
 * - 组件卸载 / effectScope dispose 时自动 stop()（通过 onScopeDispose，非组件环境同样可用）；
 * - 假定时器（vi.useFakeTimers）下按 interval 正常推进。
 */
export function usePolling(
  fn: () => void | Promise<void>,
  options: UsePollingOptions = {},
): PollingController {
  const rawInterval = Number(options.interval)
  const interval =
    Number.isFinite(rawInterval) && rawInterval >= 0 ? rawInterval : DEFAULT_POLL_INTERVAL
  const immediate = options.immediate !== false
  const pauseWhenHidden = options.pauseWhenHidden === true
  const maxConsecutiveErrors = Math.max(0, Math.floor(Number(options.maxConsecutiveErrors) || 0))
  const onError = options.onError

  let running = false
  let disposed = false
  let timer: ReturnType<typeof setTimeout> | undefined
  let inFlight = false
  /** 在一次在飞请求期间收到「立即执行」请求（restart / trigger / 恢复可见），等它结束后立刻补一次 */
  let immediatePending = false
  let consecutiveErrors = 0
  let visibilityBound = false

  function clearTimer(): void {
    if (timer !== undefined) {
      clearTimeout(timer)
      timer = undefined
    }
  }

  function onVisibilityChange(): void {
    if (!running || isDocumentHidden()) return
    if (inFlight) {
      immediatePending = true
      return
    }
    clearTimer()
    runTick()
  }

  function bindVisibility(): void {
    if (!pauseWhenHidden || visibilityBound || typeof document === 'undefined') return
    document.addEventListener('visibilitychange', onVisibilityChange)
    visibilityBound = true
  }

  function unbindVisibility(): void {
    if (!visibilityBound || typeof document === 'undefined') return
    document.removeEventListener('visibilitychange', onVisibilityChange)
    visibilityBound = false
  }

  function scheduleNext(): void {
    clearTimer()
    if (!running) return
    timer = setTimeout(() => {
      timer = undefined
      if (!running) return
      runTick()
    }, interval)
  }

  function settleSuccess(): void {
    inFlight = false
    consecutiveErrors = 0
    if (!running) {
      immediatePending = false
      return
    }
    if (immediatePending) {
      immediatePending = false
      clearTimer()
      runTick()
      return
    }
    scheduleNext()
  }

  function settleError(err: unknown): void {
    inFlight = false
    consecutiveErrors += 1
    if (onError) {
      try {
        onError(err)
      } catch {
        /* 回调自身异常不影响轮询状态机 */
      }
    }
    if (maxConsecutiveErrors > 0 && consecutiveErrors >= maxConsecutiveErrors) {
      stop()
      return
    }
    if (!running) {
      immediatePending = false
      return
    }
    if (immediatePending) {
      immediatePending = false
      clearTimer()
      runTick()
      return
    }
    scheduleNext()
  }

  function runTick(force = false): void {
    if (inFlight) {
      if (running) immediatePending = true
      return
    }
    if (!force && pauseWhenHidden && isDocumentHidden()) {
      // 文档隐藏：跳过本次；仍在运行则按 interval 再试，恢复可见时由 visibilitychange 立即补一次
      if (running) scheduleNext()
      return
    }
    inFlight = true
    let result: void | Promise<void>
    try {
      result = fn()
    } catch (err) {
      settleError(err)
      return
    }
    if (isThenable(result)) {
      Promise.resolve(result).then(
        () => settleSuccess(),
        (err) => settleError(err),
      )
      return
    }
    settleSuccess()
  }

  function start(): void {
    if (disposed || running) return
    running = true
    immediatePending = false
    consecutiveErrors = 0
    clearTimer()
    bindVisibility()
    if (immediate) {
      if (inFlight) immediatePending = true
      else runTick()
    } else {
      scheduleNext()
    }
  }

  function stop(): void {
    running = false
    immediatePending = false
    clearTimer()
    unbindVisibility()
  }

  function restart(): void {
    stop()
    start()
  }

  function trigger(): void {
    if (disposed) return
    if (inFlight) {
      immediatePending = true
      return
    }
    clearTimer()
    runTick(true)
  }

  if (getCurrentScope()) {
    onScopeDispose(() => {
      disposed = true
      stop()
    })
  }

  return {
    start,
    stop,
    restart,
    trigger,
    isRunning: () => running,
  }
}
