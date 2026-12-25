import { computed, nextTick, ref, watch, type Ref } from 'vue'

/** 一条可被 `@` 提及的对象（当前只用于目标实验，不伪造后端不存在的数据源） */
export interface ChatMention {
  /** 稳定键（列表渲染用） */
  key?: string
  /** 主标题，例如 EXP-27 */
  title: string
  /** 兼容别名：未提供 title 时可用 label */
  label?: string
  /** 次要说明，例如实验标题 · 类型 · 指标 */
  detail?: string
  /** 选中后插入输入框的文本，例如 @EXP-27 */
  insert: string
  /** 额外过滤关键词 */
  keywords?: string
}

/** 一条 `/` 本地命令（纯前端执行，不依赖后端） */
export interface ChatCommand {
  /** 命令名（不含开头的 /），例如 compact */
  name: string
  /** 中文说明 */
  description: string
  run: () => void | Promise<void>
}

export type ChatInputKind = 'draft' | 'coordinator' | 'director' | 'experiment'

export interface UseChatInputOptions {
  /** 对话类型：用于区分 localStorage 命名空间 */
  kind: ChatInputKind
  /** 当前对话对象 id（草稿 id / 目标 id(+会话) / 项目 id / 实验 id）；空值表示未就绪 */
  id: () => number | string | null | undefined
  /** 输入框 v-model 绑定值 */
  input: Ref<string>
  /** 输入框 textarea 元素（用于读取光标位置与插入后恢复光标） */
  textarea?: Ref<HTMLTextAreaElement | null>
  /** 可提及对象：无数据源时传空数组（不弹面板） */
  mentions?: () => ChatMention[]
  /** 面板自定义的本地命令（/help、/clear 由本 composable 自动补齐） */
  commands?: ChatCommand[]
  /** Enter 发送 / Esc 停止回调 */
  send: () => void | Promise<void>
  /** Esc（无弹层、非历史模式）触发的停止动作；未提供则不处理 */
  stop?: () => void | Promise<void>
  /** 禁用态（例如只读/无权限）：为 true 时不响应快捷键 */
  disabled?: () => boolean
  /**
   * 锁定态（例如草稿提交确认中）：为 true 时只吞掉 Enter（避免发送/换行），
   * 但 Esc / ↑↓ 历史 / 弹层仍可用，保证锁定期间仍能关闭弹层或退出历史。
   */
  locked?: () => boolean
  /** 历史记录上限，默认 50 */
  historyLimit?: number
}

export const INPUT_DRAFT_PREFIX = 'orbit.inputDraft.'
export const INPUT_HISTORY_PREFIX = 'orbit.inputHistory.'
export const DEFAULT_HISTORY_LIMIT = 50

export function inputDraftKey(kind: ChatInputKind, id: number | string): string {
  return `${INPUT_DRAFT_PREFIX}${kind}.${id}`
}

export function inputHistoryKey(kind: ChatInputKind, id: number | string): string {
  return `${INPUT_HISTORY_PREFIX}${kind}.${id}`
}

function safeGet(key: string): string | null {
  try {
    return typeof localStorage !== 'undefined' ? localStorage.getItem(key) : null
  } catch {
    return null
  }
}

function safeSet(key: string, value: string): void {
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(key, value)
  } catch {
    /* 存储不可用（隐私模式/配额）时静默降级 */
  }
}

function safeRemove(key: string): void {
  try {
    if (typeof localStorage !== 'undefined') localStorage.removeItem(key)
  } catch {
    /* ignore */
  }
}

function normalizeId(v: number | string | null | undefined): string {
  if (v === null || v === undefined) return ''
  const s = String(v).trim()
  return s === '' || s === '0' ? '' : s
}

function readHistory(kind: ChatInputKind, id: string, limit: number): string[] {
  const raw = safeGet(inputHistoryKey(kind, id))
  if (!raw) return []
  try {
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    const list = parsed.filter((x) => typeof x === 'string' && x.trim()).map((x) => String(x))
    return list.length > limit ? list.slice(list.length - limit) : list
  } catch {
    return []
  }
}

/**
 * 对话输入框体验原语（共享 composable）：
 * - 草稿本地保留：按（对话类型 + 对象 id）写 localStorage，清空即删 key，发送清空后自动清除；
 * - 输入历史：ArrowUp / ArrowDown 在首 / 末行召回最近发送过的消息（上限 50 条），Esc 退出历史模式；
 * - `@` 提及：纯前端过滤并插入引用文本（无数据源时不弹面板）；
 * - `/` 命令面板：↑↓ 选择、Enter 执行、Esc 关闭、鼠标点击；
 * - Esc 停止：无弹层且非历史模式时触发 stop 回调；
 * - 保留 Enter 发送 / Shift+Enter 换行 / 中文输入法 isComposing 保护。
 */
