/**
 * 长对话 / 长事件列表的「只渲染最近 N 条 + 加载更早」窗口：
 * - 列表长度不超过 initial 时返回原数组（零拷贝，行为与之前完全一致）；
 * - 超出时默认只返回最后 visibleCount 条，`loadEarlier()` 每次向前补 step 条，补完后隐藏数量归零；
 * - `forceAll` 为真时（例如搜索中）直接返回全部条目，保证搜索 / 定位能命中未渲染的历史；
 * - 与具体组件无关的纯计数逻辑抽在 `createMessageWindow` 中，便于单测。
 */
import { computed, ref, toValue, type ComputedRef, type MaybeRefOrGetter, type Ref } from 'vue'

/** 默认初始渲染条数：长对话首屏只渲染最近 60 条，远小于全量 */
export const CHAT_WINDOW_INITIAL = 60
/** 默认每次「加载更早」向前补的条数 */
export const CHAT_WINDOW_STEP = 40

export interface MessageWindowState {
  /** 当前允许渲染的条数（从列表末尾往前数） */
  visibleCount: Ref<number>
  /** 实际可见条数（不含被隐藏的前缀） */
  visibleSize(total: number, forceAll?: boolean): number
  /** 被隐藏（未渲染）的较早条数 */
  hiddenSize(total: number, forceAll?: boolean): number
  /** 下一次「加载更早」会补的条数 */
  stepSize(total: number, forceAll?: boolean): number
  /** 是否还有被隐藏的较早条目 */
  hasHidden(total: number, forceAll?: boolean): boolean
  /** 向前补 step 条；返回是否发生了变化 */
  loadEarlier(total: number, forceAll?: boolean): boolean
  /** 重置为初始条数（切换会话 / 加载新数据时调用） */
  reset(): void
}

export function createMessageWindow(options: { initial?: number; step?: number } = {}): MessageWindowState {
  const rawInitial = Number(options.initial)
  const initial = Number.isFinite(rawInitial) && rawInitial > 0 ? Math.floor(rawInitial) : CHAT_WINDOW_INITIAL
  const rawStep = Number(options.step)
  const step = Number.isFinite(rawStep) && rawStep > 0 ? Math.floor(rawStep) : CHAT_WINDOW_STEP
  const visibleCount = ref(initial)

  function normalize(total: number): number {
    const n = Number(total)
    return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0
  }

  function visibleSize(total: number, forceAll = false): number {
    const len = normalize(total)
    if (forceAll) return len
    const n = visibleCount.value
    if (!Number.isFinite(n) || n >= len) return len
    return Math.max(0, n)
  }

  function hiddenSize(total: number, forceAll = false): number {
    return Math.max(0, normalize(total) - visibleSize(total, forceAll))
  }

  function stepSize(total: number, forceAll = false): number {
    return Math.min(step, hiddenSize(total, forceAll))
  }

  function hasHidden(total: number, forceAll = false): boolean {
    return hiddenSize(total, forceAll) > 0
  }

  function loadEarlier(total: number, forceAll = false): boolean {
    const hidden = hiddenSize(total, forceAll)
    if (hidden <= 0) return false
    const cur = Number.isFinite(visibleCount.value) ? visibleCount.value : initial
    visibleCount.value = Math.min(normalize(total), cur + step)
    return true
  }

  function reset(): void {
    visibleCount.value = initial
  }

  return { visibleCount, visibleSize, hiddenSize, stepSize, hasHidden, loadEarlier, reset }
}

export interface MessageWindow<T> {
  /** 当前应渲染的条目（默认最近 N 条；forceAll 时全部） */
  visible: ComputedRef<T[]>
  /** 当前允许渲染的条数（从列表末尾往前数）；调用方可在已有历史被新条目挤出时调大它以保留已加载的历史 */
  visibleCount: Ref<number>
  hiddenCount: ComputedRef<number>
  loadEarlierStep: ComputedRef<number>
  hasHidden: ComputedRef<boolean>
  /** 向前补 step 条 */
  loadEarlier(): boolean
  /** 重置为初始条数 */
  reset(): void
}

export function useMessageWindow<T>(
  list: MaybeRefOrGetter<T[] | null | undefined>,
  options: { initial?: number; step?: number; forceAll?: MaybeRefOrGetter<boolean> } = {},
): MessageWindow<T> {
  const state = createMessageWindow({ initial: options.initial, step: options.step })
  const total = computed(() => normalizeList(toValue(list)).length)

  const visible = computed<T[]>(() => {
    const items = normalizeList(toValue(list))
    const forceAll = !!toValue(options.forceAll)
    const size = state.visibleSize(items.length, forceAll)
    if (size >= items.length) return items
    return items.slice(items.length - size)
  })
  const hiddenCount = computed(() => state.hiddenSize(total.value, !!toValue(options.forceAll)))
  const loadEarlierStep = computed(() => state.stepSize(total.value, !!toValue(options.forceAll)))
  const hasHidden = computed(() => hiddenCount.value > 0)

  function loadEarlier(): boolean {
    return state.loadEarlier(total.value, !!toValue(options.forceAll))
  }

  return { visible, visibleCount: state.visibleCount, hiddenCount, loadEarlierStep, hasHidden, loadEarlier, reset: state.reset }
}

function normalizeList<T>(value: T[] | null | undefined): T[] {
  return Array.isArray(value) ? value : []
}
