import { computed, isRef, onScopeDispose, ref, watch } from 'vue'
import type { LlmRequestLog, LlmRequestsResult } from '../api/types'
import { errText } from '../utils/format'

/**
 * 对话面板共用的「LLM 请求记录弹窗」控制器（配合纯展示组件 LlmRequestDialog.vue）。
 *
 * 协调者 / 模型训练专家 / 草稿对话 / 执行者 Agent / 子 Agent 五套面板的同构逻辑：
 * - open()：打开弹窗 → 首次拉取；「是否实时」立即按 initialLive() 点亮实时提示
 * - 拉取返回后：resultsShouldBeLive → 更新实时提示；shouldPoll → 按 pollMs 轮询
 * - 轮询失败：保留已有记录；「实时提示仍亮着且仍需刷新」则继续重试，否则熄灭并停止
 * - 关闭 / 重置 / 所属作用域销毁（组件卸载）时清除定时器并递增令牌，忽略在飞的旧响应
 *
 * 各面板的差异由调用方通过参数注入：fetcher（取数）、isLive（生成/运行中判定）、
 * initialLive / resultsShouldBeLive / shouldPoll（按查询/响应决定实时提示与是否继续轮询）、
 * context（所属会话 / 项目 / 实验标识，变化时视为过期）。
 */

/** 弹窗可选查询参数（协调者 / 草稿的查询还带 kind）；`latest` 表示最近一轮 / 进行中的请求 */
export interface LlmDialogQuery {
  messageId?: number
  latest?: boolean
  kind?: string
}

/** 打开弹窗时的选项 */
export interface LlmDialogOpenOptions {
  /** 弹窗标题（缺省沿用上一次/初始标题） */
  title?: string
  /** 空态文案（缺省为空串） */
  emptyText?: string
  /** 查询参数；为 null / undefined 时不发请求、直接显示空态（如「消息尚未保存」） */
  query?: LlmDialogQuery | null
  /** 取数函数；缺省使用创建时传入的默认 fetcher */
  fetcher?: (() => Promise<LlmRequestsResult>) | null
  /**
   * 若指定：记录打开时的上下文值；上下文变化后忽略在飞响应、不再继续轮询，
   * 弹窗仍打开时值变化会自动关闭并重置。
   */
  context?: unknown
}

export interface LlmRequestDialogOptions {
  /** 默认取数函数；传入 null（或返回 null）表示该次打开为空态 */
  fetcher: (() => Promise<LlmRequestsResult> | null) | null
  /**
   * 「生成 / 运行中」判定（协调者 chatSending、模型训练专家 streaming||generating、
   * 草稿 sending、执行者 agentRunning、子 Agent isActive）。
   * 用于：默认的初始/结果实时提示；轮询失败后是否继续重试。
   */
  isLive: () => boolean
  /** 打开弹窗时（首次拉取返回前）的实时提示判定；缺省为 isLive() */
  initialLive?: (query: LlmDialogQuery | null) => boolean
  /** 拉取成功后的实时提示判定（缺省：响应 active || 有 running 请求 || isLive()） */
  resultsShouldBeLive?: (res: LlmRequestsResult, running: boolean, query: LlmDialogQuery | null) => boolean
  /**
   * 拉取（含轮询）成功后是否安排下一次轮询（缺省：响应 active || 有 running 请求 || isLive()）。
   * 注意：与 resultsShouldBeLive 存在历史差异——协调者 / 草稿按 kind 筛选时
   * 实时提示恒为 false，但轮询仍由 active/running 驱动。
   */
  shouldPoll?: (res: LlmRequestsResult, running: boolean, query: LlmDialogQuery | null) => boolean
  /** 轮询间隔（毫秒），默认 1500 */
  pollMs?: number
  /** 初始标题 */
  title?: string
  /**
   * 上下文（同 open() 的 context）：可传普通值、Ref 或 getter；
   * 变化时若弹窗仍打开会关闭并重置，在飞响应视为过期。
   */
  context?: unknown
  /** 作用域销毁（组件卸载）时的清理钩子 */
  onDispose?: () => void
}

/** 列表里是否仍有 running 状态的请求 */
export function llmRequestsRunning(list: LlmRequestLog[] | null | undefined): boolean {
  return Array.isArray(list) && list.some((r) => !!r && String(r.status || '') === 'running')
}

