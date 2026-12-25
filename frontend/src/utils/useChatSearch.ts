import { computed, nextTick, onBeforeUnmount, ref, watch, type Ref } from 'vue'
import { searchMessages, type ChatSearchMatch } from './chatSearch'

export interface UseChatSearchOptions {
  /** 输入去抖毫秒数，默认 200ms */
  debounceMs?: number
  /** 最多返回的匹配条数，默认 100 */
  limit?: number
}

/**
 * 对话内搜索状态机：输入去抖搜索、上/下一条循环跳转、清除、消息刷新后保持位置（越界回退到 0）。
 * 组件只需传入消息 ref 和滚动回调（按消息下标把对应条目滚到视野中央）。
 */
export function useChatSearch(
  messages: Ref<any[]>,
  scrollTo: (index: number) => void,
  opts: UseChatSearchOptions = {},
) {
  const debounceMs = typeof opts.debounceMs === 'number' && opts.debounceMs >= 0 ? opts.debounceMs : 200
  const input = ref('')
  const query = ref('')
  const current = ref(0)
  let timer: ReturnType<typeof setTimeout> | null = null

  const matches = computed<ChatSearchMatch[]>(() => searchMessages(messages.value, query.value, opts.limit ?? 100))
  const active = computed(() => !!query.value)
  const currentIndex = computed(() => {
    const n = matches.value.length
    if (!n) return -1
    return current.value >= 0 && current.value < n ? current.value : 0
  })
  const currentMessageIndex = computed(() => {
    const idx = currentIndex.value
    return idx >= 0 ? matches.value[idx].index : -1
  })
  const matchedIndexes = computed(() => new Set<number>(matches.value.map((m) => m.index)))
  const countText = computed(() => {
    if (!active.value) return ''
    if (!matches.value.length) return '无匹配'
    return `第 ${currentIndex.value + 1} / ${matches.value.length} 条`
  })

  function cancelTimer() {
    if (timer !== null) {
      clearTimeout(timer)
      timer = null
    }
  }

  function scheduleScroll() {
    if (!query.value) return
    void nextTick(() => {
      if (query.value && currentMessageIndex.value >= 0) scrollTo(currentMessageIndex.value)
    })
  }

  function step(delta: number) {
    const n = matches.value.length
    if (!n) return
    const base = currentIndex.value
    current.value = (((base + delta) % n) + n) % n
    scheduleScroll()
  }

  function jump(i: number) {
    const n = matches.value.length
    if (!Number.isFinite(i) || i < 0 || i >= n) return
    current.value = Math.floor(i)
    scheduleScroll()
  }

  /** 立即应用当前输入；advance=true 且查询词未变化时跳到下一条（回车行为） */
  function apply(advance = false) {
    cancelTimer()
    const q = input.value.trim()
    if (!q) {
      query.value = ''
      current.value = 0
      return
    }
    if (q !== query.value) {
      query.value = q
      current.value = 0
      scheduleScroll()
    } else if (advance && matches.value.length) {
      step(1)
    } else {
      scheduleScroll()
    }
  }

  function clear() {
    cancelTimer()
    input.value = ''
    query.value = ''
    current.value = 0
  }

  watch(input, (val) => {
    cancelTimer()
    if (!String(val || '').trim()) {
      query.value = ''
      current.value = 0
      return
    }
    timer = setTimeout(() => {
      timer = null
      apply()
    }, debounceMs)
  })

  // 消息刷新/重载后重新计算匹配；当前匹配越界时回退到第一条
  watch(matches, (list) => {
    if (!query.value) return
    if (!list.length) {
      current.value = 0
      return
    }
    if (current.value >= list.length || current.value < 0) current.value = 0
    scheduleScroll()
  })

  onBeforeUnmount(cancelTimer)

  return {
    input,
    query,
    matches,
    active,
    currentIndex,
    currentMessageIndex,
    matchedIndexes,
    countText,
    apply,
    step,
    jump,
    clear,
  }
}