export function useChatInput(options: UseChatInputOptions) {
  const limit = options.historyLimit && options.historyLimit > 0 ? Math.floor(options.historyLimit) : DEFAULT_HISTORY_LIMIT

  const history = ref<string[]>([])
  const historyIndex = ref(-1)
  let historyDraft = ''
  let suppressedMentionToken = ''

  const mentionStart = ref(-1)
  const mentionQuery = ref('')
  const mentionActive = ref(0)
  const commandActive = ref(false)
  const commandQuery = ref('')
  const commandIndex = ref(0)
  const helpOpen = ref(false)

  const mentionAll = computed<ChatMention[]>(() => {
    const list = options.mentions ? options.mentions() : []
    return Array.isArray(list) ? list.filter((x) => x && typeof x.insert === 'string' && x.insert) : []
  })

  const mentionItems = computed<ChatMention[]>(() => {
    const q = mentionQuery.value.trim().toLowerCase()
    const all = mentionAll.value
    if (!q) return all
    return all.filter((it) => {
      const hay = [it.title, it.label, it.detail, it.keywords, it.insert].filter(Boolean).join(' ').toLowerCase()
      return hay.includes(q) || hay.includes('@' + q)
    })
  })

  const mentionIndex = computed(() => {
    const n = mentionItems.value.length
    if (!n) return 0
    return mentionActive.value >= 0 && mentionActive.value < n ? mentionActive.value : 0
  })

  const mentionOpen = computed(() => mentionStart.value >= 0 && mentionAll.value.length > 0)

  function openHelp() {
    helpOpen.value = true
  }

  function closeHelp() {
    helpOpen.value = false
  }

  const commands = computed<ChatCommand[]>(() => {
    const provided = Array.isArray(options.commands) ? options.commands.slice() : []
    const list: ChatCommand[] = []
    if (!provided.some((c) => c.name === 'help')) {
      list.push({ name: 'help', description: '查看可用命令说明', run: openHelp })
    }
    if (!provided.some((c) => c.name === 'clear')) {
      list.push({
        name: 'clear',
        description: '清空输入框（不删除会话）',
        run: () => {
          options.input.value = ''
        },
      })
    }
    for (const c of provided) {
      if (list.some((x) => x.name === c.name)) continue
      list.push(c)
    }
    return list
  })

  const commandItems = computed<ChatCommand[]>(() => {
    const q = commandQuery.value.trim().toLowerCase()
    if (!q) return commands.value
    // 优先按命令名匹配（前缀优先）；命令名无匹配时再按中文说明兜底
    const byName = commands.value.filter((c) => c.name.toLowerCase().includes(q))
    if (byName.length) {
      const prefix = byName.filter((c) => c.name.toLowerCase().startsWith(q))
      const other = byName.filter((c) => !c.name.toLowerCase().startsWith(q))
      return [...prefix, ...other]
    }
    return commands.value.filter((c) => c.description.toLowerCase().includes(q))
  })

  const commandOpen = computed(() => commandActive.value && commands.value.length > 0)

  const commandIndexSafe = computed(() => {
    const n = commandItems.value.length
    if (!n) return 0
    return commandIndex.value >= 0 && commandIndex.value < n ? commandIndex.value : 0
  })

  function closeMention() {
    mentionStart.value = -1
    mentionQuery.value = ''
    mentionActive.value = 0
  }

  function closeCommand() {
    commandActive.value = false
    commandQuery.value = ''
    commandIndex.value = 0
  }

  function caretPos(): number {
    const val = options.input.value || ''
    const el = options.textarea?.value
    const pos = el && typeof el.selectionStart === 'number' ? el.selectionStart : val.length
    return Math.max(0, Math.min(pos, val.length))
  }

  function detectMention(val: string, pos: number): { start: number; query: string } | null {
    const before = val.slice(0, pos)
    // @ 前必须是行首或空白，避免把邮箱等内容误判为提及
    const m = /(^|\s)@([^\s@]*)$/.exec(before)
    if (!m) return null
    return { start: before.length - m[2].length - 1, query: m[2] }
  }

  function detectCommand(val: string, pos: number): { query: string } | null {
    const before = val.slice(0, pos)
    const m = /^\/([^\s/]*)$/.exec(before)
    if (!m) return null
    return { query: m[1] }
  }

  function refreshPopups() {
    const val = options.input.value || ''
    const pos = caretPos()
    const mention = detectMention(val, pos)
    if (mention && mentionAll.value.length) {
      // 刚通过候选插入的 @EXP-27 不再次弹出候选
      if (suppressedMentionToken && val.slice(mention.start, pos) === suppressedMentionToken) {
        closeMention()
      } else {
        suppressedMentionToken = ''
        if (mentionQuery.value !== mention.query) mentionActive.value = 0
        mentionStart.value = mention.start
        mentionQuery.value = mention.query
      }
      commandActive.value = false
      commandQuery.value = ''
      return
    }
    suppressedMentionToken = ''
    closeMention()
    const cmd = detectCommand(val, pos)
    if (cmd && commands.value.length) {
      if (commandQuery.value !== cmd.query) commandIndex.value = 0
      commandActive.value = true
      commandQuery.value = cmd.query
    } else {
      closeCommand()
    }
  }

  function focusAt(pos: number) {
    void nextTick(() => {
      const el = options.textarea?.value
      if (!el) return
      try {
        el.focus()
        el.setSelectionRange(pos, pos)
      } catch {
        /* ignore */
      }
    })
  }

  function closeMentionAndFocus() {
    closeMention()
  }

  function setMentionIndex(i: number) {
    const n = mentionItems.value.length
    if (!n) return
    mentionActive.value = ((Math.floor(i) % n) + n) % n
  }

  function setCommandIndex(i: number) {
    const n = commandItems.value.length
    if (!n) return
    commandIndex.value = ((Math.floor(i) % n) + n) % n
  }

  /** 选中某条提及：替换光标前正在输入的 @query 为 item.insert（可读引用文本） */
  function selectMention(item?: ChatMention) {
    if (!item || typeof item.insert !== 'string') return
    const val = options.input.value || ''
    const pos = caretPos()
    const start = mentionStart.value >= 0 ? Math.min(mentionStart.value, pos) : pos
    const next = val.slice(0, start) + item.insert + val.slice(pos)
    suppressedMentionToken = item.insert
    closeMention()
    options.input.value = next
    focusAt(start + item.insert.length)
  }

  /** 执行某条本地命令：先移除输入框中的 /命令 前缀，再调用命令实现 */
  function selectCommand(cmd?: ChatCommand) {
    if (!cmd) return
    const val = options.input.value || ''
    const pos = caretPos()
    const before = val.slice(0, pos)
    const m = /^\/([^\s/]*)$/.exec(before)
    closeCommand()
    if (m) {
      const rest = val.slice(pos).replace(/^\s+/, '')
      if (options.input.value !== rest) options.input.value = rest
    }
    void cmd.run()
    focusAt((options.input.value || '').length)
  }

  function isOnFirstLine(pos: number): boolean {
    const val = options.input.value || ''
    return val.lastIndexOf('\n', Math.max(0, pos - 1)) === -1
  }

  function isOnLastLine(pos: number): boolean {
    const val = options.input.value || ''
    return val.indexOf('\n', pos) === -1
  }

  function applyHistoryValue(text: string) {
    options.input.value = text
    focusAt(text.length)
  }

  /** 退出历史模式；restore=true 时恢复进入历史前的草稿文本 */
  function exitHistory(restore = true) {
    const draft = historyDraft
    const was = historyIndex.value !== -1
    historyIndex.value = -1
    historyDraft = ''
    if (restore && was) {
      if (options.input.value !== draft) {
        options.input.value = draft
        focusAt(draft.length)
      }
    }
  }

  function handleHistoryKey(key: 'ArrowUp' | 'ArrowDown'): boolean {
    if (!history.value.length) return false
    const val = options.input.value || ''
    const pos = caretPos()
    if (key === 'ArrowUp') {
      if (!isOnFirstLine(pos)) return false
      if (historyIndex.value === -1) {
        historyDraft = val
        historyIndex.value = history.value.length - 1
      } else if (historyIndex.value > 0) {
        historyIndex.value -= 1
      } else {
        return true
      }
      applyHistoryValue(history.value[historyIndex.value])
      return true
    }
    // ArrowDown
    if (historyIndex.value === -1) return false
    if (!isOnLastLine(pos)) return false
    if (historyIndex.value < history.value.length - 1) {
      historyIndex.value += 1
      applyHistoryValue(history.value[historyIndex.value])
    } else {
      exitHistory(true)
    }
    return true
  }

  /** 记录一条已发送的消息到历史（最近 limit 条，连续重复只记一次） */
  function recordHistory(text: string) {
    const t = String(text ?? '').trim()
    if (!t) return
    const id = normalizeId(options.id())
    if (!id) return
    const list = readHistory(options.kind, id, limit)
    if (list[list.length - 1] !== t) list.push(t)
    const capped = list.length > limit ? list.slice(list.length - limit) : list
    history.value = capped
    safeSet(inputHistoryKey(options.kind, id), JSON.stringify(capped))
    historyIndex.value = -1
    historyDraft = ''
  }

  /** 立即删除当前对话的草稿 key（发送成功后调用；输入清空时 watcher 也会自动删除） */
  function clearDraft() {
    const id = normalizeId(options.id())
    if (id) safeRemove(inputDraftKey(options.kind, id))
  }

  function syncKey() {
    const id = normalizeId(options.id())
    closeMention()
    closeCommand()
    helpOpen.value = false
    suppressedMentionToken = ''
    historyIndex.value = -1
    historyDraft = ''
    if (!id) {
      history.value = []
      return
    }
    const draft = safeGet(inputDraftKey(options.kind, id)) ?? ''
    if (draft !== options.input.value) options.input.value = draft
    history.value = readHistory(options.kind, id, limit)
  }

  // 先监听 key 变化（立即恢复草稿与历史），再监听输入内容（写草稿 / 刷新弹层）
  watch(
    () => normalizeId(options.id()),
    () => syncKey(),
    { immediate: true },
  )

  watch(
    () => options.input.value,
    (val) => {
      const id = normalizeId(options.id())
      if (!id) return
      const text = typeof val === 'string' ? val : ''
      if (text.trim()) safeSet(inputDraftKey(options.kind, id), text)
      else safeRemove(inputDraftKey(options.kind, id))
      if (
        historyIndex.value !== -1 &&
        historyIndex.value < history.value.length &&
        text !== history.value[historyIndex.value]
      ) {
        exitHistory(false)
      }
      refreshPopups()
    },
    { flush: 'post' },
  )

  /**
   * 输入框 keydown 统一处理。Host 面板只需把 textarea 的 @keydown 指向它。
   */
  function onKeydown(e: KeyboardEvent): void {
    if (options.disabled?.()) return
    // 中文输入法组合中不拦截
    if (e.isComposing || (e as any).keyCode === 229) return
    const key = e.key

    if (helpOpen.value) {
      if (key === 'Escape') {
        e.preventDefault()
        closeHelp()
      }
      return
    }

    if (mentionOpen.value) {
      const items = mentionItems.value
      if (key === 'ArrowDown' || key === 'ArrowUp') {
        e.preventDefault()
        if (items.length) {
          const delta = key === 'ArrowDown' ? 1 : -1
          mentionActive.value = (mentionIndex.value + delta + items.length) % items.length
        }
        return
      }
      if (key === 'Enter' && !e.shiftKey) {
        e.preventDefault()
        if (items.length) selectMention(items[mentionIndex.value])
        return
      }
      if (key === 'Tab') {
        e.preventDefault()
        if (items.length) selectMention(items[mentionIndex.value])
        return
      }
      if (key === 'Escape') {
        e.preventDefault()
        closeMention()
        return
      }
      return
    }

    if (commandOpen.value) {
      const items = commandItems.value
      if (key === 'ArrowDown' || key === 'ArrowUp') {
        e.preventDefault()
        if (items.length) {
          const delta = key === 'ArrowDown' ? 1 : -1
          commandIndex.value = (commandIndexSafe.value + delta + items.length) % items.length
        }
        return
      }
      if (key === 'Enter' && !e.shiftKey) {
        e.preventDefault()
        if (items.length) selectCommand(items[commandIndexSafe.value])
        return
      }
      if (key === 'Tab') {
        e.preventDefault()
        if (items.length) selectCommand(items[commandIndexSafe.value])
        return
      }
      if (key === 'Escape') {
        e.preventDefault()
        closeCommand()
        return
      }
      return
    }

    if (key === 'Escape') {
      if (historyIndex.value !== -1) {
        e.preventDefault()
        exitHistory(true)
        return
      }
      e.preventDefault()
      if (options.stop) void options.stop()
      return
    }

    if ((key === 'ArrowUp' || key === 'ArrowDown') && handleHistoryKey(key)) {
      e.preventDefault()
      return
    }

    if (key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      if (options.locked?.()) return
      void options.send()
    }
  }

  return {
    // 提及
    mentionOpen,
    mentionItems,
    mentionIndex,
    selectMention,
    setMentionIndex,
    closeMention: closeMentionAndFocus,
    // 命令
    commandOpen,
    commandItems,
    commandIndex: commandIndexSafe,
    selectCommand,
    setCommandIndex,
    // 帮助
    helpOpen,
    helpCommands: commands,
    openHelp,
    closeHelp,
    // 历史 / 草稿
    history,
    historyIndex,
    recordHistory,
    clearDraft,
    exitHistory,
    // 键盘
    onKeydown,
  }
}