/** 轮询计时器统一用 window.setTimeout（返回数值 id，测试 fake timers 可拦截） */
export function useLlmRequestDialog(options: LlmRequestDialogOptions) {
  const POLL_MS = options.pollMs ?? 1500

  const dialogOpen = ref(false)
  const title = ref(options.title ?? 'LLM 请求')
  const loading = ref(false)
  const error = ref('')
  const requests = ref<LlmRequestLog[]>([])
  const live = ref(false)
  const emptyText = ref('')

  let pollTimer: number | undefined
  let token = 0
  /** 当前弹窗的取数函数（已绑定打开时的查询参数），null 表示空态 */
  let fetcher: (() => Promise<LlmRequestsResult>) | null = null
  /** 当前弹窗的查询参数；null 表示空态 */
  let currentQuery: LlmDialogQuery | null = null
  /** 当前弹窗的上下文值（仅当打开时指定了 context 才参与过期判定） */
  let contextValue: unknown = undefined
  let contextTracked = false

  const DEFAULT_LIVE = (res: LlmRequestsResult, running: boolean) => !!res?.active || running || options.isLive()
  const resultsShouldBeLive = options.resultsShouldBeLive ?? DEFAULT_LIVE
  const shouldPoll = options.shouldPoll ?? DEFAULT_LIVE

  function stopPoll() {
    if (pollTimer !== undefined) {
      window.clearTimeout(pollTimer)
      pollTimer = undefined
    }
  }

  /** 令牌仍一致且弹窗仍打开 */
  function isCurrent(t: number): boolean {
    return t === token && dialogOpen.value
  }

  const contextSource = options.context
  function readContext(): unknown {
    if (typeof contextSource === 'function') return (contextSource as () => unknown)()
    if (isRef(contextSource)) return contextSource.value
    return contextSource
  }

  /** 令牌一致、弹窗仍打开且上下文未变化 */
  function contextCurrent(t: number): boolean {
    return isCurrent(t) && (!contextTracked || contextValue === readContext())
  }

  /** 关闭弹窗：清除轮询与在飞响应令牌，熄灭实时提示 */
  function close() {
    stopPoll()
    token += 1
    dialogOpen.value = false
    live.value = false
    loading.value = false
    fetcher = null
    currentQuery = null
    contextTracked = false
    contextValue = undefined
  }

  /** 彻底重置（含清空标题、错误、记录与空态文案）：用于切换会话 / 项目 / 实验 / 关闭外层弹窗 */
  function reset() {
    close()
    title.value = options.title ?? 'LLM 请求'
    error.value = ''
    requests.value = []
    emptyText.value = ''
  }

  /** 打开弹窗并加载指定查询的请求记录；无查询或无取数函数时直接显示空态 */
  function open(opts: LlmDialogOpenOptions = {}) {
    stopPoll()
    token += 1
    const t = token
    dialogOpen.value = true
    if (opts.title !== undefined) title.value = opts.title
    error.value = ''
    requests.value = []
    emptyText.value = opts.emptyText ?? ''
    const query = opts.query ?? null
    currentQuery = query
    contextTracked = opts.context !== undefined
    contextValue = opts.context
    const useDefault = !('fetcher' in opts)
    const fn = useDefault ? options.fetcher : opts.fetcher
    if (!query || typeof fn !== 'function') {
      fetcher = null
      loading.value = false
      live.value = false
      return
    }
    fetcher = fn as () => Promise<LlmRequestsResult>
    loading.value = true
    live.value = options.initialLive ? options.initialLive(query) : options.isLive()
    void fetchRequests(t, false)
  }

  /** 仍在生成 / 有请求进行中时安排下一次轮询；返回后不再刷新时停止并熄灭实时提示 */
  function schedulePoll(t: number, res?: { active?: boolean; running?: boolean }) {
    stopPoll()
    if (!contextCurrent(t) || !fetcher) return
    const snapshot = { active: !!res?.active, requests: requests.value }
    const should = res ? shouldPoll(snapshot, !!res.running, currentQuery) : options.isLive()
    if (!should) {
      live.value = false
      return
    }
    pollTimer = window.setTimeout(() => {
      pollTimer = undefined
      if (!contextCurrent(t)) return
      void fetchRequests(t, true)
    }, POLL_MS)
  }

  /** 立即刷新一次（轮询语义：不显示 loading、失败保留已有记录） */
  function refresh() {
    if (!dialogOpen.value || !fetcher) return
    stopPoll()
    return fetchRequests(token, true)
  }

  async function fetchRequests(t: number, isPoll: boolean) {
    const fn = fetcher
    if (!fn) return
    if (!isPoll) {
      loading.value = true
      error.value = ''
    }
    try {
      const res = await fn()
      if (!contextCurrent(t)) return
      const list = Array.isArray(res?.requests) ? res.requests : []
      requests.value = list
      error.value = ''
      loading.value = false
      const running = llmRequestsRunning(list)
      const resActive = !!res?.active
      live.value = resultsShouldBeLive({ ...res, requests: list }, running, currentQuery)
      schedulePoll(t, { active: resActive, running })
    } catch (e) {
      if (!contextCurrent(t)) return
      if (!isPoll) {
        error.value = errText(e)
        loading.value = false
        live.value = false
        return
      }
      // 轮询失败：保留已有记录；仍在生成中则继续重试，否则停止
      if (live.value && (options.isLive() || llmRequestsRunning(requests.value))) {
        schedulePoll(t, { active: false, running: true })
      } else {
        live.value = false
      }
    }
  }

  // 弹窗被关闭（点关闭 / 遮罩 / Esc / v-model）：清除轮询与在飞响应令牌，停止实时更新
  watch(dialogOpen, (isOpen) => {
    if (isOpen) return
    stopPoll()
    token += 1
    live.value = false
    loading.value = false
    fetcher = null
    currentQuery = null
    contextTracked = false
    contextValue = undefined
  })

  // 上下文变化（如协调者切换会话）：弹窗仍打开时关闭并重置
  if (contextSource !== undefined) {
    watch(
      () => readContext(),
      () => {
        if (dialogOpen.value) reset()
      },
    )
  }

  onScopeDispose(() => {
    stopPoll()
    token += 1
    options.onDispose?.()
  })

  /** 供模板 v-model 绑定的可写计算属性（等价于 v-model="dialogOpen"） */
  const dialogVisible = computed({
    get: () => dialogOpen.value,
    set: (v: boolean) => {
      if (v) open()
      else dialogOpen.value = false
    },
  })

  return {
    /** 弹窗是否打开（可用 v-model:dialogOpen） */
    dialogOpen,
    /** 同一状态的可写计算属性（可用 v-model:visible） */
    dialogVisible,
    title,
    loading,
    error,
    requests,
    live,
    emptyText,
    open,
    close,
    reset,
    refresh,
    schedulePoll,
    stopPoll,
  }
}

export type LlmRequestDialogController = ReturnType<typeof useLlmRequestDialog>

