import { nextTick, ref, type Ref } from 'vue'

/** 距底小于该像素数视为「在底部附近」（恢复自动跟随），默认 80 */
export const DEFAULT_FOLLOW_THRESHOLD = 80

export interface UseFollowScrollOptions {
  /** 距底阈值（像素），默认 80 */
  threshold?: number
}

export interface FollowScrollController {
  /** 是否自动跟随到底部；为 false 时界面可显示「回到最新」按钮 */
  follow: Ref<boolean>
  /** 绑定到滚动容器的 @scroll：向上滚动立即放开跟随，否则按距底阈值判断 */
  trackScroll(): void
  /** 主动放开跟随（例如用户滚轮上滑） */
  releaseFollow(): void
  /** 绑定到容器的 @wheel.passive：向上滚轮立即放开跟随 */
  onUserWheel(e: Pick<WheelEvent, 'deltaY'>): void
  /** 处于跟随状态时，在 nextTick 后把容器滚到底部 */
  scrollToBottom(): Promise<void>
  /** 「回到最新」：恢复跟随并滚到底部 */
  followToLatest(): void
  /** 重置内部记录的滚动位置（切换对话/加载新历史时调用） */
  resetScrollTracking(): void
}

/**
 * 对话流的「跟随到底部」滚动状态机（从协调者面板 / 导演面板 / 草稿对话各自手写实现抽取）：
 * - 向上滚动（含拖动滚动条、键盘 PageUp）立即放开跟随；
 * - 距底 < threshold 恢复跟随；
 * - 流式 chunk 更新时仅在仍处于跟随状态时才滚到底部（异步更新期间用户滚走则不抢回）。
 */
export function useFollowScroll(
  container: Ref<HTMLElement | null | undefined>,
  options: UseFollowScrollOptions = {},
): FollowScrollController {
  const rawThreshold = Number(options.threshold)
  const threshold = Number.isFinite(rawThreshold) && rawThreshold >= 0 ? rawThreshold : DEFAULT_FOLLOW_THRESHOLD
  const follow = ref(true)
  let lastScrollTop = 0

  function trackScroll(): void {
    const el = container.value
    if (!el) return
    const top = el.scrollTop
    const distance = el.scrollHeight - top - el.clientHeight
    // 向上滚动（含拖动滚动条、键盘 PageUp）立即放开跟随；距底 < threshold 视为恢复跟随
    if (top < lastScrollTop - 1) follow.value = false
    else follow.value = distance < threshold
    lastScrollTop = top
  }

  function releaseFollow(): void {
    if (!follow.value) return
    follow.value = false
  }

  function onUserWheel(e: Pick<WheelEvent, 'deltaY'>): void {
    if (e.deltaY < 0) releaseFollow()
  }

  async function scrollToBottom(): Promise<void> {
    if (!follow.value) return
    await nextTick()
    // 异步更新期间用户可能已经向上滚动离开底部：此时不要强行拽回底部
    if (!follow.value) return
    const el = container.value
    if (el) el.scrollTop = el.scrollHeight
  }

  function followToLatest(): void {
    follow.value = true
    void scrollToBottom()
  }

  function resetScrollTracking(): void {
    lastScrollTop = 0
  }

  return { follow, trackScroll, releaseFollow, onUserWheel, scrollToBottom, followToLatest, resetScrollTracking }
}
